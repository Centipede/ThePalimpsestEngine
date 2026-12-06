"""
Seed the library from JSON curled out of the old backend's API.

This is a PHASE A convenience only. In phase B this Django is pointed straight at
the old production database and there is nothing to import; see
Documentation/Planning/BackendMigration.md section 9.

The old server is never contacted from here -- deliberately. The owner curls
three read-only endpoints on the host and the command reads the files, so no
credential for the old system ever enters this codebase or its environment, the
dump is re-runnable and diffable, and the command stays testable offline.

Usage:

    python manage.py import_old_library --dir /srv/seed [--dry-run]

Run --dry-run first. It validates every ltree path, reports every payload key the
command does not recognise, and writes nothing.
"""

import json
import re
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.core.management.color import no_style
from django.db import connection, transaction

from vault.models import Author, Book, Topic

# Postgres 13+ permits hyphens in ltree labels and django_ltree's own validator
# agrees, so this is deliberately the same character class rather than a
# stricter one. What it is really here to catch is spaces, dots in the wrong
# place, empty labels and non-ASCII -- any of which aborts the insert mid-run.
LABEL_RE = re.compile(r"^[A-Za-z0-9_-]+$")

# Keys the old payloads carry that this backend has no column for. Listed so the
# command can tell "deliberately dropped" apart from "field we forgot about",
# and warn loudly about the latter rather than losing it silently.
IGNORED_BOOK_KEYS = {
    "page_ranges",
    "facet_applications",
    "facet_applications_cascaded",
    "link_sr_workspace",
    "by_author1",
    "by_author2",
    "by_author3",
    "question_answers",
    "conversations",
    "studynotes",
}
IGNORED_TOPIC_KEYS = {"facet_applications", "parent", "children"}
IGNORED_AUTHOR_KEYS = set()

BOOK_FIELDS = [
    "title",
    "abbrev",
    "language",
    "published",
    "machine_name",
    "thumbnail_url",
    "authors",
    "organizations",
    "physical_properties",
]


class Command(BaseCommand):
    help = "Import authors, topics and books from JSON dumped out of the old API."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dir",
            default="/srv/seed",
            help="Directory holding authors.json, topics.json and books.json.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Validate and report; write nothing.",
        )

    def handle(self, *args, **options):
        self.dry_run = options["dry_run"]
        base = Path(options["dir"])

        authors = self._load(base / "authors.json")
        topics = self._flatten_topics(self._load(base / "topics.json"))
        books = self._load(base / "books.json")

        self._report_unknown_keys(authors, IGNORED_AUTHOR_KEYS, Author, "authors.json")
        self._report_unknown_keys(topics, IGNORED_TOPIC_KEYS, Topic, "topics.json")
        self._report_unknown_keys(books, IGNORED_BOOK_KEYS, Book, "books.json")

        self._validate_topic_paths(topics)
        self._validate_books(books)

        if self.dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"\n--dry-run: nothing written. "
                    f"{len(authors)} authors, {len(topics)} topics, {len(books)} books "
                    f"would be imported."
                )
            )
            return

        created, updated = self._import_authors(authors)
        self.stdout.write(f"authors: {created} created, {updated} updated")

        created, updated = self._import_topics(topics)
        self.stdout.write(f"topics:  {created} created, {updated} updated")

        created, updated, skipped = self._import_books(books)
        self.stdout.write(f"books:   {created} created, {updated} updated")
        for message in skipped:
            self.stdout.write(self.style.WARNING(f"  {message}"))

        self._reset_sequences()

    # --- loading ------------------------------------------------------------

    def _load(self, path):
        if not path.exists():
            raise CommandError(f"{path} does not exist. See the README for the curl commands.")
        try:
            payload = json.loads(path.read_text())
        except json.JSONDecodeError as exc:
            raise CommandError(f"{path} is not valid JSON: {exc}") from exc

        # The old book/author lists are bare arrays; a paginated envelope would
        # mean someone passed ?limit= when curling.
        if isinstance(payload, dict) and "results" in payload:
            raise CommandError(
                f"{path} looks paginated ({{count, results}}). Re-curl it without ?limit=."
            )
        if not isinstance(payload, list):
            raise CommandError(f"{path} should contain a JSON array.")
        return payload

    def _flatten_topics(self, payload):
        """
        Depth-first flatten of the nested ?tree=1 payload.

        `parent` and `children` are discarded on purpose: the ltree `path`
        already encodes the entire structure, which is the point of using ltree,
        and the old labels ARE each node's identity -- so path is imported
        verbatim and never recomputed from parent links.
        """
        flat = []

        def walk(nodes):
            for node in nodes:
                flat.append(node)
                walk(node.get("children") or [])

        walk(payload)
        # Shallowest first. ltree does not require parent-before-child, but a
        # coherent order keeps any mid-import inspection sane.
        flat.sort(key=lambda node: str(node.get("path", "")).count("."))
        return flat

    # --- validation ---------------------------------------------------------

    def _report_unknown_keys(self, rows, ignored, model, label):
        known = {field.name for field in model._meta.get_fields()} | {"id"} | ignored
        unknown = set()
        for row in rows:
            unknown |= set(row) - known
        if unknown:
            self.stdout.write(
                self.style.WARNING(
                    f"{label}: unrecognised keys, not imported: {', '.join(sorted(unknown))}"
                )
            )

    def _validate_topic_paths(self, topics):
        problems = []
        for topic in topics:
            path = topic.get("path")
            if not path:
                problems.append(f"topic id={topic.get('id')} has no path")
                continue
            for label in str(path).split("."):
                if not LABEL_RE.match(label):
                    problems.append(f"topic id={topic.get('id')} path={path!r}: bad label {label!r}")
        if problems:
            raise CommandError(
                "Invalid ltree paths; nothing was written:\n  " + "\n  ".join(problems)
            )

    def _validate_books(self, books):
        problems = [
            f"book id={book.get('id')} machine_name={book.get('machine_name')!r} has a blank title"
            for book in books
            if not (book.get("title") or "").strip()
        ]
        if problems:
            # bookGrouping.ts calls title.localeCompare() with no guard, so a
            # blank title is a frontend crash rather than a cosmetic problem.
            raise CommandError(
                "Books with blank titles; nothing was written:\n  " + "\n  ".join(problems)
            )

    # --- importing ----------------------------------------------------------

    @transaction.atomic
    def _import_authors(self, rows):
        created = updated = 0
        for row in rows:
            _, was_created = Author.objects.update_or_create(
                pk=row["id"],
                defaults={"full_name": row["full_name"], "abbrev": row["abbrev"]},
            )
            created += was_created
            updated += not was_created
        return created, updated

    @transaction.atomic
    def _import_topics(self, rows):
        created = updated = 0
        for row in rows:
            _, was_created = Topic.objects.update_or_create(
                pk=row["id"],
                defaults={
                    "path": row["path"],
                    "name": row["name"],
                    "library_code": row.get("library_code"),
                    "prose_description": row.get("prose_description"),
                },
            )
            created += was_created
            updated += not was_created
        return created, updated

    @transaction.atomic
    def _import_books(self, rows):
        created = updated = 0
        skipped = []

        known_authors = set(Author.objects.values_list("pk", flat=True))
        known_topics = set(Topic.objects.values_list("pk", flat=True))

        for row in rows:
            defaults = {field: row.get(field) for field in BOOK_FIELDS}
            # These three are NOT NULL with a default in the schema, so a null in
            # the dump must become the empty value rather than being passed on.
            defaults["authors"] = row.get("authors") or []
            defaults["organizations"] = row.get("organizations") or []
            defaults["physical_properties"] = row.get("physical_properties") or {}

            primary = row.get("by_author")
            if primary is not None and primary not in known_authors:
                skipped.append(
                    f"book {row.get('machine_name')}: unknown by_author id={primary}, left empty"
                )
                primary = None
            defaults["by_author"] = Author(pk=primary) if primary is not None else None

            book, was_created = Book.objects.update_or_create(pk=row["id"], defaults=defaults)
            created += was_created
            updated += not was_created

            # by_authors arrived late upstream, so a book predating it can come
            # through with an empty set; fold the old positional triplet in so
            # those books still group under their authors.
            author_ids = [a for a in (row.get("by_authors") or []) if a in known_authors]
            if not author_ids:
                legacy = [
                    row.get(key)
                    for key in ("by_author", "by_author1", "by_author2", "by_author3")
                ]
                author_ids = [a for a in legacy if a and a in known_authors]
            book.by_authors.set(sorted(set(author_ids)))

            topic_ids = [t for t in (row.get("topics") or []) if t in known_topics]
            unknown_topics = set(row.get("topics") or []) - known_topics
            if unknown_topics:
                skipped.append(
                    f"book {row.get('machine_name')}: unknown topic ids "
                    f"{sorted(unknown_topics)}, not linked"
                )
            book.topics.set(topic_ids)

        return created, updated, skipped

    def _reset_sequences(self):
        """
        Advance the id sequences past the ids we inserted explicitly.

        Inserting with an explicit pk does NOT move the Postgres sequence, so
        without this the next book created in the admin collides with id=1 --
        silent for weeks, then a baffling IntegrityError. This belongs in the
        command rather than the README precisely because it is easy to forget.
        """
        statements = connection.ops.sequence_reset_sql(no_style(), [Author, Topic, Book])
        if not statements:
            self.stdout.write("sequences: nothing to reset")
            return
        with connection.cursor() as cursor:
            for statement in statements:
                cursor.execute(statement)
        self.stdout.write(
            self.style.SUCCESS(f"sequences: reset {len(statements)} id sequence(s)")
        )

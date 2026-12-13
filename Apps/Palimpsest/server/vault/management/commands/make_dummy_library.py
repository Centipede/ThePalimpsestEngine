"""
Fill the database with a small synthetic library.

    docker compose exec api python manage.py make_dummy_library
    docker compose exec api python manage.py make_dummy_library --books 4 --wipe

There is no seeder from the old system, and there was never going to be one:
the old `export_books` command dumps books, pages and hOCR and never touched the
logical structure, so no file on that side describes a section tree. Real seeding
is the owner's own piece of work. This is the other thing -- a database with
enough in it that the Vue app renders and a screen can be looked at.

It runs `vault.tests.factories`, the same builders the endpoint tests use. One
set of builders rather than two means a fixture that drifts from reality breaks
a test rather than quietly making the dev database unlike anything real.

**It refuses in shared mode**, in the manner of the `migrate` override, and for
the same reason: this command writes, and in shared mode the database it would
write to is production. The check is first, before any query.
"""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction


class Command(BaseCommand):
    help = "Fill the database with a small synthetic library, for development."

    def add_arguments(self, parser):
        parser.add_argument(
            "--books",
            type=int,
            default=2,
            help="How many books to build. Default 2, which is the smallest "
            "number that exercises an identity shared across books.",
        )
        parser.add_argument(
            "--wipe",
            action="store_true",
            help="Delete the library first. Books cascade to everything under "
            "them; topics, facets and identities are removed separately.",
        )

    def handle(self, *args, **options):
        # First, before anything reads or writes. See the module docstring.
        mode = getattr(settings, "PALIMPSEST_DB_MODE", "own")
        if mode == "shared":
            raise CommandError(
                "PALIMPSEST_DB_MODE=shared: this command writes, and in shared "
                "mode that database is the old production one. Bring the stack "
                "up with --profile own-db and PALIMPSEST_DB_MODE=own instead. "
                "Do not route around this."
            )

        from vault.models import Book, FacetQuery, FoundIdentity, Topic
        from vault.tests import factories

        # Second: refuse to collide. The factories use fixed topic paths and
        # machine names, so a second run over an existing library dies on a
        # unique constraint -- and the planners put real test data in these
        # databases. Say so, and name the flag, rather than raising from
        # somewhere in the middle of a build.
        existing = Book.objects.count(), Topic.objects.count()
        if any(existing) and not options["wipe"]:
            raise CommandError(
                f"This database already holds {existing[0]} book(s) and "
                f"{existing[1]} topic(s). The builders use fixed topic paths and "
                f"machine names, so adding to that would fail on a unique "
                f"constraint. Pass --wipe to replace the library, or use a fresh "
                f"database (docker compose down -v)."
            )

        with transaction.atomic():
            if options["wipe"]:
                # Order matters only in that identities outlive their contexts:
                # FindingContext.of_identity is SET_NULL, so deleting books
                # first leaves identities behind to be removed here.
                counts = [
                    ("books", Book.objects.all().delete()[0]),
                    ("identities", FoundIdentity.objects.all().delete()[0]),
                    ("facets", FacetQuery.objects.all().delete()[0]),
                    ("topics", Topic.objects.all().delete()[0]),
                ]
                for label, number in counts:
                    self.stdout.write(f"  wiped {number} row(s) via {label}")

            made = factories.make_library(books=options["books"])

        self.stdout.write("")
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(made['books'])} book(s), "
                f"{len(made['topics'])} topic(s), "
                f"1 facet, 1 identity."
            )
        )
        for book in made["books"]:
            self.stdout.write(
                f"  {book.machine_name}: {book.sections.count()} section(s), "
                f"{book.pages.count()} page(s)"
            )
        self.stdout.write("")
        self.stdout.write("Visit /django-admin/ or point the Vue app at this stack.")

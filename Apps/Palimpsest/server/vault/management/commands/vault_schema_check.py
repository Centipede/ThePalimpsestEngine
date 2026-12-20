"""
Compare what the models expect against what the database actually has.

    docker compose exec api python manage.py vault_schema_check
    docker compose exec api python manage.py vault_schema_check --app vault -v 2

This is the permanent form of a check that was first done by hand, by dumping
`information_schema.columns` from both Postgres containers and diffing the two.
That worked, and it needed both databases up at once -- which is exactly what
shared mode does not give you. So the comparison is done against the app
registry instead, and runs anywhere the database is reachable.

It is the natural extension of `service/dbwait.py`: that answers "can Django read
this database at all", this answers "and does it hold what Django thinks it
holds". Both read table names out of the registry rather than hard-coding them,
so both survive the phase-C rename to `vault_*` without an edit.

It reports five things, and the first two are the ones that matter:

  * tables a model names and the database does not have
  * columns a model declares and the table does not have, with the type
  * columns the table has that no model declares -- expected, and listed so the
    expectation can be checked rather than assumed
  * columns whose nullability disagrees, which is the quiet one: a model that
    says null=True over a NOT NULL column inserts fine until the first row that
    leaves it out
  * **tables in the database that no model names at all.** Also expected, and
    also listed rather than assumed: seven of the old study app's fifteen models
    were deliberately left out (see study/models/__init__.py), and the honest way
    to carry that decision forward is to have the check name them every time
    rather than to describe them in a docstring nobody runs. The prefixes it
    looks under are derived from the models' own table names, so this follows the
    phase-C rename like everything else here

It does NOT compare types. Postgres and Django disagree on names for the same
thing in too many places (`varchar` vs `character varying`, `timestamptz`,
`jsonb`, `vector`) for a type comparison to be anything but noise, and a
type mismatch that matters shows up as an error on the first query. What does
not show up on the first query is a missing column on a code path nobody ran
yet -- which is what this command is for.

Read-only: three SELECTs against information_schema, nothing else. Safe in
shared mode, which is where it is most worth running.
"""

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import connection


class Command(BaseCommand):
    help = "Compare the models' expected tables and columns against the database."

    def add_arguments(self, parser):
        parser.add_argument(
            "--app",
            action="append",
            dest="apps",
            metavar="LABEL",
            help="Only check this app. Repeatable. Default: vault and study.",
        )
        parser.add_argument(
            "--quiet-extras",
            action="store_true",
            help="Leave out the 'in the database, in no model' list.",
        )

    def handle(self, *args, **options):
        labels = options["apps"] or ["vault", "study"]

        expected = self.expected_schema(labels)
        if not expected:
            raise CommandError(f"No models found in: {', '.join(labels)}")

        actual = self.actual_schema(set(expected))

        missing_tables = sorted(t for t in expected if t not in actual)
        unnamed_tables = self.unnamed_tables(set(expected))
        missing_columns = []
        nullability = []
        extra_columns = []

        for table in sorted(expected):
            if table in missing_tables:
                continue
            for column, model_nullable in sorted(expected[table].items()):
                if column not in actual[table]:
                    missing_columns.append(f"{table}.{column}")
                    continue
                db_nullable = actual[table][column]
                if model_nullable != db_nullable:
                    nullability.append(
                        f"{table}.{column}: model says "
                        f"{'NULL' if model_nullable else 'NOT NULL'}, database says "
                        f"{'NULL' if db_nullable else 'NOT NULL'}"
                    )
            for column in sorted(actual[table]):
                if column not in expected[table]:
                    extra_columns.append(f"{table}.{column}")

        self.report("Tables a model names, absent from the database", missing_tables)
        self.report("Columns a model declares, absent from the table", missing_columns)
        self.report("Columns whose nullability disagrees", nullability)
        if not options["quiet_extras"]:
            self.report(
                "Columns in the database that no model declares "
                "(expected -- check each against the omissions in vault/models/)",
                extra_columns,
                benign=True,
            )
            self.report(
                "Tables in the database that no model names "
                "(expected -- check each against the omissions in "
                "vault/models/ and study/models/)",
                unnamed_tables,
                benign=True,
            )

        broken = len(missing_tables) + len(missing_columns) + len(nullability)
        checked = sum(len(cols) for cols in expected.values())
        self.stdout.write("")
        if broken:
            # Non-zero exit, so this can gate a deploy rather than only inform.
            raise CommandError(
                f"{broken} disagreement(s) over {len(expected)} table(s), "
                f"{checked} column(s). The models do not describe this database."
            )
        self.stdout.write(
            self.style.SUCCESS(
                f"{len(expected)} table(s), {checked} column(s): the models "
                f"describe this database."
            )
        )

    def expected_schema(self, labels):
        """
        {db_table: {column: nullable}} for every model in the given apps.

        include_auto_created=True is what picks up the many-to-many through
        tables, which are models Django made rather than ones anyone wrote --
        and which are the easiest thing in a migration to get wrong, because
        their table name is derived rather than declared.
        """
        expected = {}
        for label in labels:
            try:
                config = apps.get_app_config(label)
            except LookupError:
                raise CommandError(f"No installed app with label {label!r}")
            for model in config.get_models(include_auto_created=True):
                columns = {}
                for field in model._meta.local_fields:
                    # A ManyToManyField has no column of its own; its through
                    # table arrives as its own auto-created model above.
                    if field.column:
                        columns[field.column] = field.null
                expected[model._meta.db_table] = columns
        return expected

    def unnamed_tables(self, named):
        """
        Tables under this project's own prefixes that no model describes.

        The prefixes come from the models' own `db_table` values -- today
        `testbooks` and `teststudy`, tomorrow `vault` and `study` -- so the
        query never has to be told them and never has to be edited when they
        change. Everything outside them (auth_user, django_session, the ltree
        bookkeeping) belongs to somebody else and is none of this check's
        business.
        """
        prefixes = sorted({table.split("_", 1)[0] + "_" for table in named})
        if not prefixes:
            return []

        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_type = 'BASE TABLE'
                  AND table_name LIKE ANY(%s)
                """,
                [[f"{prefix}%" for prefix in prefixes]],
            )
            found = {row[0] for row in cursor.fetchall()}

        return sorted(found - named)

    def actual_schema(self, tables):
        """{table: {column: nullable}}, for the named tables only."""
        actual = {}
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name, column_name, is_nullable
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = ANY(%s)
                """,
                [list(tables)],
            )
            for table, column, is_nullable in cursor.fetchall():
                actual.setdefault(table, {})[column] = is_nullable == "YES"
        return actual

    def report(self, heading, lines, benign=False):
        self.stdout.write("")
        if not lines:
            self.stdout.write(self.style.SUCCESS(f"{heading}: none"))
            return
        style = self.style.WARNING if benign else self.style.ERROR
        self.stdout.write(style(f"{heading}: {len(lines)}"))
        for line in lines:
            self.stdout.write(f"    {line}")

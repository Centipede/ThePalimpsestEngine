"""
A `migrate` that refuses to run against the old production database.

This replaces an earlier attempt that used a database router's allow_migrate(),
and the reason for the change matters enough to record.

Returning False from allow_migrate does NOT prevent a migration. It makes Django
skip the schema operations while still WRITING THE ROW to django_migrations --
so `migrate` prints "Applying vault.0001_initial... OK", creates nothing, and
leaves the database believing the migration is done. Verified on an empty
database: every migration reported OK and exactly one table existed afterwards
(django_migrations itself). A subsequent migrate in own mode then failed with
`relation "django_content_type" does not exist`, because Django had recorded a
history that never happened.

In other words, the router turned the one unrecoverable mistake -- a silent
fake-apply against production -- into the DEFAULT behaviour. On the real
production database it would have inserted a vault.0001_initial row, which is
both a write to a database we are only a guest in and precisely the corruption
that phase C of the migration depends on not happening.

So the guard is here instead, where it can refuse out loud. Django resolves
management commands by scanning INSTALLED_APPS in reverse, and `service` is
listed after django.contrib.*, so this shadows the built-in `migrate`.

It refuses regardless of flags: --fake and --fake-initial are exactly the
arguments someone reaches for when trying to make this error go away, and they
are the most damaging ones.
"""

from django.conf import settings
from django.core.management import CommandError
from django.core.management.commands.migrate import Command as MigrateCommand


class Command(MigrateCommand):
    def handle(self, *args, **options):
        if settings.PALIMPSEST_DB_MODE == settings.DB_MODE_SHARED:
            raise CommandError(
                "Refusing to migrate: PALIMPSEST_DB_MODE=shared.\n"
                "\n"
                "This Django is pointed at the OLD PRODUCTION database, which the old\n"
                "Django still owns. Our migration history is meaningless there -- its\n"
                "django_migrations table has testbooks rows and no vault rows, so a\n"
                "migrate would either attack live tables or record a history that never\n"
                "happened. Neither is recoverable, and phase C of the migration depends\n"
                "on that state being honest.\n"
                "\n"
                "Do not reach for --fake. If you genuinely need to change the schema,\n"
                "do it from the old project, or finish the migration first.\n"
                "See Documentation/Planning/BackendMigration.md section 2."
            )
        return super().handle(*args, **options)

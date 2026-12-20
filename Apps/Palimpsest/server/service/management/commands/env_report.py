"""
What this container's environment actually came out as.

The layered env_file scheme is good at one thing and bad at another: adding a
layer is free, and working out *why a value is what it is* means reading four
files and knowing compose's precedence. This command answers the question the
layering creates -- "did my key arrive?" -- from inside the container, where
the merged result is the only thing that exists.

It never prints a key. A provider shows as configured with the last four
characters of its key, which is enough to tell the right key from the wrong one
and no use to anybody who reads it over a shoulder.
"""

from django.conf import settings
from django.core.management.base import BaseCommand

from service import providers

#: Where each layer lives, lowest precedence first. Compose knows this; the
#: container does not, so it is repeated here -- and if the compose file's order
#: ever changes, this list is the thing that must change with it.
LAYERS = [
    ("base", "docker/env/{family}.env", "required"),
    ("environment", "docker/env/{family}.{env}.env", "optional"),
    ("secrets", "docker/env/{family}.secrets.env", "optional"),
    ("local", "docker/env/{family}.local.env", "optional"),
]


class Command(BaseCommand):
    help = "Report the merged container environment, without printing secrets."

    def handle(self, *args, **options):
        self.stdout.write(self.style.MIGRATE_HEADING("Environment"))
        self.stdout.write(f"  PALIMPSEST_ENV      {settings.PALIMPSEST_ENV}")
        self.stdout.write(f"  PALIMPSEST_DB_MODE  {settings.PALIMPSEST_DB_MODE}")
        self.stdout.write(f"  DEBUG               {settings.DEBUG}")
        revision = settings.PALIMPSEST_REVISION or "(unset)"
        self.stdout.write(f"  revision            {revision}")

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Model providers"))
        for provider, name in providers.NAMES.items():
            if providers.has(provider):
                self.stdout.write(
                    self.style.SUCCESS(
                        f"  {name:<12} configured  {providers.masked(provider)}"
                    )
                )
            else:
                # Not a warning. No keys is this repository's normal state.
                self.stdout.write(f"  {name:<12} absent      endpoints answer 501")

        self.stdout.write("")
        self.stdout.write(self.style.MIGRATE_HEADING("Where these come from"))
        self.stdout.write(
            "  Layers per family, lowest precedence first. Later files win, and"
        )
        self.stdout.write("  only the base must exist.")
        for family in ("postgres", "django"):
            self.stdout.write("")
            for label, template, need in LAYERS:
                path = template.format(family=family, env=settings.PALIMPSEST_ENV)
                self.stdout.write(f"    {label:<12} {path:<44} {need}")

        self.stdout.write("")
        self.stdout.write(
            "  A value that is not what you expect is a value set in a later"
        )
        self.stdout.write(
            "  layer than the one you edited. This command reports the result,"
        )
        self.stdout.write("  not the file it came from -- compose merged them already.")

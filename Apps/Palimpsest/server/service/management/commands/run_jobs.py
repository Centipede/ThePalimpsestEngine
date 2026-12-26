"""
The runner's entry point: `manage.py run_jobs`, which is the runner container's
whole command.

A management command *is* the normal container command for a Django worker --
`qcluster`, `rqworker` and `process_tasks` are all exactly this, and celery is
the odd one out in shipping a binary of its own. The reason is that `manage.py`
has already loaded settings, applications and database connections; a bare script
would open by reproducing that with `django.setup()`.

Thin on purpose: everything testable is in `service/runner/`, and this file only
turns arguments into a `Runner` and an exit code into `sys.exit`.
"""

import dataclasses

from django.core.management.base import BaseCommand, CommandError

from service.env import ImproperEnvironment
from service.runner.config import from_environment
from service.runner.loop import Runner
from service.runner.selftest import source as selftest_source


class Command(BaseCommand):
    help = "Run background jobs: one bounded slice at a time, for ever."

    def add_arguments(self, parser):
        parser.add_argument(
            "--once",
            action="store_true",
            help="Take a single tick and exit. For a human checking that the "
            "lock, the heartbeat and the poll all work.",
        )
        parser.add_argument(
            "--self-test",
            action="store_true",
            help="Run against three demonstration subjects that touch no "
            "models, to prove the loop and its watchdogs with nothing at "
            "stake. Exercises the no-progress guard on purpose.",
        )
        parser.add_argument(
            "--idle-seconds",
            type=int,
            default=None,
            help="Override the idle sleep for this run.",
        )

    def handle(self, *args, **options):
        config = from_environment()
        if options["idle_seconds"]:
            config = dataclasses.replace(
                config, idle_seconds=options["idle_seconds"]
            )

        sources = [selftest_source()] if options["self_test"] else None
        if options["self_test"]:
            self.stdout.write(
                self.style.WARNING(
                    "run_jobs --self-test: demonstration subjects only. No model "
                    "is read and no row is written."
                )
            )

        try:
            runner = Runner(config=config, sources=sources)
        except ImproperEnvironment as bad:
            # A contradiction between the knobs, not a bug: say it as a
            # command error rather than a traceback, since the person who sees
            # it is the person who set the variable.
            raise CommandError(str(bad)) from bad

        code = runner.run(once=options["once"])
        if code:
            raise SystemExit(code)

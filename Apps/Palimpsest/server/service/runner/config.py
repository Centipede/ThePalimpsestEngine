"""
The runner's knobs, and the one consistency check between them.

Every value comes from the container environment through `service.env`, so a bad
value fails the boot rather than picking a side -- see that module for why.

The check that matters is `heartbeat_stale_seconds`. The loop writes a heartbeat
once a tick and *also* exits when it finds its own heartbeat stale, because
Docker will not restart an unhealthy container and the only recovery available is
the process killing itself. Those two facts fight each other if the staleness
threshold is shorter than a quiet tick: an idle runner would sleep, wake, find a
heartbeat older than the threshold and shoot itself, for ever, with nothing
wrong. So the threshold has to clear a whole idle period plus a whole slice, and
it is checked here rather than discovered at three in the morning.
"""

import os
from dataclasses import dataclass

from service import env

#: The slice sources a runner uses when the environment names none, highest
#: priority first. Gather-info leads because it is always something a person
#: pressed a button for and is waiting on; the identity scan also yields to it
#: outright, which `vault/runner/matching.py` explains.
#:
#: Set PALIMPSEST_RUNNER_SOURCES to override, or to the empty string for a runner
#: that polls nothing -- which is a useful way to bring the container up and watch
#: the lock and the heartbeat without any work being taken.
DEFAULT_SOURCES = (
    "vault.runner.gather.source",
    "vault.runner.matching.source",
)

#: Where the heartbeat file lives. A volume shared read-only with `api`, so
#: /api/health/ can report when the runner last ticked -- the one place a person
#: will look.
DEFAULT_RUN_DIR = "/srv/run"

#: The advisory lock that makes "exactly one runner" an assertion. Two int4 keys
#: rather than one int8, so that `pg_locks` can be queried for it without
#: shifting a bigint apart: the pair arrives as classid/objid directly.
#:
#: 20401 is the api port of this stack, which is as good a namespace as any and
#: is at least recognisable in a `pg_locks` dump.
LOCK_CLASS = 20401
LOCK_KEY = 1


@dataclass(frozen=True)
class RunnerConfig:
    #: How long to sleep when a tick found nothing to do. While there is work the
    #: loop never sleeps, so this is only ever the latency between pressing a
    #: button and the job being picked up.
    idle_seconds: int

    #: The slice deadline, enforced with SIGALRM. A wedged socket read is the
    #: failure this exists for; PEP 475 means the alarm propagates out of one.
    slice_budget_seconds: int

    #: A heartbeat older than this means a tick hung. The loop exits; Docker's
    #: restart policy is the recovery.
    heartbeat_stale_seconds: int

    #: Model calls per hour, counted in process memory. A crash loop resets it,
    #: which is why `max_resumes` exists.
    model_calls_per_hour: int

    #: How many consecutive no-progress slices on one subject before it is given
    #: up on. Three, and the fingerprint is what decides what "no progress" is.
    max_no_progress: int

    #: How many times one subject may be resumed after the process died on it.
    max_resumes: int

    #: Dotted paths to slice-source factories, highest priority first.
    sources: tuple

    #: Directory for the heartbeat file.
    run_dir: str

    def heartbeat_path(self):
        return f"{self.run_dir.rstrip('/')}/runner.heartbeat"

    def check(self):
        """
        Raise if the knobs contradict each other. Called at loop construction,
        not at import, so that a test may build an inconsistent config on purpose
        and assert the complaint.
        """
        floor = self.idle_seconds + self.slice_budget_seconds
        if self.heartbeat_stale_seconds <= floor:
            raise env.ImproperEnvironment(
                "PALIMPSEST_RUNNER_HEARTBEAT_STALE_SECONDS="
                f"{self.heartbeat_stale_seconds} must exceed "
                f"PALIMPSEST_RUNNER_IDLE_SECONDS + "
                f"PALIMPSEST_RUNNER_SLICE_BUDGET_SECONDS ({floor}), or an idle "
                "runner will find its own heartbeat stale and exit on purpose."
            )
        if self.idle_seconds < 1:
            raise env.ImproperEnvironment(
                "PALIMPSEST_RUNNER_IDLE_SECONDS must be at least 1: a loop with "
                "no sleep at all is a busy-wait on the database."
            )
        if self.max_no_progress < 1 or self.max_resumes < 1:
            raise env.ImproperEnvironment(
                "PALIMPSEST_RUNNER_MAX_NO_PROGRESS and "
                "PALIMPSEST_RUNNER_MAX_RESUMES must be at least 1."
            )
        return self


def _sources():
    """
    The configured slice sources, or the defaults.

    **Set-but-empty means none**, which is why this does not use
    `env.comma_list`'s own default: that treats an empty value as absent, which
    is right for a host list and wrong here. `PALIMPSEST_RUNNER_SOURCES=` is a
    deliberate instruction to poll nothing, and the runner should obey it rather
    than quietly start work.
    """
    if "PALIMPSEST_RUNNER_SOURCES" in os.environ:
        return tuple(env.comma_list("PALIMPSEST_RUNNER_SOURCES"))
    return DEFAULT_SOURCES


def from_environment():
    """The configuration this container was started with."""
    return RunnerConfig(
        idle_seconds=env.number("PALIMPSEST_RUNNER_IDLE_SECONDS", 20),
        slice_budget_seconds=env.number("PALIMPSEST_RUNNER_SLICE_BUDGET_SECONDS", 600),
        heartbeat_stale_seconds=env.number(
            "PALIMPSEST_RUNNER_HEARTBEAT_STALE_SECONDS", 900
        ),
        model_calls_per_hour=env.number("PALIMPSEST_RUNNER_MODEL_CALLS_PER_HOUR", 120),
        max_no_progress=env.number("PALIMPSEST_RUNNER_MAX_NO_PROGRESS", 3),
        max_resumes=env.number("PALIMPSEST_RUNNER_MAX_RESUMES", 3),
        sources=_sources(),
        run_dir=env.text("PALIMPSEST_RUNNER_RUN_DIR", default=DEFAULT_RUN_DIR),
    )

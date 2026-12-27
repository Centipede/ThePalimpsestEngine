"""
The loop, and its watchdogs.

    forever:
        did_work = one_slice()
        if not did_work:
            sleep(IDLE_SECONDS)

That is the whole of it, and the reason it is a loop rather than a schedule: a
scheduler fires on a clock whether or not the last firing finished, which is
where "it ticks every 20 seconds and a tick takes 90" comes from. A loop has no
clock. While there is work it never sleeps, so nothing can stack up and there is
no overlap to guard against; it sleeps only when idle, which is exactly the case
where latency matters and exactly the case where there is nothing to collide
with.

Everything else in this module is one of the six failure modes the design
document enumerates. Taking them in order, and naming what answers each:

1. *The process crashes.* `restart: unless-stopped`, and durable cursors. Free,
   and the only one that is.
2. *The process hangs.* `_slice_deadline` (SIGALRM, which reaches a blocked
   socket read under PEP 475) plus the heartbeat. Docker does not restart an
   unhealthy container -- only Swarm acts on a healthcheck -- so the recovery is
   this process exiting non-zero when it finds its own heartbeat stale, and the
   restart policy doing the rest.
3. *A slice that always raises.* The subject's own step-attempt bound. Not here.
4. *A slice that never raises and never progresses.* The progress fingerprint,
   below. The expensive one: the loop above makes it *worse* than a hang, since
   a slice that claims work spins with no sleep, a model call an iteration, for
   as long as nobody is watching.
5. *A crash loop.* `note_resumed()` on the first subject claimed after startup.
6. *A spend ceiling.* `budget.SpendCeiling`, checked before every slice.

Exit codes, because a human reading `docker compose ps` deserves to know which
of these fired: 0 asked to stop, 3 lost the lock, 4 own heartbeat stale.
"""

import logging
import signal
import time

from django.db import connection

from service.runner import heartbeat, sources as sources_module
from service.runner.budget import SpendCeiling
from service.runner.config import from_environment
from service.runner.lock import LockLost, assert_sole_runner, release
from service.runner.sources import Outcome

logger = logging.getLogger(__name__)

EXIT_STOPPED = 0
EXIT_LOCK_LOST = 3
EXIT_HEARTBEAT_STALE = 4

#: How many subjects' strike counts to remember. The counter has to survive the
#: loop round-robining between jobs, so it cannot be a single slot; it also must
#: not grow for ever in a process that runs for months, so it is bounded and the
#: least recently touched subject is forgotten first. Forgetting is harmless: a
#: subject that is still making no progress simply earns its strikes again.
STRIKE_MEMORY = 256


class NoProgress(Exception):
    """Internal: three claimed-but-unmoved slices on one subject."""


class SliceTimeout(BaseException):
    """
    The slice deadline fired. Raised in the slice, caught by the loop.

    **Not an `Exception`, and that is the whole point.** It is a control-flow
    signal like `KeyboardInterrupt`, not something that went wrong with the
    work: every tool that asks a model wraps the call in `except Exception` to
    turn a provider failure into a message the slice can retry, which is the
    contract `vault/tools/generating/` is written to. An alarm that derives from
    `Exception` is therefore caught by exactly the code it exists to interrupt --
    the first live test of the deadline came back as a deferral, with the loop's
    own `except SliceTimeout` never reached and a slice that always times out
    quietly repeating for ever, one truncated call per idle period. Deriving from
    `BaseException` fixes every present and future tool at once, rather than
    asking each one to know about the runner.
    """


class Runner:
    def __init__(self, config=None, sources=None, sleep=time.sleep):
        self.config = (config or from_environment()).check()
        self.sources = (
            sources
            if sources is not None
            else sources_module.load(self.config.sources)
        )
        self.budget = SpendCeiling(self.config.model_calls_per_hour)
        self._sleep_function = sleep
        self._stop = False
        self._strikes = {}
        self._resumed_yet = False
        self.ticks = 0

    # --- signals ------------------------------------------------------------
    #
    # `BaseCommand` installs no signal handlers, and the entrypoint ends in
    # `exec "$@"`, so this process is PID 1 -- for which the kernel does not
    # apply a signal's default action unless a handler is installed. Without
    # these two lines `docker compose stop runner`, which the design document
    # calls the off switch, is ignored for the whole grace period and then
    # becomes SIGKILL in the middle of a slice.
    #
    # The handler only sets a flag. Tearing down mid-slice is what the restart
    # path already handles; stopping between slices is strictly better, and a
    # slice is bounded by the deadline anyway.

    def install_signal_handlers(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            signal.signal(number, self._request_stop)

    def _request_stop(self, signum, frame):  # noqa: ARG002 - signal signature
        logger.info("runner: %s received; stopping after this slice.", signal.Signals(signum).name)
        self._stop = True

    # --- the slice deadline --------------------------------------------------

    def _slice_deadline(self):
        """
        Arm SIGALRM for the slice, if we are the main thread.

        The loop is single-threaded and is the main thread, which is the only
        place SIGALRM can be handled: this fits the design and would not fit a
        threaded one. Under a test runner that is not true, so the deadline is
        skipped there rather than failing -- the tests that care about it drive
        it directly.
        """

        def fire(signum, frame):  # noqa: ARG001 - signal signature
            raise SliceTimeout(
                f"slice exceeded PALIMPSEST_RUNNER_SLICE_BUDGET_SECONDS="
                f"{self.config.slice_budget_seconds}"
            )

        try:
            previous = signal.signal(signal.SIGALRM, fire)
        except ValueError:
            return None  # not the main thread
        signal.alarm(self.config.slice_budget_seconds)
        return previous

    def _cancel_deadline(self, previous):
        if previous is None:
            return
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)

    # --- the watchdogs -------------------------------------------------------

    def _fingerprint(self, subject):
        try:
            return subject.fingerprint()
        except Exception:  # noqa: BLE001 - a broken fingerprint must not stop work
            logger.exception(
                "runner: fingerprint failed for %s; this slice cannot be "
                "checked for progress.",
                subject.key,
            )
            return None

    def _note_progress(self, subject, before, after):
        """
        Count a claimed-but-unmoved slice, and give up at the limit.

        A fingerprint that could not be taken counts as neither progress nor
        stillness: guessing either way would be worse than not knowing.
        """
        if before is None or after is None:
            return

        if before != after:
            self._strikes.pop(subject.key, None)
            return

        strikes = self._strikes.pop(subject.key, 0) + 1
        self._strikes[subject.key] = strikes
        while len(self._strikes) > STRIKE_MEMORY:
            self._strikes.pop(next(iter(self._strikes)))

        logger.warning(
            "runner: %s claimed work and moved nothing (%s/%s). Fingerprint %r.",
            subject.key,
            strikes,
            self.config.max_no_progress,
            after,
        )
        if strikes >= self.config.max_no_progress:
            self._strikes.pop(subject.key, None)
            raise NoProgress(subject.key)

    # --- one tick ------------------------------------------------------------

    def tick(self):
        """
        One pass: hold the lock, stamp the heartbeat, take at most one slice.

        Returns True when work was consumed, which is the loop's cue not to
        sleep. Raises `LockLost` or `SystemExit` for the two conditions that end
        the process.
        """
        self.ticks += 1

        if assert_sole_runner():
            if self.ticks > 1:
                # Re-acquisition mid-life means the connection dropped and
                # Django reconnected under us. Handled, and still worth seeing:
                # between the drop and this tick the lock was held by nobody.
                logger.warning(
                    "runner: advisory lock re-acquired; the database connection "
                    "was replaced since the last tick."
                )
            else:
                logger.info("runner: advisory lock taken; this is the only runner.")

        path = self.config.heartbeat_path()
        if self.ticks == 1:
            # **Claim the file before judging it.** The heartbeat outlives the
            # process -- it is on a named volume, which is the whole point of it,
            # since the api container reads it to answer /api/health/ -- so the
            # file a starting runner finds was written by the *previous* one. Any
            # downtime longer than the staleness window then looks to a fresh
            # process like a tick of its own that hung, and it exits 4 before
            # doing anything; the restart policy brings up another, which reads
            # the same file and exits 4 as well. A runner that can never start
            # after being stopped overnight, and whose log says a tick hung when
            # no tick ever ran.
            heartbeat.write(path)
        elif heartbeat.is_stale(path, self.config.heartbeat_stale_seconds):
            raise SystemExit(EXIT_HEARTBEAT_STALE)
        else:
            heartbeat.write(path)

        if self.budget.exhausted():
            return False

        source, subject = sources_module.choose(self.sources)
        if subject is None:
            return False

        if not self._resumed_yet:
            self._resumed_yet = True
            if not subject.note_resumed():
                logger.error(
                    "runner: %s has been resumed too often; skipping it. It is "
                    "the likeliest reason this process keeps dying.",
                    subject.key,
                )
                return True  # there may be other work; do not sleep on this

        before = self._fingerprint(subject)
        previous = self._slice_deadline()
        try:
            outcome = subject.run()
        except SliceTimeout as timeout:
            logger.error("runner: %s: %s", subject.key, timeout)
            return False
        except Exception:  # noqa: BLE001 - one sick subject must not stop the loop
            logger.exception("runner: slice failed for %s", subject.key)
            return False
        finally:
            self._cancel_deadline(previous)

        logger.info("runner: %s/%s -> %s", source.name, subject.key, outcome.value)

        if outcome is Outcome.WORKED:
            after = self._fingerprint(subject)
            try:
                self._note_progress(subject, before, after)
            except NoProgress:
                logger.error(
                    "runner: giving up on %s: %s slices in a row claimed work "
                    "and moved nothing.",
                    subject.key,
                    self.config.max_no_progress,
                )
                subject.give_up("no_progress")
                return True
            return True

        # NOTHING and DEFERRED both mean nothing was consumed, so neither earns a
        # strike -- and DEFERRED in particular must sleep. It is the path where a
        # model refused and the batch stayed on the cursor; retrying it with no
        # pause is how a loop with no clock spends money faster than the
        # scheduler it replaced.
        return False

    # --- the loop ------------------------------------------------------------

    def _rest(self, seconds):
        """
        Sleep, in pieces, so that a stop signal is acted on promptly.

        A handler that only sets a flag does not interrupt `time.sleep`: under
        PEP 475 the sleep is resumed for its remaining time unless the handler
        raises. A whole idle period of that would outlast Docker's default grace
        and turn an orderly stop into a SIGKILL.
        """
        deadline = time.monotonic() + seconds
        while not self._stop:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self._sleep_function(min(1.0, remaining))

    def run(self, once=False):
        """The loop. Returns the exit code."""
        self.install_signal_handlers()
        if not self.sources:
            logger.warning(
                "runner: no slice sources configured "
                "(PALIMPSEST_RUNNER_SOURCES is empty), so this runner will "
                "idle. That is the honest state of this backend: nothing here "
                "can generate anything yet."
            )

        try:
            while not self._stop:
                did_work = self.tick()
                if once:
                    break
                if not did_work:
                    self._rest(self._idle_for())
        except LockLost as lost:
            logger.error("runner: %s", lost)
            return EXIT_LOCK_LOST
        except SystemExit as exit_code:
            if exit_code.code == EXIT_HEARTBEAT_STALE:
                logger.error(
                    "runner: own heartbeat is stale, so a tick hung; exiting so "
                    "that the restart policy can replace this process. A "
                    "watchdog that depends on the thing it watches to act on "
                    "its finding is not a watchdog."
                )
            return exit_code.code
        finally:
            self._close_down()

        logger.info("runner: stopped after %s tick(s).", self.ticks)
        return EXIT_STOPPED

    def _idle_for(self):
        """
        The sleep after an idle tick.

        Normally the idle period. When the spend ceiling is what made the tick
        idle, there is work waiting, so sleeping 20 seconds at a time only to
        check the ceiling again is a busy-wait with extra steps -- wait for the
        window to roll instead, in idle-period steps so the heartbeat keeps
        being written.
        """
        if self.budget.exhausted():
            return min(self.config.idle_seconds, self.budget.seconds_until_room())
        return self.config.idle_seconds

    def _close_down(self):
        try:
            release()
            connection.close()
        except Exception:  # noqa: BLE001 - we are already on the way out
            logger.debug("runner: could not release the lock on the way out.", exc_info=True)

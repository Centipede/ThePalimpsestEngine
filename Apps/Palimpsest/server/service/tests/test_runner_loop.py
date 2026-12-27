"""
The loop and the lock, against a real database.

`TransactionTestCase` rather than `TestCase`: the lock test needs a second
connection to see what the first one did, and an advisory lock taken inside a
test's wrapping transaction is still session-level -- but the second connection
would be looking at a database the first has not committed to. Keeping the two
honest is cheaper than reasoning about it.

What is asserted here is the design document's verification list, the parts of it
that do not need a container:

  * two runners: the second exits, naming the lock
  * a slice stubbed to claim work and change nothing: given up on after three
    ticks, not spun on
  * a pyramid-shaped subject, whose cursor does not move but whose next step
    does: NOT given up on -- the trap the fingerprint exists to avoid
  * a deferred slice: treated as neither progress nor idle work
  * a slice that hangs past its budget: the alarm fires and the loop carries on
  * idle: one heartbeat per tick, nothing else
"""

import os
import tempfile
import time
from datetime import datetime, timedelta, timezone

from django.db import connections
from django.test import TransactionTestCase

from service.runner import heartbeat, lock
from service.runner.loop import (
    EXIT_HEARTBEAT_STALE,
    EXIT_LOCK_LOST,
    EXIT_STOPPED,
    Runner,
    SliceTimeout,
)
from service.runner.sources import Outcome, SliceSource, Subject
from service.tests.test_runner_parts import a_config


class _Recorder(Subject):
    """A subject whose outcome and movement the test dictates."""

    def __init__(self, key="job:1", outcome=Outcome.WORKED, moves=True, raises=None):
        self.key = key
        self.outcome = outcome
        self.moves = moves
        self.raises = raises
        self.slices = 0
        self.given_up = None
        self.resumes = 0
        self.resumable = True

    def fingerprint(self):
        return (self.key, self.slices if self.moves else 0)

    def run(self):
        self.slices += 1
        if self.raises:
            raise self.raises
        return self.outcome

    def give_up(self, reason):
        self.given_up = reason

    def note_resumed(self):
        self.resumes += 1
        return self.resumable


class _PyramidShaped(_Recorder):
    """
    The trap, in miniature.

    A pyramid down-step writes a digest and changes nothing in the cursor: the
    itinerary shrinks in the live tree, which is the design. A fingerprint built
    only from cursor lengths therefore sees three identical tuples and stops the
    phase on its third step, every time -- and the symptom looks like a stuck job
    rather than a wrong watchdog. A fingerprint that carries the next step moves.
    """

    def fingerprint(self):
        return (self.key, "cursor-unchanged", f"down:section.{self.slices}")


class _Sleeper(_Recorder):
    """A subject that hangs: what the slice deadline is for."""

    def __init__(self, seconds=10, **kwargs):
        super().__init__(**kwargs)
        self.seconds = seconds

    def run(self):
        self.slices += 1
        time.sleep(self.seconds)
        return Outcome.WORKED


class _OneSubject(SliceSource):
    name = "test-source"

    def __init__(self, subject):
        self.subject = subject

    def next_subject(self):
        return self.subject


class RunnerTestCase(TransactionTestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.config = a_config(run_dir=self.directory, idle_seconds=1)
        self.slept = []

    def tearDown(self):
        try:
            lock.release()
        except Exception:  # noqa: BLE001 - the connection may already be closed
            pass

    def a_runner(self, subject, **overrides):
        config = self.config if not overrides else a_config(
            run_dir=self.directory, idle_seconds=1, **overrides
        )
        return Runner(
            config=config,
            sources=[_OneSubject(subject)],
            sleep=self.slept.append,
        )


class LockTests(RunnerTestCase):
    def test_the_lock_is_taken_and_reported_as_newly_taken(self):
        self.assertTrue(lock.assert_sole_runner())  # taken now
        self.assertFalse(lock.assert_sole_runner())  # already held, not retaken

    def test_a_second_connection_cannot_take_it(self):
        lock.assert_sole_runner()

        second = connections.create_connection("default")
        try:
            with second.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(%s::int, %s::int)",
                    [lock.LOCK_CLASS, lock.LOCK_KEY],
                )
                self.assertFalse(cursor.fetchone()[0])
        finally:
            second.close()

    def test_a_second_runner_exits_naming_the_lock(self):
        # The design document's first verification line. The second runner is
        # this process's loop, run against a connection that cannot have the
        # lock because another connection holds it.
        second = connections.create_connection("default")
        try:
            with second.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(%s::int, %s::int)",
                    [lock.LOCK_CLASS, lock.LOCK_KEY],
                )
                self.assertTrue(cursor.fetchone()[0])

            with self.assertLogs("service.runner.loop", level="ERROR") as logged:
                code = self.a_runner(_Recorder()).run(once=True)

            self.assertEqual(code, EXIT_LOCK_LOST)
            self.assertIn("advisory lock", "\n".join(logged.output))
        finally:
            second.close()

    def test_releasing_lets_another_connection_in(self):
        lock.assert_sole_runner()
        lock.release()
        second = connections.create_connection("default")
        try:
            with second.cursor() as cursor:
                cursor.execute(
                    "SELECT pg_try_advisory_lock(%s::int, %s::int)",
                    [lock.LOCK_CLASS, lock.LOCK_KEY],
                )
                self.assertTrue(cursor.fetchone()[0])
                cursor.execute(
                    "SELECT pg_advisory_unlock(%s::int, %s::int)",
                    [lock.LOCK_CLASS, lock.LOCK_KEY],
                )
        finally:
            second.close()


class TickTests(RunnerTestCase):
    def test_a_tick_stamps_the_heartbeat(self):
        runner = self.a_runner(_Recorder())
        runner.tick()
        moment, age = heartbeat.read(self.config.heartbeat_path())
        self.assertIsNotNone(moment)
        self.assertLess(age, 5)

    def test_a_heartbeat_left_by_the_last_runner_does_not_kill_this_one(self):
        """
        The heartbeat outlives the process -- it is on a named volume so that the
        api container can read it -- so the file a starting runner finds was
        written by the previous one. Judging it before claiming it means any
        downtime longer than the staleness window stops the runner from ever
        starting again: it exits 4, and so does every process the restart policy
        puts in its place, each logging that a tick hung when none ever ran.
        """
        heartbeat.write(
            self.config.heartbeat_path(),
            now=datetime.now(timezone.utc) - timedelta(hours=3),
        )
        runner = self.a_runner(_Recorder())
        self.assertTrue(runner.tick())
        _, age = heartbeat.read(self.config.heartbeat_path())
        self.assertLess(age, 5)

    def test_a_tick_that_hung_is_still_caught_on_the_next_one(self):
        # The first tick claims the file; from then on it is this process's own
        # and the watchdog means what it says.
        runner = self.a_runner(_Recorder())
        runner.tick()
        heartbeat.write(
            self.config.heartbeat_path(),
            now=datetime.now(timezone.utc) - timedelta(hours=3),
        )
        with self.assertRaises(SystemExit) as stopping:
            runner.tick()
        self.assertEqual(stopping.exception.code, EXIT_HEARTBEAT_STALE)

    def test_work_done_means_do_not_sleep(self):
        self.assertTrue(self.a_runner(_Recorder()).tick())

    def test_nothing_to_do_means_sleep(self):
        runner = Runner(
            config=self.config, sources=[_OneSubject(None)], sleep=self.slept.append
        )
        self.assertFalse(runner.tick())

    def test_no_sources_at_all_is_idle_rather_than_an_error(self):
        # The normal state of this backend today.
        runner = Runner(config=self.config, sources=[], sleep=self.slept.append)
        self.assertFalse(runner.tick())

    def test_a_slice_that_raises_does_not_stop_the_loop(self):
        subject = _Recorder(raises=RuntimeError("the provider said no"))
        runner = self.a_runner(subject)
        with self.assertLogs("service.runner.loop", level="ERROR"):
            self.assertFalse(runner.tick())
        # A raise is the subject's own business: MAX_STEP_ATTEMPTS bounds it
        # per run, and the loop only declines to treat it as work done.
        self.assertIsNone(subject.given_up)
        self.assertEqual(subject.slices, 1)

    def test_a_deferred_slice_is_neither_progress_nor_work(self):
        # The money path: nothing was consumed and a call may already have been
        # paid for, so the loop must sleep rather than ask again at once.
        subject = _Recorder(outcome=Outcome.DEFERRED, moves=False)
        runner = self.a_runner(subject)
        for _ in range(5):
            self.assertFalse(runner.tick())
        self.assertIsNone(subject.given_up)
        self.assertEqual(subject.slices, 5)


class SliceDeadlineTests(RunnerTestCase):
    """
    The alarm, which is the answer to a slice that hangs rather than fails.

    `signal.alarm` is real here -- a one-second budget against a subject that
    sleeps for ten. The loop is the main thread, which is the only place SIGALRM
    can be handled at all, and PEP 475 is why the raise reaches a blocked read.
    """

    def test_the_alarm_fires_and_the_loop_carries_on(self):
        subject = _Sleeper(seconds=10)
        runner = self.a_runner(subject, slice_budget_seconds=1)
        with self.assertLogs("service.runner.loop", level="ERROR") as logged:
            self.assertFalse(runner.tick())
        self.assertIn("slice exceeded", "\n".join(logged.output))
        # Not work and not a strike: nothing was claimed, so there is nothing to
        # have made no progress on.
        self.assertIsNone(subject.given_up)
        # And the next tick runs: the loop is not left with a pending alarm.
        with self.assertLogs("service.runner.loop", level="ERROR"):
            runner.tick()
        self.assertEqual(subject.slices, 2)

    def test_the_deadline_is_not_an_exception_a_tool_can_swallow(self):
        """
        Found by the first live run of the deadline, which came back as a
        deferral. Every generating tool turns a provider failure into a message
        with `except Exception`, by contract -- so an alarm deriving from
        `Exception` is caught by exactly the code it exists to interrupt, and a
        slice that always times out repeats for ever, one truncated call per
        idle period. It belongs beside KeyboardInterrupt.
        """
        self.assertFalse(issubclass(SliceTimeout, Exception))
        self.assertTrue(issubclass(SliceTimeout, BaseException))

        def like_a_tool_does():
            try:
                raise SliceTimeout("the alarm")
            except Exception:  # noqa: BLE001 - the shape every tool is written in
                return "swallowed"

        with self.assertRaises(SliceTimeout):
            like_a_tool_does()

    def test_a_slice_inside_the_budget_cancels_its_alarm(self):
        # Otherwise the alarm from a short slice would fire during a later one.
        subject = _Recorder()
        runner = self.a_runner(subject, slice_budget_seconds=1)
        self.assertTrue(runner.tick())
        time.sleep(1.2)
        self.assertTrue(runner.tick())
        self.assertEqual(subject.slices, 2)


class NoProgressTests(RunnerTestCase):
    def test_three_claimed_but_unmoved_slices_end_the_subject(self):
        subject = _Recorder(moves=False)
        runner = self.a_runner(subject)
        with self.assertLogs("service.runner.loop", level="WARNING"):
            runner.tick()
            runner.tick()
            self.assertIsNone(subject.given_up)
            runner.tick()
        self.assertEqual(subject.given_up, "no_progress")
        self.assertEqual(subject.slices, 3)

    def test_a_subject_that_moves_is_never_given_up_on(self):
        subject = _Recorder(moves=True)
        runner = self.a_runner(subject)
        for _ in range(6):
            runner.tick()
        self.assertIsNone(subject.given_up)

    def test_one_moving_slice_clears_the_strikes(self):
        subject = _Recorder(moves=False)
        runner = self.a_runner(subject)
        with self.assertLogs("service.runner.loop", level="WARNING"):
            runner.tick()
            runner.tick()
        subject.moves = True
        runner.tick()
        subject.moves = False
        with self.assertLogs("service.runner.loop", level="WARNING"):
            runner.tick()
            runner.tick()
        self.assertIsNone(subject.given_up)

    def test_a_pyramid_shaped_subject_is_not_given_up_on(self):
        # The trap named in section 14: a cursor that cannot move, and a step
        # that can. Without the step in the fingerprint this stops on tick three.
        subject = _PyramidShaped()
        runner = self.a_runner(subject)
        for _ in range(5):
            runner.tick()
        self.assertIsNone(subject.given_up)
        self.assertEqual(subject.slices, 5)


class ResumeTests(RunnerTestCase):
    def test_the_first_subject_after_startup_is_told_it_is_a_resume(self):
        subject = _Recorder()
        runner = self.a_runner(subject)
        runner.tick()
        runner.tick()
        self.assertEqual(subject.resumes, 1)  # once per process, not per tick

    def test_a_subject_past_its_resume_limit_is_skipped(self):
        subject = _Recorder()
        subject.resumable = False
        runner = self.a_runner(subject)
        with self.assertLogs("service.runner.loop", level="ERROR"):
            runner.tick()
        self.assertEqual(subject.slices, 0)


class SpendTests(RunnerTestCase):
    def test_the_ceiling_stops_slices_without_stopping_the_loop(self):
        subject = _Recorder()
        runner = self.a_runner(subject, model_calls_per_hour=2)
        runner.budget.record(2)
        with self.assertLogs("service.runner.budget", level="WARNING"):
            self.assertFalse(runner.tick())
        self.assertEqual(subject.slices, 0)


class RunTests(RunnerTestCase):
    def test_once_takes_a_single_tick(self):
        subject = _Recorder()
        self.assertEqual(self.a_runner(subject).run(once=True), EXIT_STOPPED)
        self.assertEqual(subject.slices, 1)

    def test_a_stop_request_ends_the_loop_between_slices(self):
        subject = _Recorder(outcome=Outcome.NOTHING)
        runner = self.a_runner(subject)

        original = runner.tick

        def tick_then_ask_to_stop():
            outcome = original()
            runner._request_stop(15, None)  # SIGTERM, as the handler sees it
            return outcome

        runner.tick = tick_then_ask_to_stop
        with self.assertLogs("service.runner.loop", level="INFO"):
            self.assertEqual(runner.run(), EXIT_STOPPED)
        self.assertEqual(runner.ticks, 1)

    def test_an_idle_run_writes_one_heartbeat_a_tick_and_nothing_else(self):
        runner = Runner(
            config=self.config, sources=[_OneSubject(None)], sleep=self.slept.append
        )
        with self.assertNumQueries(2):
            # One pg_locks check, one pg_try_advisory_lock. No job poll, because
            # there is no source with work, and no model call.
            runner.tick()
        self.assertEqual(
            os.listdir(self.directory), ["runner.heartbeat"]
        )

"""
The runner's parts, each tested where it can be tested without a database.

The loop itself is in test_runner_loop.py, which needs one.
"""

import os
import tempfile
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from service.env import ImproperEnvironment
from service.runner import heartbeat, sources as sources_module
from service.runner.budget import WINDOW_SECONDS, SpendCeiling
from service.runner.config import RunnerConfig
from service.runner.sources import Outcome, SliceSource, Subject


def a_config(**overrides):
    values = dict(
        idle_seconds=1,
        slice_budget_seconds=5,
        heartbeat_stale_seconds=60,
        model_calls_per_hour=10,
        max_no_progress=3,
        max_resumes=3,
        sources=(),
        run_dir="/tmp/palimpsest-test-run",
    )
    values.update(overrides)
    return RunnerConfig(**values)


class ConfigTests(SimpleTestCase):
    """
    The one check worth having: a staleness threshold shorter than a quiet tick
    makes an idle runner kill itself for ever, with nothing wrong. It is caught
    at construction rather than discovered at three in the morning.
    """

    def test_a_consistent_configuration_passes(self):
        config = a_config()
        self.assertIs(config.check(), config)  # returns itself, so it chains

    def test_staleness_must_outlast_an_idle_tick_and_a_slice(self):
        with self.assertRaises(ImproperEnvironment) as raised:
            a_config(
                idle_seconds=20, slice_budget_seconds=600, heartbeat_stale_seconds=300
            ).check()
        self.assertIn("exceed", str(raised.exception))

    def test_an_idle_period_of_zero_is_refused(self):
        with self.assertRaises(ImproperEnvironment):
            a_config(idle_seconds=0, heartbeat_stale_seconds=600).check()


class HeartbeatTests(SimpleTestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.path = os.path.join(self.directory, "runner.heartbeat")

    def test_a_missing_heartbeat_is_not_stale(self):
        # The property that keeps the signal useful on a machine running the api
        # alone: no runner is not the same as a broken runner.
        self.assertIsNone(heartbeat.read(self.path)[0])
        self.assertFalse(heartbeat.is_stale(self.path, 10))

    def test_a_written_heartbeat_reads_back_fresh(self):
        written = heartbeat.write(self.path)
        moment, age = heartbeat.read(self.path)
        self.assertEqual(moment, written)
        self.assertLess(age, 5)
        self.assertFalse(heartbeat.is_stale(self.path, 10))

    def test_an_old_heartbeat_is_stale(self):
        heartbeat.write(self.path, now=datetime.now(timezone.utc) - timedelta(hours=2))
        self.assertTrue(heartbeat.is_stale(self.path, 900))

    def test_writing_leaves_no_temporary_files(self):
        # It runs once a tick, for ever: a stray temporary per write would fill
        # the volume long before anyone looked at it.
        for _ in range(5):
            heartbeat.write(self.path)
        self.assertEqual(os.listdir(self.directory), ["runner.heartbeat"])

    def test_an_unparsable_file_reads_as_missing(self):
        # Something other than the runner is writing there. Reporting an age
        # guessed from the mtime would dress that up as a working heartbeat.
        with open(self.path, "w") as stream:
            stream.write("not a timestamp")
        self.assertEqual(heartbeat.read(self.path), (None, None))


class SpendCeilingTests(SimpleTestCase):
    def setUp(self):
        self.now = 1000.0
        self.ceiling = SpendCeiling(3, clock=lambda: self.now)

    def test_under_the_ceiling_nothing_bites(self):
        self.ceiling.record(2)
        self.assertFalse(self.ceiling.exhausted())
        self.assertEqual(self.ceiling.spent, 2)

    def test_at_the_ceiling_it_bites(self):
        self.ceiling.record(3)
        self.assertTrue(self.ceiling.exhausted())

    def test_the_window_slides_rather_than_resetting_on_the_hour(self):
        # A fixed clock hour lets twice the ceiling through in two minutes
        # either side of the boundary.
        self.ceiling.record(3)
        self.now += WINDOW_SECONDS - 1
        self.assertTrue(self.ceiling.exhausted())
        self.now += 2
        self.assertFalse(self.ceiling.exhausted())

    def test_it_says_how_long_until_there_is_room(self):
        self.ceiling.record(3)
        self.now += 100
        self.assertAlmostEqual(
            self.ceiling.seconds_until_room(), WINDOW_SECONDS - 100, places=3
        )

    def test_zero_disables_it(self):
        ceiling = SpendCeiling(0, clock=lambda: self.now)
        ceiling.record(500)
        self.assertFalse(ceiling.exhausted())


class _Fixed(Subject):
    def __init__(self, key):
        self.key = key

    def fingerprint(self):
        return (self.key,)

    def run(self):
        return Outcome.WORKED

    def give_up(self, reason):
        pass


class _Source(SliceSource):
    def __init__(self, name, subject=None, yields=()):
        self.name = name
        self.subject = subject
        self._yields = yields
        self.polls = 0

    def next_subject(self):
        self.polls += 1
        return self.subject

    def yields_to(self):
        return self._yields


class ChoosingTests(SimpleTestCase):
    """
    Priority, which the old stack had implicitly and this has to state.

    Beat plus one worker slot gave the ordering for free. The explicit half was
    the guard at the top of the identity task: not "after you" but "not while you
    have anything outstanding at all".
    """

    def test_the_first_source_with_work_wins(self):
        first = _Source("first", _Fixed("a"))
        second = _Source("second", _Fixed("b"))
        source, subject = sources_module.choose([first, second])
        self.assertEqual((source.name, subject.key), ("first", "a"))

    def test_an_idle_source_is_skipped(self):
        first = _Source("first", None)
        second = _Source("second", _Fixed("b"))
        source, subject = sources_module.choose([first, second])
        self.assertEqual((source.name, subject.key), ("second", "b"))

    def test_nothing_anywhere_is_an_answer(self):
        self.assertEqual(
            sources_module.choose([_Source("first", None)]), (None, None)
        )

    def test_a_source_yields_while_another_has_outstanding_work(self):
        gather = _Source("gather-info", _Fixed("job:1"))
        scan = _Source("match-identity", _Fixed("task:1"), yields=("gather-info",))
        # Ordered scan-first on purpose: yielding must not depend on the order.
        source, subject = sources_module.choose([scan, gather])
        self.assertEqual(source.name, "gather-info")
        self.assertEqual(subject.key, "job:1")

    def test_a_yielding_source_runs_once_the_other_is_idle(self):
        gather = _Source("gather-info", None)
        scan = _Source("match-identity", _Fixed("task:1"), yields=("gather-info",))
        source, _ = sources_module.choose([scan, gather])
        self.assertEqual(source.name, "match-identity")

    def test_each_source_is_polled_at_most_once_a_choice(self):
        # next_subject() runs for every source on every tick, for ever, so the
        # choosing must not ask the same source twice in one pass.
        gather = _Source("gather-info", None)
        scan = _Source("match-identity", _Fixed("task:1"), yields=("gather-info",))
        sources_module.choose([scan, gather])
        self.assertEqual(gather.polls, 1)
        self.assertEqual(scan.polls, 1)


class LoadingTests(SimpleTestCase):
    def test_sources_are_loaded_by_dotted_path(self):
        loaded = sources_module.load(["service.runner.selftest.source"])
        self.assertEqual([source.name for source in loaded], ["selftest"])

    def test_an_empty_list_loads_nothing_and_does_not_complain(self):
        self.assertEqual(sources_module.load([]), [])

    def test_a_path_with_no_module_is_refused(self):
        with self.assertRaises(ValueError):
            sources_module.load(["source"])

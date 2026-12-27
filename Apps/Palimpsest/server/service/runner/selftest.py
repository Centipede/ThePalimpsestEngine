"""
A slice source that touches nothing, for proving the loop in the container.

The design document's build order asks for the loop to be exercised "with a slice
function that does nothing but log", to prove the lock, the heartbeat, the
restart behaviour and the fairness with nothing at stake. This is that, and it is
reachable only through `manage.py run_jobs --self-test`: it is registered by no
settings file, so there is no arrangement of the environment in which a real
stack runs it by accident.

Three subjects, because one would not show the interesting part:

  * `healthy`   -- progresses on every slice and then finishes
  * `stuck`     -- claims work and moves nothing, so the no-progress guard
                   should give up on it on the third slice and move on
  * `deferring` -- reports DEFERRED, which must make the loop sleep rather than
                   ask again immediately

A run with `--self-test` should therefore print a handful of slices, one "giving
up on selftest:stuck" at the limit, and then settle into one heartbeat per idle
period with nothing else happening.
"""

import logging

from service.runner.sources import Outcome, SliceSource, Subject

logger = logging.getLogger(__name__)


class _Demo(Subject):
    def __init__(self, key, steps, outcome=Outcome.WORKED, moves=True):
        self.key = key
        self.steps = steps
        self.done = 0
        self.outcome = outcome
        self.moves = moves
        self.given_up = None

    def fingerprint(self):
        return (self.key, self.done if self.moves else 0)

    def run(self):
        logger.info("selftest: slice of %s (%s/%s)", self.key, self.done, self.steps)
        self.done += 1
        return self.outcome

    def give_up(self, reason):
        self.given_up = reason
        logger.warning("selftest: %s was given up on: %s", self.key, reason)

    @property
    def finished(self):
        return self.given_up is not None or self.done >= self.steps


class SelfTestSource(SliceSource):
    name = "selftest"

    def __init__(self):
        self.subjects = [
            _Demo("selftest:healthy", steps=3),
            _Demo("selftest:stuck", steps=99, moves=False),
            _Demo("selftest:deferring", steps=99, outcome=Outcome.DEFERRED),
        ]

    def next_subject(self):
        for subject in self.subjects:
            if not subject.finished:
                return subject
        return None


def source():
    return SelfTestSource()

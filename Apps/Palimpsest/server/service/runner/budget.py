"""
The model-call ceiling: the one guard aimed at money rather than time.

A slice deadline bounds how long a slice may take and the no-progress watchdog
bounds how long a job may pretend to work. Neither bounds spend: a pipeline that
is working perfectly, on a book large enough, will make calls until it is done.
So the ceiling is a count per hour, from the environment, enforced in the loop.

**Held in process memory, which means a crash loop resets it.** Stated rather
than solved, and it is the reason the resume limit exists: a job that kills the
runner would otherwise have an unbounded budget, one restart at a time. Putting
the counter in the database would fix that and cost a write per call plus a
table this phase of the migration cannot add; the resume limit is the cheaper
answer to the same risk.

The window is a sliding hour over the call timestamps, not a clock hour. A fixed
hour lets twice the ceiling through in two minutes either side of the boundary,
and this is a ceiling precisely because somebody wants to leave the stack running
overnight without reading the bill afterwards.
"""

import logging
import time
from collections import deque

logger = logging.getLogger(__name__)

WINDOW_SECONDS = 3600


class SpendCeiling:
    """
    Counts model calls and says when to stop.

    The slice code records a call through `record()`; nothing here makes or sees
    a request, so a provider added later needs no change in this module -- only a
    call to `record()` where the request is made.
    """

    def __init__(self, calls_per_hour, clock=time.monotonic):
        self.calls_per_hour = calls_per_hour
        self._clock = clock
        self._calls = deque()
        self._announced = False

    def _forget_old(self):
        horizon = self._clock() - WINDOW_SECONDS
        while self._calls and self._calls[0] <= horizon:
            self._calls.popleft()

    def record(self, calls=1):
        """Note that a model call was made. Called by the slice, not the loop."""
        now = self._clock()
        for _ in range(calls):
            self._calls.append(now)

    @property
    def spent(self):
        self._forget_old()
        return len(self._calls)

    def exhausted(self):
        """
        Whether the ceiling has been reached. Logged the first time, and not
        again until spend falls back under it: this is asked once a tick, and a
        line a tick would bury the log it is supposed to explain.
        """
        if self.calls_per_hour <= 0:
            return False

        if self.spent < self.calls_per_hour:
            self._announced = False
            return False

        if not self._announced:
            logger.warning(
                "runner: model-call ceiling reached (%s in the last hour, limit "
                "%s); no further slices until the window rolls. "
                "PALIMPSEST_RUNNER_MODEL_CALLS_PER_HOUR raises it.",
                self.spent,
                self.calls_per_hour,
            )
            self._announced = True
        return True

    def seconds_until_room(self):
        """
        How long until the oldest call falls out of the window.

        What the loop sleeps when the ceiling bites, instead of the idle period:
        there is work waiting, so the ordinary "nothing to do" sleep would spin
        against the ceiling check until the hour rolled.
        """
        self._forget_old()
        if not self._calls:
            return 0
        return max(0, WINDOW_SECONDS - (self._clock() - self._calls[0]))

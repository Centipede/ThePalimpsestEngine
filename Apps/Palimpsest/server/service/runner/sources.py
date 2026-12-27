"""
What a slice source and a subject have to be.

The loop knows nothing about jobs. It asks each source, in priority order, for a
subject; it takes one slice of that subject; and it decides from the subject's
own fingerprint whether the slice did anything. Everything goal-shaped --
phases, cursors, dossiers, frontiers -- lives behind these two interfaces, in the
app that owns the models.

**Priority is declared here because the old stack's was implicit.** Beat plus a
worker at `--concurrency=1` gave the ordering for free: three periodic tasks, one
slot, whoever's tick came up. The only explicit half was a guard at the top of
the identity task, which returned early while any unfinished gather-info or
translate job existed -- so a background hunch could never delay work a person
had asked for and was waiting on. One loop has to choose, so the choice is
written down: sources are ordered, highest priority first, and a source may also
decline a turn through `yields_to`.

**Three outcomes, not a boolean.** `_slice_match_identity` in the old stack had
paths that deliberately consumed nothing and asked again on the next tick: a
model refusal during triage left the whole batch on the cursor, because dropping
it would silently lose a chapter. Under Beat those paths waited an interval.
Under a loop that only sleeps when idle they would spin immediately, having
already paid for a call -- the expensive failure mode, reached by a route the
design did not name. Hence DEFERRED: work exists, nothing was consumed, do not
treat this as progress and do not treat it as idle either.

The gather-info side arrived at the same need from the other direction: its first
phase asks a model too, and a refusal there is neither `finished` nor
`not_finished`. So DEFERRED is the contract both tenants are written to rather
than a concession to one of them.
"""

import enum
import logging
from importlib import import_module

logger = logging.getLogger(__name__)


class Outcome(enum.Enum):
    """What one slice did."""

    #: Work was consumed. The loop takes another slice immediately, and the
    #: fingerprint had better have moved.
    WORKED = "worked"

    #: There was nothing to do after all. The subject was claimed between the
    #: poll and the slice, or emptied by curation. The loop treats it as idle.
    NOTHING = "nothing"

    #: Work exists but could not be done now, and nothing was consumed. The loop
    #: sleeps and does not count it against the no-progress guard.
    DEFERRED = "deferred"


class Subject:
    """
    One thing the runner can take a slice of: a job, a task, whatever the app
    says. Subclassed in the app that owns the model.

    `key` identifies it stably across ticks and across process restarts -- the
    strike counter and the log are both keyed on it -- so it must name the row,
    not the Python object: `"job:1234"`, not `id(self)`.
    """

    #: Stable identity, e.g. "job:1234" or "identity-task:7".
    key = None

    def fingerprint(self):
        """
        A cheap tuple that changes when the subject has actually progressed.

        Taken before and after every slice. The whole no-progress watchdog is
        this method: a slice that reports WORKED with the fingerprint unchanged
        is a slice burning money without moving, and three of them in a row is
        the only evidence of that there will ever be.

        **It must carry a term for every kind of progress the subject can make.**
        The design document records the pyramid trap -- a down step writes a
        digest and changes no cursor, so a naive fingerprint stops the pyramid on
        its third step, every time, and the symptom looks like a stuck job rather
        than a wrong watchdog. Identity scanning has the same shape and two more
        of them: a `build_dossier` slice moves only the task's phase, and a
        `compare` slice moves only the candidate verdicts. A fingerprint that
        counts cursors alone abandons every scan on its third slice.
        """
        raise NotImplementedError

    def run(self):
        """Do one bounded slice. Returns an `Outcome`."""
        raise NotImplementedError

    def give_up(self, reason):
        """
        Record that the runner will not come back to this subject, and why.

        The subject owns where that goes, because only it knows what it is: a
        gather-info job has `stopped_reason` for it, while a match-identity task
        is parked dormant with a note -- its slices are attributed to the task
        and its triage batch spans several jobs, so the job column could not
        express it even if it were set.
        """
        raise NotImplementedError

    def note_resumed(self):
        """
        Called on the first subject a freshly started process claims, which is
        the subject it may have died on. Returns False to be skipped.

        Default: resuming is free and unlimited. A subject whose work can kill
        the process overrides this, counts the resumes in its own status JSON and
        gives up past the limit -- see failure mode 5 in the design document.
        """
        return True


class SliceSource:
    """
    One family of work. Subclassed in the app that owns it.

    `next_subject()` is the poll, and it runs once a tick for every source until
    one answers, so it must be one indexed query and nothing more.
    """

    #: For the log and for the source ordering in settings.
    name = None

    def next_subject(self):
        """The subject to work on now, or None. One cheap query."""
        raise NotImplementedError

    def yields_to(self):
        """
        Names of sources that must be idle before this one takes a turn.

        The ordering in `PALIMPSEST_RUNNER_SOURCES` already decides who goes
        first when several have work. This is the stronger statement the old
        identity task made: not "after you", but "not while you have anything
        outstanding at all" -- a scan that takes a slice between two gather-info
        phases still delays the gather, because the slice is a model call long.
        """
        return ()


def load(paths):
    """
    Resolve dotted paths to slice sources, in the order given.

    Data, not imports: `service` must not import `vault` or `study` to know what
    can be run, or the runner would become the one place the apps meet. Each path
    names a zero-argument callable that returns a `SliceSource`.

    An empty list is the normal state of this repository today -- nothing here
    can generate anything yet -- and the loop says so at startup rather than
    looking broken.
    """
    sources = []
    for path in paths:
        module_name, _, attribute = path.rpartition(".")
        if not module_name:
            raise ValueError(
                f"PALIMPSEST_RUNNER_SOURCES entry {path!r} is not a dotted path "
                "to a callable."
            )
        factory = getattr(import_module(module_name), attribute)
        source = factory()
        if source.name is None:
            raise ValueError(f"{path} returned a slice source with no name.")
        sources.append(source)
    return sources


def choose(sources):
    """
    The subject to work on now, and the source it came from.

    Walks the sources in priority order and returns the first subject offered,
    skipping any source whose `yields_to` names a source that still has work.
    """
    outstanding = {}

    def has_work(source):
        if source.name not in outstanding:
            outstanding[source.name] = source.next_subject()
        return outstanding[source.name] is not None

    for source in sources:
        blockers = [
            other
            for other in sources
            if other.name in source.yields_to() and has_work(other)
        ]
        if blockers:
            logger.debug(
                "runner: %s yields to %s",
                source.name,
                ", ".join(blocker.name for blocker in blockers),
            )
            continue
        if has_work(source):
            return source, outstanding[source.name]

    return None, None

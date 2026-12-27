"""
The gather-info slice source: one phase of one section's job per slice.

The highest-priority source, because a gather run is always something a person
pressed a button for and is waiting on.

**Only phases that exist are offered.** `IMPLEMENTED_PHASES` is the set this
runner can actually walk, and `next_subject()` filters on it. A job whose phase is
not in it is left alone -- queued, which is exactly what it is: queued for a
runner that can do that phase. The alternative, offering it and failing, would
burn three attempts and then advance the job past work nobody did, which reads in
the pane as a finished section that is not finished.

That set grew one entry at a time as §14's step 5 landed, and since December
2026 it holds all six: every phase a task can be planned with is walked here.
`_report_what_is_waiting` stays, because a phase added later is queued rather
than silent, and because a task written by an older version of this code can
name a phase this one does not have.

**A phase function has three answers, not two.** `finished` and `not_finished`
were enough while a phase could only progress or raise. They are not enough for a
phase that asks a language model: a refusal is neither. The old server returned
`finished` for it and leaned on the unset manifest flag to make a later run redo
the work -- which advances the job past a section nobody summarised, and that is
precisely the reading this module refuses to produce. So `deferred` is the third
answer: nothing was consumed, the job keeps its phase, and the loop sleeps
instead of paying for the same refusal again on the next tick. It maps to
`Outcome.DEFERRED`, which identity scanning already needed for the same reason.

**The grip on a job is `started_at` without `stopped_at`.** That is what the pane
reads as running, and releasing it is what stopping means. So a slice stamps
`started_at` and clears `stopped_at` when it takes the job, and stamps
`stopped_at` again when it hands it back unfinished.
"""

import logging

from django.db.models import Count
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from service.runner.sources import Outcome, SliceSource, Subject
from vault.models import (
    BackgroundJob,
    BackgroundTask,
    FacetQuery,
    get_active_facets_for_book,
)
from vault.tools import manifests, scheduling
from vault.tools.generating import blocks as generating_blocks
from vault.tools.generating import findings as generating_findings
from vault.tools.generating import pyramid as generating_pyramid
from vault.tools.generating import sectionfindings as generating_sectionfindings
from vault.tools.generating import essentials as generating_essentials
from vault.tools.pyramid import PyramidWalk

logger = logging.getLogger(__name__)

#: What a phase function answers when its model call could not be made. See the
#: module docstring: the job keeps its phase and the loop sleeps.
DEFERRED = "deferred"


# ---------------------------------------------------------------------------
# The phases
# ---------------------------------------------------------------------------


def phase_blocks_summarize(section, job):
    """
    One batch of a section's block digests, in reading order.

    **This is the phase with a cursor**, and the cursor is why it is a phase at
    all: a chapter of a hundred paragraphs is twenty calls, and a slice has to be
    able to stop between them. `remaining_blocks` holds `path_id`s, seeded lazily
    -- None means "not counted yet" and `[]` means "none left", which are
    different answers and the pane says so.

    **A failed batch is consumed like a successful one.** The generating tool
    records the failure against every block it was about and sets no flag, so a
    later run asks again; dropping the batch is what keeps one sick batch from
    costing a call per idle period for ever. That is `not_finished`, not
    `deferred`: work was consumed, and the slice after this one carries on.
    """
    blocks = list(section.contents_ordered())
    if not blocks:
        return "finished"

    force = scheduling.job_is_forced(job)
    status = job.gather_info_status or {}
    remaining = status.get("remaining_blocks")
    if remaining is None:
        remaining = manifests.pending_block_path_ids(
            blocks, essential="digest", force=force
        )
        status["remaining_blocks"] = remaining
        job.gather_info_status = status
        job.save(update_fields=["gather_info_status"])

    if not remaining:
        return "finished"

    batch_ids = remaining[: generating_blocks.BATCH_SIZE]
    by_path_id = {block.path_id: block for block in blocks}
    batch = [by_path_id[path_id] for path_id in batch_ids if path_id in by_path_id]

    rolling = generating_blocks.rolling_context_before(blocks, batch_ids[0])
    if batch:
        _dense, error = generating_blocks.blocks_summarize_batch(
            section, batch, rolling_context=rolling, force=force
        )
        if error:
            logger.warning(
                "gather-info (blocks_summarize): section %s batch %s: %s",
                section.path_full,
                ", ".join(batch_ids),
                error,
            )
    else:
        # Every path_id in this batch has gone from the section -- curation
        # deleted the blocks under the run. Dropping them from the cursor is the
        # whole of the work here.
        logger.info(
            "gather-info (blocks_summarize): section %s no longer holds %s; "
            "dropping them from the cursor.",
            section.path_full,
            ", ".join(batch_ids),
        )

    status = job.gather_info_status or {}
    status["remaining_blocks"] = remaining[len(batch_ids):]
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])

    return "finished" if not status["remaining_blocks"] else "not_finished"


def phase_blocks_find_facets(section, job):
    """
    One facet of one batch of blocks: the phase with **two** cursors.

    `remaining_facets` is the outer one and `remaining_blocks` the inner, and
    they are nested rather than crossed: a block done for people may still be
    owed for places, so the block cursor is re-seeded per facet from that
    facet's own flags. A slice does one batch of one facet, which is one call.

    The facets come from the task's `needs`, not from the book's active facets.
    What was asked for is what gets done -- a run started for people must not
    quietly also cost a pass for places.

    Finishing a facet costs one slice that consumes nothing but the cursor: it
    re-seeds for the next facet and reports `not_finished`. That is work in the
    only sense the loop cares about -- the fingerprint moves -- and it is cheaper
    than the alternative of looking ahead, which would have to read the manifest
    of every block of every remaining facet before taking any work at all.
    """
    blocks = list(section.contents_ordered())
    if not blocks:
        return "finished"

    force = scheduling.job_is_forced(job)
    status = job.gather_info_status or {}
    remaining_facets = status.get("remaining_facets")

    if remaining_facets is None:
        remaining_facets = list(
            job.of_task.gather_info.get("needs", {})
            .get("for_content", {})
            .get("facets", [])
            or []
        )
        status["remaining_facets"] = remaining_facets
        status["remaining_blocks"] = (
            manifests.pending_block_path_ids(
                blocks, facet=remaining_facets[0], force=force
            )
            if remaining_facets
            else []
        )
        job.gather_info_status = status
        job.save(update_fields=["gather_info_status"])

    if not remaining_facets:
        return "finished"

    facet = FacetQuery.objects.filter(
        machine_name_plural=remaining_facets[0]
    ).first()
    if facet is None:
        # A facet named in the task that no longer exists. Dropping it is the
        # honest answer: the alternative is a job that can never finish.
        logger.warning(
            "gather-info (blocks_find_facets): facet %r is gone; dropping it "
            "from the run over %s.",
            remaining_facets[0],
            section.path_full,
        )
        return _next_facet(job, blocks, remaining_facets, force)

    remaining_blocks = status.get("remaining_blocks") or []
    if not remaining_blocks:
        return _next_facet(job, blocks, remaining_facets, force)

    batch_ids = remaining_blocks[: generating_findings.BATCH_SIZE]
    by_path_id = {block.path_id: block for block in blocks}
    batch = [by_path_id[path_id] for path_id in batch_ids if path_id in by_path_id]

    if batch:
        _result, error = generating_findings.blocks_find_facets_batch(
            section,
            batch,
            facet,
            sibling_facets=get_active_facets_for_book(section.of_book),
            force=force,
        )
        if error:
            logger.warning(
                "gather-info (blocks_find_facets): section %s, facet %s, batch "
                "%s: %s",
                section.path_full,
                facet.machine_name_plural,
                ", ".join(batch_ids),
                error,
            )
    else:
        logger.info(
            "gather-info (blocks_find_facets): section %s no longer holds %s; "
            "dropping them from the cursor.",
            section.path_full,
            ", ".join(batch_ids),
        )

    status = job.gather_info_status or {}
    status["remaining_blocks"] = remaining_blocks[len(batch_ids):]
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])
    return "not_finished"


def phase_section_essentials_pyramid(section, job):
    """
    One step of the continuation pyramid per slice: down into a section, or up
    out of one.

    **The phase keeps no itinerary, by design.** `PyramidWalk` is rebuilt from
    the live tree every slice and asked one question -- what is the next step
    still needed? -- which is what lets a walk survive its task being replaced,
    notice sections added or moved underneath it, and get the prerequisite right
    without a second place to get it wrong: a section's up step simply cannot be
    the first needed step until everything inside its subtree is settled.

    The one thing that *is* carried in the job is `pyramid_attempts`, and it is
    not a cursor: it is how many times each step has run **this run**, which is
    what bounds a step that always fails at three attempts rather than for ever.
    It is written **before** the call, not after, so a slice killed mid-call --
    by the deadline, by a restart, by the machine -- still counted its attempt.
    Counting after would let a step that times out be retried without limit,
    which is the expensive shape of this bug rather than the visible one.

    Only one job of a task walks the pyramid: `phase_applies` gives it to the job
    whose section is the task's pyramid root, so a book-wide run is one job
    taking one step per slice rather than every job discovering it has nothing to
    do.
    """
    task_info = job.of_task.gather_info or {}
    status = job.gather_info_status or {}

    started_at = task_info.get("pyramid_started_at")
    if isinstance(started_at, str):
        started_at = parse_datetime(started_at)

    walk = PyramidWalk.for_root(
        section,
        run_started_at=started_at,
        force=bool(task_info.get("force")),
        needs=(task_info.get("needs", {}).get("for_sections", {}) or {}).get(
            "essentials"
        ),
        attempts=status.get("pyramid_attempts") or {},
    )

    step = walk.next_step()
    if step is None:
        # Either the subtree is done, or what is left has been abandoned for this
        # run -- three attempts each. The flags of an abandoned step stay unset,
        # so a later run picks it up; the job must not sit here waiting for it.
        return "finished"

    walk.note_attempt(step)
    status["pyramid_attempts"] = dict(walk.attempts)
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])

    worked = generating_pyramid.run_pyramid_step(walk, step)
    logger.info(
        "gather-info (pyramid): %s step %s over %s%s.",
        "did" if worked else "could not do",
        step.key,
        section.path_full,
        "" if worked else f" (attempt {walk.attempts[step.key]})",
    )
    return "not_finished"


def phase_section_find_facets(section, job):
    """
    One facet of the whole section per slice: the findings a paragraph cannot
    hold.

    The facet cursor once more, and the slice is deliberately *two* calls -- the
    prose analysis and the structured pass over it -- because the manifest flag
    for this phase means "every enabled variant of this facet ran without
    error", and splitting a facet's variants across slices would make that flag a
    claim nobody checked. `generating/sectionfindings.py` says why the two passes
    are two.

    A facet the section owes nothing on -- not asked for, no section variant
    enabled, already flagged -- is skipped here without a call, so a run over a
    book whose facets are all block-level costs one slice per section and no
    money.
    """
    status = job.gather_info_status or {}
    remaining_facets = status.get("remaining_facets")

    if remaining_facets is None:
        remaining_facets = list(
            job.of_task.gather_info.get("needs", {})
            .get("for_sections", {})
            .get("facets", [])
            or []
        )
        status["remaining_facets"] = remaining_facets
        job.gather_info_status = status
        job.save(update_fields=["gather_info_status"])

    if not remaining_facets:
        return "finished"

    force = scheduling.job_is_forced(job)
    owed = generating_sectionfindings.section_facets_for(
        section, remaining_facets[:1], force=force
    )

    for facet, application in owed:
        _result, error = generating_sectionfindings.section_find_facets(
            section, facet, application, force=force
        )
        if error:
            logger.warning(
                "gather-info (section_find_facets): section %s, facet %s: %s",
                section.path_full,
                facet.machine_name_plural,
                error,
            )

    status = job.gather_info_status or {}
    following = remaining_facets[1:]
    status["remaining_facets"] = following
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])
    return "not_finished" if following else "finished"


def phase_section_cluster_findings(section, job):
    """
    One facet of one section: its mentions become entities. One call per slice.

    The facet cursor again, but with no inner one: clustering reads every
    unclustered mention of the facet in the section at once, because deciding
    that two mentions are the same entity is exactly the judgement that needs to
    see them together. A section with hundreds of mentions is one large call
    rather than several small wrong ones.

    The facets are the union of what was asked for at block level and what was
    asked for as clustering on its own -- `plan_gather_info_phases` treats block
    findings as implying clustering, because unclustered occurrences are of no
    use to anyone, and this reads the same two lists back.
    """
    status = job.gather_info_status or {}
    remaining_facets = status.get("remaining_facets")

    if remaining_facets is None:
        needs = job.of_task.gather_info.get("needs", {})
        asked = list(needs.get("for_content", {}).get("facets", []) or [])
        for name in needs.get("for_contexts", {}).get("facets", []) or []:
            if name not in asked:
                asked.append(name)
        remaining_facets = asked
        status["remaining_facets"] = remaining_facets
        job.gather_info_status = status
        job.save(update_fields=["gather_info_status"])

    if not remaining_facets:
        return "finished"

    facet = FacetQuery.objects.filter(
        machine_name_plural=remaining_facets[0]
    ).first()

    if facet is None:
        logger.warning(
            "gather-info (section_cluster_findings): facet %r is gone; dropping "
            "it from the run over %s.",
            remaining_facets[0],
            section.path_full,
        )
    else:
        _result, error = generating_findings.section_cluster_findings(
            section, facet, force=scheduling.job_is_forced(job)
        )
        if error:
            logger.warning(
                "gather-info (section_cluster_findings): section %s, facet %s: %s",
                section.path_full,
                facet.machine_name_plural,
                error,
            )

    status = job.gather_info_status or {}
    following = remaining_facets[1:]
    status["remaining_facets"] = following
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])
    return "not_finished" if following else "finished"


def _next_facet(job, blocks, remaining_facets, force):
    """
    Move the outer cursor on, and re-seed the inner one for the facet now first.

    Re-seeded rather than reused: `pending_block_path_ids` answers per facet, and
    a block already done for people may be owed for places.
    """
    following = remaining_facets[1:]
    status = job.gather_info_status or {}
    status["remaining_facets"] = following
    status["remaining_blocks"] = (
        manifests.pending_block_path_ids(blocks, facet=following[0], force=force)
        if following
        else []
    )
    job.gather_info_status = status
    job.save(update_fields=["gather_info_status"])
    return "not_finished" if following else "finished"


def phase_section_essentials(section, job):
    """
    One section's digest and outline, in one call.

    One slice per section and no cursor: the call is indivisible, so there is
    nothing a cursor could bookmark. The phase is therefore `finished` the
    moment the call succeeds -- or `deferred`, which leaves the job exactly
    where it was for a later tick to try again.
    """
    needs = (
        job.of_task.gather_info.get("needs", {}).get("for_sections", {})
        .get("essentials")
        or None
    )
    _result, error = generating_essentials.section_gather_essentials(
        section, needs=needs, force=scheduling.job_is_forced(job)
    )
    if error:
        logger.warning(
            "gather-info (section_essentials): section %s deferred: %s",
            section.path_full,
            error,
        )
        return DEFERRED
    return "finished"


#: The phases this runner can walk: phase name -> the function that walks one
#: slice of it, `(section, job) -> "finished" | "not_finished" | "deferred"`.
#:
#: One entry per phase whose counterpart in `vault/tools/generating/` exists.
#: The six names are the `JobGatherInfoStatus.phase` values, and since December
#: 2026 all six are here.
PHASES = {
    "blocks_find_facets": phase_blocks_find_facets,
    "blocks_summarize": phase_blocks_summarize,
    "section_cluster_findings": phase_section_cluster_findings,
    "section_essentials": phase_section_essentials,
    "section_essentials_pyramid": phase_section_essentials_pyramid,
    "section_find_facets": phase_section_find_facets,
}

#: Derived, so that there is one list and not two to keep in step.
IMPLEMENTED_PHASES = frozenset(PHASES)

#: Attempts one step of one phase gets within a single run before it is skipped.
#: The manifest flag stays unset, so a later run picks the step up again -- which
#: is why skipping is the right answer and failing the job is not.
MAX_STEP_ATTEMPTS = 3


class GatherInfoJob(Subject):
    """One job of a gather-info task: one section, at one phase."""

    def __init__(self, job):
        self.job = job
        self.key = f"job:{job.pk}"

    # --- what the loop asks --------------------------------------------------

    def fingerprint(self):
        """
        Phase, both cursors, the attempt total, the pyramid's next step -- and
        whether the job is done.

        The fourth term is not decoration. A pyramid down step writes a digest and
        changes nothing in the cursor, because the itinerary is recomputed from
        the live tree every tick by design; without a term the pyramid moves, the
        no-progress watchdog stops the phase on its third step every time, and
        the symptom looks like a stuck job rather than a wrong watchdog.

        **The fifth came from the first phase that was actually walked.**
        `section_essentials` keeps no cursor and is often the last phase in a
        plan, so the slice that completes it advances nothing: the phase name
        stays put and `advance_phase` finishes the job instead. Nothing would be
        abandoned today -- a finished job is filtered out of the poll and never
        offered a second slice, so no strike can follow the first -- but a
        fingerprint that cannot see the most productive slice of a phase is the
        same shape as the two mistakes §14 records, and the term costs nothing.
        `matching` has the same term for the same reason, as its seventh.
        """
        status = self.job.gather_info_status or {}
        attempts = status.get("pyramid_attempts") or {}
        return (
            status.get("phase"),
            len(status.get("remaining_facets") or []),
            len(status.get("remaining_blocks") or []),
            sum(attempts.values()),
            self._pyramid_step(),
            self.job.finished_at is not None,
        )

    def _pyramid_step(self):
        """
        The pyramid's next step, or None when this job is not in that phase.

        Asked of the live tree, like the phase itself does. It is one query, and
        only in the one phase where it is the only thing that moves.
        """
        status = self.job.gather_info_status or {}
        if status.get("phase") != scheduling.PYRAMID_PHASE:
            return None
        if self.job.in_section is None:
            return None
        task_info = self.job.of_task.gather_info or {}
        walk = PyramidWalk.for_root(
            self.job.in_section,
            force=bool(task_info.get("force")),
            needs=(task_info.get("needs", {}).get("for_sections", {}) or {}).get(
                "essentials"
            ),
            attempts=status.get("pyramid_attempts") or {},
        )
        return walk.report().get("next_step")

    def run(self):
        """
        One phase slice, and one of the loop's three outcomes.

        The phase function says `finished` when this section has no more of this
        phase owing, which is when the job advances; `not_finished` means the
        slice did its batch and the next one continues. Both consumed work, so
        the loop takes another slice at once -- a gather run is something
        somebody is waiting on.

        `deferred` is the third answer and means the opposite: the call could not
        be made, nothing was written, and the job stays exactly where it is. The
        loop sleeps on it and records no no-progress strike, because nothing was
        claimed. The grip is released either way.
        """
        status = self.job.gather_info_status or {}
        phase = status.get("phase")
        section = self.job.in_section

        if section is None:
            # Nothing to do a phase *to*. Finishing it is the only outcome that
            # terminates: every phase function dereferences the section, so such
            # a job used to raise, be stamped stopped_at, and be picked again on
            # every tick for ever -- which also kept its task from ever being
            # deleted.
            logger.warning("gather-info: job %s has no section; finishing it.", self.job.pk)
            self.job.finished_at = timezone.now()
            self.job.started_at = None
            self.job.stopped_at = None
            self.job.save(update_fields=["finished_at", "started_at", "stopped_at"])
            scheduling.delete_task_if_finished(self.job.of_task)
            return Outcome.NOTHING

        walker = PHASES.get(phase)
        if walker is None:
            # next_subject() filters on PHASES, so reaching this means the two
            # disagree -- a bug here, not a missing feature.
            raise NotImplementedError(
                f"No implementation for phase {phase!r}; next_subject() and "
                f"PHASES disagree."
            )

        if not self.take():
            return self._vanished("before its slice began")

        try:
            outcome = walker(section, self.job)
        except BaseException:
            # The grip has to be let go even when the slice failed, or the pane
            # shows this job as running for ever. The attempt itself is the phase
            # function's own accounting (MAX_STEP_ATTEMPTS), and the loop logs
            # and declines to call it work.
            #
            # BaseException, not Exception: the slice deadline is a control-flow
            # signal and deliberately does not derive from Exception, so a narrow
            # catch here would let an alarm leave this job holding its grip --
            # which is the one state the pane cannot tell from work in progress.
            self.release()
            raise

        if outcome == DEFERRED:
            # Nothing was consumed and nothing was claimed, so the phase, the
            # cursors and the manifest are all as they were. Advancing here is
            # what the old server did, and it is how a section nobody summarised
            # comes to read as finished.
            self.release()
            return Outcome.DEFERRED

        if outcome == "finished":
            following = scheduling.advance_phase(self.job)
            logger.info(
                "gather-info: job %s finished %s; %s",
                self.job.pk,
                phase,
                f"now at {following}" if following else "job done",
            )
        else:
            self.release()

        scheduling.delete_task_if_finished(self.job.of_task)
        return Outcome.WORKED

    def _vanished(self, when):
        """
        This job's row is gone. Idle, not work, and nothing to give up on.

        NOTHING is what `sources.py` already defines for a subject claimed or
        emptied between the poll and the slice, and a deleted job is that case.
        It earns no no-progress strike, which is right: nothing was claimed.

        Only the grip reports this, because only the grip is taken before the
        money is spent. A job deleted *during* the call is a slice that did its
        work and then found its bookkeeping gone -- the records it wrote are the
        durable half and are already written, so that slice reports WORKED and
        the writes that would have advanced a deleted row quietly touch nothing.
        """
        logger.info(
            "gather-info: job %s was deleted %s; nothing to record.",
            self.job.pk,
            when,
        )
        return Outcome.NOTHING

    def give_up(self, reason):
        self.job.stopped_reason = reason
        self.job.stopped_at = timezone.now()
        touched = BackgroundJob.objects.filter(pk=self.job.pk).update(
            stopped_reason=reason, stopped_at=self.job.stopped_at
        )
        if not touched:
            # Nothing to give up on: the row went away while the watchdog was
            # deciding. Writing it back would recreate a job nobody wants.
            return
        scheduling.delete_task_if_finished(self.job.of_task)

    def note_resumed(self):
        """
        Count one resume of this job, and refuse past the limit.

        A job that kills the process would otherwise be restarted for ever, and
        the spend ceiling lives in process memory -- so a crash loop would hand
        it a fresh budget every time. This is what bounds that.

        The count goes in the existing status JSON, which is not DDL. Written
        with the key absent meaning zero, so the old worker's rows read as never
        resumed, which is true.
        """
        status = self.job.gather_info_status or {}
        resumes = int(status.get("resumes") or 0) + 1
        status["resumes"] = resumes
        self.job.gather_info_status = status
        self.job.save(update_fields=["gather_info_status"])

        from service.runner.config import from_environment

        limit = from_environment().max_resumes
        if resumes > limit:
            self.give_up(BackgroundJob.StopReason.RESUME_LIMIT)
            return False
        return True

    # --- the grip ------------------------------------------------------------

    def take(self):
        """
        Claim the job, and say whether it was still there to claim.

        Through the queryset rather than `save()`: see `reset_job_to`, which
        records what a live run cost to learn. An UPDATE that matches no row
        means the job was deleted between the poll and here -- which is cheap
        news, because it arrives before the model call rather than after it.
        """
        self.job.started_at = timezone.now()
        self.job.stopped_at = None
        self.job.stopped_reason = None
        return bool(
            BackgroundJob.objects.filter(pk=self.job.pk).update(
                started_at=self.job.started_at, stopped_at=None, stopped_reason=None
            )
        )

    def release(self):
        """
        Let go of the grip. Silent when the row is gone.

        Also called from the failure path, where an exception about the job
        having been deleted would replace the exception that actually matters.
        """
        self.job.stopped_at = timezone.now()
        BackgroundJob.objects.filter(pk=self.job.pk).update(
            stopped_at=self.job.stopped_at
        )


class GatherInfoSource(SliceSource):
    name = "gather-info"

    def __init__(self):
        # Which unimplemented phases have already been reported, so that the
        # explanation below is written once per phase and not once per tick.
        self._reported = set()

    def next_subject(self):
        """
        The oldest unfinished job at a phase this runner can walk.

        One indexed query, and it runs every tick: `started_at` order is what
        makes a job already in progress the next one picked, so a task is walked
        through rather than sampled across.
        """
        job = None
        if IMPLEMENTED_PHASES:
            job = (
                BackgroundJob.objects.filter(
                    of_task__goal=BackgroundTask.Goal.GATHER_INFO,
                    finished_at__isnull=True,
                    stopped_reason__isnull=True,
                    gather_info_status__phase__in=sorted(IMPLEMENTED_PHASES),
                )
                .select_related("of_task", "in_section", "in_section__of_book")
                .order_by("started_at", "pk")
                .first()
            )

        if job is None:
            self._report_what_is_waiting()
            return None
        return GatherInfoJob(job)

    def _report_what_is_waiting(self):
        """
        Say, once per phase, that there are jobs here this runner cannot walk.

        **Because the alternative is silence, and silence was wrong.** Leaving a
        job at an unbuilt phase queued is right -- offering it and failing it
        would spend three attempts and then advance it past work nobody did --
        but the first person to press the button on a fresh stack got a task,
        eight jobs, and a runner log that said nothing at all. "Queued" is the
        truth, and a truth nobody can find is not much better than a lie.

        One extra query, and only on a tick that found no work of its own.
        """
        # Grouped in the database -- one row per phase, not one per job -- and
        # **not** filtered with `.exclude()`: a job whose JSON has no `phase` key
        # would vanish from an exclude, which is the trap `matching.next_task()`
        # is written out at length about. Phases are few; the sorting out happens
        # here, where a missing phase is simply not a phase.
        counted = {
            row["gather_info_status__phase"]: row["jobs"]
            for row in BackgroundJob.objects.filter(
                of_task__goal=BackgroundTask.Goal.GATHER_INFO,
                finished_at__isnull=True,
                stopped_reason__isnull=True,
            )
            .values("gather_info_status__phase")
            .annotate(jobs=Count("pk"))
        }

        for phase, jobs in sorted(counted.items(), key=lambda pair: str(pair[0])):
            if not phase or phase in IMPLEMENTED_PHASES:
                continue
            if phase in self._reported:
                continue
            self._reported.add(phase)
            logger.warning(
                "gather-info: %s job(s) are queued at phase %r, which this "
                "runner cannot walk: the generating half of it is not built "
                "(section 14, step 5 of the migration document). They will wait "
                "here, unstarted, until it is -- nothing is lost and nothing "
                "will be retried. Implemented phases: %s.",
                jobs,
                phase,
                ", ".join(sorted(IMPLEMENTED_PHASES)) or "none",
            )


def source():
    return GatherInfoSource()

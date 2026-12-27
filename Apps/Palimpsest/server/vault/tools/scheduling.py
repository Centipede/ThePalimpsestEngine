"""
Planning a gather-info run: what phases it needs, and the rows that record it.

Pure database work and pure logic, like everything else in `vault/tools/`. It
makes no model call and imports no client; it decides what a run *would* do and
writes the task and its jobs. The runner is what then walks them -- and until
there is one, these rows are simply read back by `active_background_task/`,
which is harmless and fully testable.

**The phase list belongs to the task, not to the job.** Every job of a task runs
every phase in `estimated_phases`, in order, because the list describes what was
asked for rather than what one section needs. The single exception is the pyramid,
which has to be walked depth-first across the whole subtree in one order, so
exactly one job walks it on behalf of all of them -- see `phase_applies`.
"""

import logging

from django.db import transaction
from django.utils import timezone

from vault.models import BackgroundJob, BackgroundTask, LSSection
from vault.tools.essentials import ABSORBED

logger = logging.getLogger(__name__)

#: The phase that walks a subtree depth-first, writing each section's
#: representation in the context of the book and then absorbing it upward.
PYRAMID_PHASE = "section_essentials_pyramid"


def plan_gather_info_phases(needs):
    """
    The phases a run with these needs has to go through, in order.

    Two of the five decisions here are not obvious:

      * **Clustering is implied by block-level facet work.** It can be asked for
        on its own through `for_contexts`, but finding new block findings always
        implies it, because unclustered occurrences are of no use to anyone.
      * **The pyramid subsumes the plain section-essentials phase.** Its down
        step *is* that call, with the ascent context added. Planning both would
        let the plain phase overwrite a section's absorbed summaries with
        own-text ones, in an order nobody controls.
    """
    phases = []
    if "digest" in needs.for_content.essentials:
        phases.append("blocks_summarize")

    if needs.for_content.facets:
        phases.append("blocks_find_facets")

    if needs.for_content.facets or needs.for_contexts.facets:
        phases.append("section_cluster_findings")

    if needs.for_sections.facets:
        phases.append("section_find_facets")

    if ABSORBED in needs.for_sections.essentials:
        phases.append(PYRAMID_PHASE)
    elif needs.for_sections.essentials:
        phases.append("section_essentials")

    return phases


def pyramid_root_pf(task):
    """
    The `path_full` of the section whose job owns this task's pyramid walk.

    Recorded by whoever created the task. Elected and cached here when it is
    missing -- the shallowest section among the task's jobs is the subtree root
    the endpoint would have named -- so that a task made by an older code path
    walks once instead of walking N times.
    """
    recorded = task.gather_info.get("pyramid_root_pf")
    if recorded:
        return recorded

    sections = [
        job.in_section
        for job in task.jobs.filter(in_section__isnull=False).select_related(
            "in_section"
        )
    ]
    if not sections:
        return None

    root = min(sections, key=lambda section: (len(section.path), str(section.path)))
    task.gather_info["pyramid_root_pf"] = str(root.path_full)
    task.gather_info.setdefault(
        "pyramid_started_at", timezone.now().isoformat()
    )
    task.save(update_fields=["gather_info"])
    return task.gather_info["pyramid_root_pf"]


def phase_applies(job, phase):
    """Whether this job is the one that does this phase."""
    if phase != PYRAMID_PHASE:
        return True
    if job.in_section is None:
        return False
    return str(job.in_section.path_full) == pyramid_root_pf(job.of_task)


def job_is_forced(job):
    """Whether this task was started with force, i.e. regenerate what is done."""
    return bool(job.of_task.gather_info.get("force", False))


def create_gather_info_task(section, needs, force=False):
    """
    Make one gather-info task over a section and its descendants, replacing
    whatever was already running over them.

    Shared by every endpoint that starts gathering, so that the pyramid's root
    and start time are recorded in one place. A task without them has to elect a
    root by guesswork, and a forced pyramid with no start time cannot tell a step
    it has already done *this run* from one it has not -- which is the difference
    between finishing and looping.

    Returns (task, None) or (None, reason).
    """
    target_sections = LSSection.objects.filter(pk=section.pk) | section.descendants()

    info = BackgroundTask.TaskGatherInfo(
        needs=needs,
        estimated_phases=[],
        force=force,
        pyramid_root_pf=str(section.path_full),
        pyramid_started_at=timezone.now(),
    )
    info.estimated_phases = plan_gather_info_phases(info.needs)

    if not info.estimated_phases:
        # Said before anything is deleted: asking for a run that would do nothing
        # must not take away the run that is already going.
        return None, "No phases planned based on requirements"

    count = target_sections.count()
    title = (
        f"Gather info for {section.of_book.abbrev}|{section.path_full} "
        f"and {count - 1} descendants"
    )

    with transaction.atomic():
        existing_jobs = BackgroundJob.objects.filter(
            in_section__in=target_sections
        ).distinct()
        replaced = BackgroundTask.objects.filter(jobs__in=existing_jobs).distinct()
        # Only gather-info tasks: a match-identity task has jobs in these same
        # sections and must survive -- it is woken and re-seeded, never replaced,
        # and deleting it would take a dossier and a frontier with it.
        replaced = replaced.filter(goal=BackgroundTask.Goal.GATHER_INFO)
        replaced_count = replaced.count()
        if replaced_count:
            logger.info(
                "gather-info: replacing %s task(s) already running over %s",
                replaced_count,
                section.path_full,
            )
        replaced.delete()

        task = BackgroundTask(
            goal=BackgroundTask.Goal.GATHER_INFO,
            title=title,
            in_book=section.of_book,
        )
        task.set_gather_info_obj(info)
        task.save()

        for target in target_sections:
            job = BackgroundJob(in_section=target, of_task=task)
            job.gather_info_status = {
                "remaining_blocks": None,
                "remaining_facets": None,
                "pyramid_attempts": None,
            }
            phase = next(
                (
                    candidate
                    for candidate in info.estimated_phases
                    if phase_applies(job, candidate)
                ),
                None,
            )
            if phase is None:
                # Nothing here for this section to do by itself: the pyramid is
                # walked by the root's job. Finishing it now saves a tick per
                # section before any real work starts, which on a large book is
                # the difference between minutes and an hour.
                #
                # The 'phase' key is left ABSENT rather than set to None: a
                # stored JSON null still matches a phase__isnull=False filter,
                # so a null would make the runner pick this job up for ever.
                job.finished_at = timezone.now()
            else:
                job.gather_info_status["phase"] = phase
            job.save()

    return task, None


def next_phase_after(job, current_phase):
    """The phase after `current_phase` in this task's plan, or None."""
    phases = job.of_task.gather_info.get("estimated_phases", [])
    if not phases:
        logger.error("gather-info: task %s has no estimated_phases", job.of_task_id)
        return None
    try:
        index = phases.index(current_phase)
    except ValueError:
        logger.error(
            "gather-info: phase %r is not in %s for task %s",
            current_phase,
            phases,
            job.of_task_id,
        )
        return None
    if index + 1 < len(phases):
        return phases[index + 1]
    return None


def reset_job_to(job, phase):
    """
    Point a job at `phase` with empty cursors and no grip on it.

    The cursors go back to None rather than to [], because None means "not yet
    seeded" and [] means "done" -- the seeding is lazy so that a job can be
    created before anyone has counted the work in its section.

    **Written through the queryset, not through `save()`**, and that is not
    housekeeping. The row can be gone by the time a slice writes it back:
    `create_gather_info_task` replaces whatever was running over a subtree, so
    somebody pressing the button again deletes the job the runner is holding --
    a slice is a model call long. A bare `save()` whose UPDATE matches no row
    falls through to an **INSERT** and puts the row back, which is how a live run
    found this: a job of a deleted task, reinserted, failing on the task foreign
    key. `save(update_fields=...)` raises `NotUpdated` instead, which is no
    better here, because Django raises it inside its own
    `atomic(savepoint=False)` and that marks any surrounding transaction for
    rollback -- an error that poisons the caller's transaction is not a
    recoverable one. An `UPDATE` that matches nothing is simply an update of
    nothing, which is the truth of the situation.

    Returns whether the row was still there.
    """
    job.gather_info_status["phase"] = phase
    job.gather_info_status["remaining_blocks"] = None
    job.gather_info_status["remaining_facets"] = None
    job.gather_info_status["pyramid_attempts"] = None
    job.started_at = None
    job.stopped_at = None
    return bool(
        BackgroundJob.objects.filter(pk=job.pk).update(
            gather_info_status=job.gather_info_status,
            started_at=None,
            stopped_at=None,
        )
    )


def advance_phase(job):
    """
    Move a job to its next applicable phase, or finish it.

    A phase another job of this task does on behalf of all of them is skipped
    here rather than making every job spend a tick discovering it has nothing to
    do -- on a large book that is the difference between minutes and an hour.
    """
    phase = job.gather_info_status.get("phase")
    following = next_phase_after(job, phase)
    while following and not phase_applies(job, following):
        following = next_phase_after(job, following)

    if following:
        reset_job_to(job, following)
        return following

    job.finished_at = timezone.now()
    job.started_at = None
    job.stopped_at = None
    # Through the queryset, for the reason reset_job_to gives: a job deleted
    # under the slice that finished it must not be put back.
    BackgroundJob.objects.filter(pk=job.pk).update(
        finished_at=job.finished_at, started_at=None, stopped_at=None
    )
    return None


def delete_task_if_finished(task):
    """
    A gather-info task is its own progress record and is thrown away once there
    is no work left in it. The durable record of what was done is the processing
    manifest, which is why losing the task loses nothing.

    **Only gather-info.** A match-identity task goes dormant and waits to be
    woken; deleting it would take the dossier's bookkeeping and the frontier with
    it.
    """
    if task.goal != BackgroundTask.Goal.GATHER_INFO:
        return False
    if task.jobs.filter(finished_at__isnull=True).exists():
        return False
    logger.info("gather-info: task %s is finished; deleting it and its jobs.", task.pk)
    task.delete()
    return True

"""
Background work: the task rows, and the shapes of what they carry.

**Nothing in this backend runs any of them.** The worker that did is not part of
this migration, and the endpoints that would start a task answer 501 instead of
writing a row nothing can pick up -- a queued job no worker will ever take is
worse than an honest refusal.

The models are here for two reasons. The live table holds rows a running server
is working through, so this Django has to be able to read them; and
`active_background_task/` is a read-only endpoint the frontend polls, which must
report what is actually happening rather than silence.

One field here is ahead of that: `BackgroundJob.stopped_reason` is written by a
runner this backend does not have yet. It is here early on purpose -- it is a
column, and a column during phase B has to be added from the old project and
mirrored here (see BackendMigration.md section 2), which is not something to be
doing on the evening the watchdog that needs it is written.

The pydantic classes beside each model document the JSON columns' real shapes.
Nothing validates against them on the way in -- the running worker writes those
columns and uses `None` in places a strict model would reject -- so they are for
reading, and for the code that eventually replaces that worker.
"""

import datetime
from typing import Dict, List, Literal, Optional

from django.db import models
from pydantic import BaseModel

from vault.models import defaults


class BackgroundTask(models.Model):
    """
    One long-running intention: gather info for a book, match an identity.

    A task fans out into jobs, usually one per section.
    """

    class Goal(models.TextChoices):
        TRANSLATE = "translate", "Translate"
        GATHER_INFO = "gather-info", "Gather Info"
        MATCH_IDENTITY = "match-identity", "Match Identity"

    class GIOrderList(BaseModel):
        facets: List[str]
        essentials: List[str]

    class GIContextList(BaseModel):
        """
        The grouping level. A context is the clustering of a section's block
        findings into one entity per facet, so this level only ever carries
        facets -- there is nothing of the 'digest' / 'outline' kind to gather.
        """

        facets: List[str]

    class GINeeds(BaseModel):
        for_sections: "BackgroundTask.GIOrderList"
        for_segments: "BackgroundTask.GIOrderList"
        for_contexts: "BackgroundTask.GIContextList"
        for_content: "BackgroundTask.GIOrderList"

    class TaskGatherInfo(BaseModel):
        needs: "BackgroundTask.GINeeds"
        estimated_phases: List[str]
        # Regenerate even where the processing manifest says the work is done.
        force: bool = False

        # The pyramid phase is walked depth-first by ONE of the task's jobs on
        # behalf of all of them, because a section's representation has to be
        # written after the subtrees before it. `pyramid_root_pf` names that
        # job's section; `pyramid_started_at` is what tells a forced step it has
        # already run in this run, and so stops force from looping forever.
        pyramid_root_pf: Optional[str] = None
        pyramid_started_at: Optional[datetime.datetime] = None

    class MatchFrontier(BaseModel):
        """
        How far the identity scan has reached out from the chapter the user was
        reading.

        The seed is the section whose context the user linked by hand. Sections
        are examined outwards from it in reading order, `radius` rings at a time,
        and only sections that actually hold an unidentified context of the right
        facet are ever enqueued.
        """

        seed_section_pf: str
        radius: int = 0
        exhausted: bool = False

    class TaskMatchIdentity(BaseModel):
        """
        Unlike a gather-info task, a match-identity task is not deleted when it
        runs out of work: it goes `dormant` and is re-woken, with a fresh seed,
        the next time the user links a context to the same identity.
        """

        phase: Literal["build_dossier", "scanning", "dormant"] = "build_dossier"
        frontier: "BackgroundTask.MatchFrontier"
        force: bool = False
        note: Optional[str] = None  # why a dormant task went dormant

        # The runner's own bookkeeping, added December 2026 and deliberately
        # keys rather than columns -- phase B forbids DDL from this side, and
        # neither of these is a fact about the scan so much as about the
        # process walking it.
        #
        # `retry_not_before` is set when a slice could not do its work and
        # consumed nothing: a refused triage call leaves the whole batch on the
        # cursor, and the loop has no clock to space the retries out with.
        # `resumes` counts how many times a fresh process has claimed this task
        # first, which is what bounds a crash loop -- the spend ceiling lives in
        # process memory, so every restart would otherwise hand it a new budget.
        # A string, and NOT a datetime, on purpose. The runner's poll excludes a
        # task whose retry time has not come with
        # `match_identity__retry_not_before__gt=<now>`, which is a **string**
        # comparison inside the JSON column -- and pydantic renders a UTC
        # datetime as '...Z' where Python's own isoformat() renders '...+00:00'.
        # Two spellings of one instant, compared as text, is a bug that would
        # show up as a scan that resumes early or late by an amount nobody can
        # account for. Both sides use isoformat(), and this field keeps whatever
        # it is given.
        retry_not_before: Optional[str] = None
        resumes: int = 0

    goal = models.CharField(max_length=50, choices=Goal.choices)
    title = models.CharField(
        max_length=200, null=True, blank=True, help_text="Optional title for the task"
    )
    in_book = models.ForeignKey(
        "vault.Book",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="background_tasks",
    )

    language_target = models.CharField(max_length=10)

    gather_info = models.JSONField(
        default=dict, help_text="Pydantic model: TaskGatherInfo"
    )

    for_identity = models.ForeignKey(
        "vault.FoundIdentity",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="background_tasks",
        help_text="There is one match-identity task per found identity.",
    )
    match_identity = models.JSONField(
        default=dict, help_text="Pydantic model: TaskMatchIdentity"
    )
    last_sliced_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the runner last did a slice of work for this task. "
        "Round-robins fairly between identities.",
    )

    class Meta:
        db_table = "testbooks_backgroundtask"

    def __str__(self):
        # in_book is nullable, so do not assume it: an admin list page must not raise.
        where = (
            self.in_book.machine_name
            if self.in_book_id
            else (self.title or f"task {self.pk}")
        )
        return f"{self.goal.title()}: {where}"

    def section_jobs(self):
        return self.jobs.filter(in_section__isnull=False).order_by(
            "in_section__path_full"
        )

    def get_match_identity_obj(self):
        if not self.match_identity:
            return None
        return self.TaskMatchIdentity.model_validate(self.match_identity)

    def set_match_identity_obj(self, obj):
        # mode='json' because the payload is destined for a JSONField, which
        # cannot store a datetime or an enum -- and the gather-info payload next
        # door carries one, so the habit is worth keeping on both.
        self.match_identity = obj.model_dump(mode="json")

    def get_gather_info_obj(self):
        if not self.gather_info:
            return None
        return self.TaskGatherInfo.model_validate(self.gather_info)

    def set_gather_info_obj(self, obj):
        self.gather_info = obj.model_dump(mode="json")


class BackgroundJob(models.Model):
    """One slice of a task, almost always scoped to a single section."""

    class JobGatherInfoStatus(BaseModel):
        """
        The cursor the runner walks. Documentation of the real shape -- nothing
        validates against it, and it should stay that way until the runner stops
        using `None`.

        `None` on either cursor means "not yet seeded" and `[]` means "done"; the
        seeding is lazy so that a job can be created before anyone has counted
        the work in its section. That is why both are Optional rather than
        defaulting to an empty list, which would read as "done".

        `pyramid_attempts` is the odd one out: it is not a cursor. The pyramid
        phase recomputes its itinerary from the live tree every tick and takes
        the first step still needed, so there is no order to remember -- only how
        many times each step has failed, which is what bounds the retries.
        """

        phase: Optional[
            Literal[
                "blocks_summarize",
                "blocks_find_facets",
                "section_cluster_findings",
                "section_find_facets",
                "section_essentials",
                "section_essentials_pyramid",
            ]
        ] = None
        remaining_facets: Optional[List[str]] = None  # machine_name_plural
        remaining_blocks: Optional[List[str]] = None  # LSContent.path_id
        # 'down:<path_full>' / 'up:<path_full>' -> failures
        pyramid_attempts: Optional[Dict[str, int]] = None

        # How many times a freshly started runner has claimed this job first.
        # Absent means none, which is what the old worker's rows say and is
        # true of them. See TaskMatchIdentity.resumes for why it is counted.
        resumes: int = 0

    class JobMatchIdentityStatus(BaseModel):
        """
        Per-section cursor for a match-identity job: the contexts in this section
        still to be triaged against the identity. Same None/[] convention.
        """

        remaining_context_ids: Optional[List[int]] = None

    class StopReason(models.TextChoices):
        """
        Why the runner will not pick this job up again.

        Two values, because only two things stop a *job*. A step that exhausts
        MAX_STEP_ATTEMPTS is skipped so the rest of the subtree can still be
        done, and the slice deadline and the spend ceiling act on the process,
        not on the job -- none of those three belongs here.

        Django does not enforce choices in the database, so adding a value later
        is a model-only change and needs no migration. That is the whole reason
        this is a slug rather than an integer code.
        """

        NO_PROGRESS = "no_progress", "No progress"
        RESUME_LIMIT = "resume_limit", "Resumed too often"

    of_task = models.ForeignKey(
        BackgroundTask, on_delete=models.CASCADE, related_name="jobs"
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="background_jobs",
    )

    gather_info_status = models.JSONField(
        default=defaults.gather_info_status,
        help_text="Pydantic model: JobGatherInfoStatus",
    )
    match_identity_status = models.JSONField(
        default=defaults.match_identity_status,
        help_text="Pydantic model: JobMatchIdentityStatus",
    )

    started_at = models.DateTimeField(null=True, blank=True)
    stopped_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Set only when the runner has given up on this job, and NULL every other
    # time -- which makes it the only way to tell an abandoned job from an
    # ordinary one.
    #
    # `stopped_at` does not mean "abandoned". It is the thread's grip: started
    # and not stopped means a thread holds the job right now, and stopping is
    # what releasing a slice does. A job between slices and a job nothing will
    # ever return to carry exactly the same pair of timestamps, so without this
    # column the difference cannot be expressed at all -- let alone shown to the
    # person looking at the pane.
    #
    # Rows the old worker left behind predate the column and are NULL, so NULL
    # also covers "stopped before anything recorded why". From here those two
    # are the same answer: nothing claims this job was given up on.
    stopped_reason = models.CharField(
        max_length=32,
        choices=StopReason.choices,
        null=True,
        blank=True,
        help_text="Why the runner gave up on this job. Null: it did not.",
    )

    class Meta:
        db_table = "testbooks_backgroundjob"

    def __str__(self):
        # in_section is nullable, so do not assume it.
        where = (
            self.in_section.path_full if self.in_section_id else f"job {self.pk}"
        )
        return f"{self.of_task.goal.title()}: {where}"

"""
The identity-scan slice source: one bounded slice of one identity per tick.

**The subject is the task, not a job.** A triage batch deliberately spans several
of the task's jobs -- one call carries the dossier once and up to `TRIAGE_BATCH`
questions, so bundling names from several chapters is what makes it cheap -- and
the per-job cursor only records which contexts each section has had looked at. So
there is no one job a slice belongs to, progress is a property of the task, and
giving up is parking the task rather than stopping a job.

**It yields to gather-info.** Not "after you" but "not while you have anything
outstanding at all": a slice is a model call long, so a scan that squeezed one in
between two gather phases would still delay the work somebody is sitting and
waiting for. The old stack said the same thing with an early return at the top of
`run_match_identity_jobs`.

**Order of preference inside a slice**, which is deliberate and is not the
cheapest-first order: build the dossier, then compare whatever is already
waiting, then triage more. Comparing before triaging puts a readable proposal in
front of the user after a couple of ticks instead of after the whole book has been
triaged.

**Three outcomes, and the deferral is the important one.** A triage call that
comes back refused consumes nothing -- the batch stays on the cursor, because
dropping it would silently lose a chapter -- and under Beat that path waited an
interval before asking again. A loop that only sleeps when idle would ask again
immediately, having already paid for a call. So those paths answer DEFERRED, and
the task carries a `retry_not_before` so one sick identity does not re-ask every
idle period either.
"""

import logging
from datetime import timedelta

from django.db.models import F, JSONField, Q, Value
from django.utils import timezone

from service.runner.sources import Outcome, SliceSource, Subject
from vault.models import BackgroundTask, FindingCandidate
from vault.tools import scanning
from vault.tools.generating import identity as generating

logger = logging.getLogger(__name__)

#: How long a task waits after a slice that could not do its work. Long enough
#: that a provider outage is not hammered, short enough that a person who fixed
#: a key does not wait for it.
RETRY_AFTER = timedelta(minutes=5)


class IdentityScan(Subject):
    """One match-identity task: one identity, scanned outwards from a seed."""

    def __init__(self, task):
        self.task = task
        self.key = f"identity-task:{task.pk}"

    # --- what the loop asks --------------------------------------------------

    def fingerprint(self):
        """
        The seven terms a scan can move. Every one of them has had to be here.

        The designed fingerprint -- phase and two cursor lengths -- has no term
        that this work moves: `build_dossier` moves only the phase, and a
        `compare` slice moves only a candidate's verdict. A fingerprint built
        from cursors alone would see three identical tuples and abandon **every**
        scan on its third slice, which is the pyramid trap in a second tenant.

        `waiting` is what catches comparing: a comparison moves a row out of the
        count of candidates still at triage, and nothing else here would notice.

        **`decided` and `done` were added after watching a real scan**, which
        struck the no-progress watchdog on every single triage slice and escaped
        being abandoned only because an `expand` slice happened to fall between
        each pair and reset the count. A triage batch that rejects everything
        moves nothing else in this tuple: the phase and the frontier stand still,
        nothing is left waiting because a rejection is not pending, and the
        cursor term reads 0 both before and after -- before, because the section
        had not been opened and its cursor was still null; after, because the job
        is finished and no longer counted. Yet 26 contexts were judged and 26
        rows written, which is the most productive slice this thing has. So the
        count of candidate rows of any kind is a term, and so is the number of
        jobs finished.
        """
        payload = self.task.get_match_identity_obj()
        frontier = payload.frontier if payload else None
        remaining = sum(
            len((status or {}).get("remaining_context_ids") or [])
            for status in self.task.jobs.filter(finished_at__isnull=True).values_list(
                "match_identity_status", flat=True
            )
        )
        for_identity = FindingCandidate.objects.filter(
            of_identity_id=self.task.for_identity_id
        )
        waiting = for_identity.filter(
            stage=FindingCandidate.Stage.TRIAGE,
            verdict=FindingCandidate.Verdict.PENDING,
        ).count()
        decided = for_identity.count()
        done = self.task.jobs.filter(finished_at__isnull=False).count()
        return (
            payload.phase if payload else None,
            frontier.radius if frontier else None,
            frontier.exhausted if frontier else None,
            remaining,
            waiting,
            decided,
            done,
        )

    def run(self):
        """One bounded slice. See the module docstring for the order."""
        try:
            return self._slice()
        finally:
            # Always stamped, even on failure, so that one sick identity cannot
            # starve every other one. This is the fairness column.
            self.task.last_sliced_at = timezone.now()
            self.task.save(update_fields=["last_sliced_at"])

    def give_up(self, reason):
        """
        Park the task, with the reason in words.

        Not `BackgroundJob.stopped_reason`: a slice is the task's, and its batch
        spans several jobs, so no job was given up on -- the task stopped asking.
        `phase='dormant'` with a note is what `TaskMatchIdentity` already
        documents itself as carrying, and it needs no new field.
        """
        payload = self.task.get_match_identity_obj()
        if payload is None:
            return
        payload.phase = "dormant"
        payload.note = (
            "The runner gave up on this scan: it made no progress three slices "
            "running. Starting it again re-seeds it."
            if reason == "no_progress"
            else f"The runner gave up on this scan: {reason}."
        )
        self.task.set_match_identity_obj(payload)
        self.task.save(update_fields=["match_identity"])
        logger.error("scan: parked identity task %s: %s", self.task.pk, reason)

    def note_resumed(self):
        """
        Count one resume, and park the task past the limit.

        Kept in the task's own JSON, like everything else here. A scan that kills
        the process would otherwise get a fresh spend budget on every restart,
        since the ceiling lives in process memory.
        """
        payload = self.task.get_match_identity_obj()
        if payload is None:
            return True

        from service.runner.config import from_environment

        payload.resumes = (payload.resumes or 0) + 1
        self.task.set_match_identity_obj(payload)
        self.task.save(update_fields=["match_identity"])

        if payload.resumes > from_environment().max_resumes:
            self.give_up("resume_limit")
            return False
        return True

    # --- the slice -----------------------------------------------------------

    def _defer(self, payload, message):
        """Record why, and when to ask again. Nothing was consumed."""
        payload.note = message
        payload.retry_not_before = (timezone.now() + RETRY_AFTER).isoformat()
        self.task.set_match_identity_obj(payload)
        self.task.save(update_fields=["match_identity"])
        logger.warning("scan: identity task %s deferred: %s", self.task.pk, message)
        return Outcome.DEFERRED

    def _slice(self):
        identity = self.task.for_identity
        payload = self.task.get_match_identity_obj()
        if identity is None or payload is None:
            logger.warning("scan: task %s is not usable; parking it.", self.task.pk)
            self.give_up("unusable")
            return Outcome.NOTHING

        # --- the dossier ---
        if payload.phase == "build_dossier":
            result, error = generating.build_dossier(identity, force=payload.force)
            if error:
                # Not a deferral: there is nothing to match against and asking
                # again in five minutes will not change that. Dormant, with the
                # reason, so a person can see it and fix it.
                payload.phase = "dormant"
                payload.note = error
                self.task.set_match_identity_obj(payload)
                self.task.save(update_fields=["match_identity"])
                logger.warning("scan: %s", error)
                return Outcome.WORKED
            logger.info(
                "scan: dossier ready for %s (wikipedia=%s, corpus=%s)",
                identity.name,
                result["wikipedia"],
                result["corpus"],
            )
            payload.phase = "scanning"
            payload.force = False
            payload.note = None
            payload.retry_not_before = None
            self.task.set_match_identity_obj(payload)
            self.task.save(update_fields=["match_identity"])
            return Outcome.WORKED

        # --- compare the survivors ---
        waiting = list(
            FindingCandidate.objects.filter(
                of_identity=identity,
                stage=FindingCandidate.Stage.TRIAGE,
                verdict=FindingCandidate.Verdict.PENDING,
            )
            .select_related("of_identity", "of_context", "of_context__in_section")
            .order_by("-triage_probability", "id")[: generating.COMPARE_BATCH]
        )
        if waiting:
            compared = 0
            for candidate in waiting:
                result, error = generating.compare_candidate(candidate)
                if error:
                    logger.warning("scan: %s", error)
                    continue
                compared += 1
                logger.info(
                    "scan: compared candidate %s -> %s (%s)",
                    result["candidate"],
                    result.get("probability"),
                    result.get("verdict"),
                )
            if not compared:
                # Every comparison in the batch failed, and a comparison that
                # fails consumes nothing: the candidates are still at triage.
                return self._defer(
                    payload, "Comparisons are failing; the scan will try again shortly."
                )
            return Outcome.WORKED

        # --- triage more ---
        contexts, touched = self._triage_batch(identity)
        if contexts:
            result, error = generating.triage_contexts(identity, contexts)
            if error:
                # Nothing is consumed, so the same batch is retried. This is the
                # path an outage or an old SDK takes, and it must not lose work.
                return self._defer(payload, error)

            outcome = generating.record_triage_results(
                identity, contexts, result["decided"]
            )
            self._drain(touched, set(result["decided"]))
            logger.info(
                "scan: triaged %s context(s) for %s: %s kept, %s rejected, %s undecided",
                len(result["decided"]),
                identity.name,
                len(outcome["kept"]),
                len(outcome["rejected"]),
                len(result["refused"]),
            )
            return Outcome.WORKED

        # --- nothing in the queue: reach further out, or go quiet ---
        if not payload.frontier.exhausted:
            result, error = scanning.expand_frontier(self.task)
            if error:
                return self._defer(payload, error)
            if result["added"]:
                logger.info(
                    "scan: reached out to %s for %s",
                    ", ".join(result["added"]),
                    identity.name,
                )
                return Outcome.WORKED
            # The rings produced nothing new. Fall through to dormancy if they
            # are done: a chapter that mentions nobody sits between ones that do.
            payload = self.task.get_match_identity_obj()

        if payload.frontier.exhausted:
            payload.phase = "dormant"
            payload.note = (
                "Every chapter within reach has been looked at. This wakes again "
                "when another chapter is linked to this identity."
            )
            self.task.set_match_identity_obj(payload)
            self.task.save(update_fields=["match_identity"])
            logger.info("scan: %s is done for now; going dormant.", identity.name)
            return Outcome.WORKED

        return Outcome.NOTHING

    def _pending_jobs(self):
        """
        This task's sections still to triage, nearest the seed first.

        Jobs are created by `expand_frontier` in ring order, so `id` order is
        already distance order and there is nothing to recompute.
        """
        return self.task.jobs.filter(finished_at__isnull=True).order_by("id")

    def _triage_batch(self, identity):
        """
        Fill one triage batch from as many pending sections as it takes.

        Returns (contexts, touched_jobs). A job whose section has no live
        candidates left is finished here, which is also how a section emptied by
        curation gets closed out.
        """
        contexts, touched = [], []
        batch = generating.TRIAGE_BATCH

        for job in self._pending_jobs():
            if len(contexts) >= batch:
                break
            if job.in_section is None:
                job.finished_at = timezone.now()
                job.save(update_fields=["finished_at"])
                continue

            status = job.match_identity_status or {}
            remaining = status.get("remaining_context_ids")
            if remaining is None:
                # Lazy seeding: the frontier enqueued the section, and this is
                # the first look inside it.
                remaining = list(
                    scanning.candidate_contexts_in_section(
                        job.in_section, identity
                    ).values_list("pk", flat=True)
                )
                status["remaining_context_ids"] = remaining
                job.match_identity_status = status
                job.save(update_fields=["match_identity_status"])

            if not remaining:
                job.finished_at = timezone.now()
                job.save(update_fields=["finished_at"])
                continue

            wanted = remaining[: batch - len(contexts)]
            # Re-read through the live filter: a context may have been
            # identified, deleted or already decided since the cursor was seeded.
            live = list(
                scanning.candidate_contexts_in_section(
                    job.in_section, identity
                ).filter(pk__in=wanted)
            )
            stale = [pk for pk in wanted if pk not in {c.pk for c in live}]
            if stale:
                status["remaining_context_ids"] = [
                    pk for pk in remaining if pk not in stale
                ]
                job.match_identity_status = status
                job.save(update_fields=["match_identity_status"])

            contexts.extend(live)
            touched.append(job)

        return contexts, touched

    def _drain(self, jobs, settled):
        """
        Take the contexts that got an answer off each job's cursor.

        **Only the settled ones.** A context whose question came back refused
        stays on the cursor so the next slice asks about it again; dropping it
        would silently lose a chapter.
        """
        for job in jobs:
            status = job.match_identity_status or {}
            remaining = [
                pk
                for pk in (status.get("remaining_context_ids") or [])
                if pk not in settled
            ]
            status["remaining_context_ids"] = remaining
            job.match_identity_status = status
            if not remaining:
                job.finished_at = timezone.now()
            job.save(update_fields=["match_identity_status", "finished_at"])


class IdentityScanSource(SliceSource):
    name = "match-identity"

    def yields_to(self):
        return ("gather-info",)

    def next_subject(self):
        """
        The identity waited on longest, of those with anything to do.

        `last_sliced_at` nulls first, which is the fairness column on the model:
        a long book must not starve an identity scan, and one identity must not
        starve another. Dormant tasks are excluded -- they are woken by a person
        linking a context, not by the runner -- and so are tasks still inside
        their retry window.
        """
        task = self.next_task()
        return IdentityScan(task) if task else None

    @staticmethod
    def next_task():
        """
        The row behind `next_subject`, kept separate so a test can ask for it.

        **Neither condition is written as `.exclude()`, and that is the whole
        point of this method's shape.** `exclude(match_identity__phase="dormant")`
        reads as "every task that is not dormant" and is not: for a row whose JSON
        has no `phase` key the lookup is SQL NULL, `NOT NULL` is NULL rather than
        true, and Postgres drops the row. The same for `retry_not_before`, which
        was added to the payload in December 2026 -- so **every scan row written
        before that date was invisible to the runner**, and the runner idled
        beside a queued scan saying nothing was wrong. A live task found that,
        not a test: the tests all create their tasks through
        `set_match_identity_obj`, which always writes the key.

        So both are expressed as what is wanted, with the missing key spelled out:
        a key that is absent, a key that is JSON null, and a key with a value are
        three states here, and only the third can be compared.
        """
        now = timezone.now().isoformat()
        missing_phase = Q(match_identity__phase__isnull=True)
        is_dormant = Q(match_identity__phase="dormant")
        no_retry_set = Q(match_identity__retry_not_before__isnull=True) | Q(
            match_identity__retry_not_before=Value(None, JSONField())
        )
        retry_passed = Q(match_identity__retry_not_before__lte=now)

        return (
            BackgroundTask.objects.filter(goal=BackgroundTask.Goal.MATCH_IDENTITY)
            .filter(missing_phase | ~is_dormant)
            .filter(no_retry_set | retry_passed)
            .select_related("for_identity", "for_identity__of_facet", "in_book")
            .order_by(F("last_sliced_at").asc(nulls_first=True), "pk")
            .first()
        )


def source():
    return IdentityScanSource()

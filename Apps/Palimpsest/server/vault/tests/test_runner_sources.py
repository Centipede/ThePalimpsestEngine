"""
The two slice sources: what the runner is actually given to do.

These are the tests that would have caught the two corrections §14 records, so
they are written at that level rather than at the level of the queries:

  * a scan slice that compares, or builds a dossier, **moves the fingerprint** --
    the designed tuple had no term for either, and the watchdog would have
    abandoned every scan on its third slice;
  * a triage call that comes back refused answers `DEFERRED`, keeps its batch, and
    sets a retry window -- under a loop with no clock, treating it as work is how
    the money goes.

The loop itself is `service/tests/test_runner_loop.py`; here it is only used
where a test is about the two of them together.
"""

from datetime import timedelta
from unittest import mock

from django.test import TestCase
from django.utils import timezone

from service import answering
from service.runner.loop import SliceTimeout
from service.runner.sources import Outcome, choose
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import (
    BackgroundJob,
    BackgroundTask,
    EssentialDigest,
    EssentialOutline,
    FindingCandidate,
    FindingOccurrence,
    SectionInfoRecord,
)
from vault.runner import gather, matching
from vault.tests import factories
from vault.tools import manifests, scanning
from vault.tools.generating import identity as generating
from vault.tools.scheduling import create_gather_info_task, reset_job_to
from vault.tests.test_scheduling import needs


@WITH_KEY
class ScanSourceTestCase(NoProviderCalls, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=5)
        cls.sections = {
            str(section.path_full): section for section in cls.book.sections.all()
        }
        cls.identity = factories.make_identity(
            facet=cls.facet,
            dossier=True,
            dossier_info={"corpus_occurrence_count": 500},
        )

    def a_context(self, path_full="main.ch2", name="Mr Hyde"):
        context, _ = factories.make_finding(
            self.sections[path_full], self.facet, name=name
        )
        return context

    def a_scan(self, seed="main.ch2"):
        task, error = scanning.ensure_match_task(self.identity, self.sections[seed])
        self.assertIsNone(error)
        return task

    def subject_for(self, task):
        return matching.IdentityScan(BackgroundTask.objects.get(pk=task.pk))


class ScanPollTests(ScanSourceTestCase):
    def test_a_scan_is_offered_as_a_subject_keyed_on_the_task(self):
        task = self.a_scan()
        subject = matching.IdentityScanSource().next_subject()
        self.assertIsInstance(subject, matching.IdentityScan)
        self.assertEqual(subject.key, f"identity-task:{task.pk}")

    def test_a_dormant_scan_is_not_offered(self):
        task = self.a_scan()
        payload = task.get_match_identity_obj()
        payload.phase = "dormant"
        task.set_match_identity_obj(payload)
        task.save()
        self.assertIsNone(matching.IdentityScanSource().next_subject())

    def test_a_scan_inside_its_retry_window_is_not_offered(self):
        task = self.a_scan()
        payload = task.get_match_identity_obj()
        payload.retry_not_before = (timezone.now() + timedelta(minutes=5)).isoformat()
        task.set_match_identity_obj(payload)
        task.save()
        self.assertIsNone(matching.IdentityScanSource().next_subject())

    def test_a_scan_past_its_retry_window_is_offered_again(self):
        task = self.a_scan()
        payload = task.get_match_identity_obj()
        payload.retry_not_before = (timezone.now() - timedelta(minutes=5)).isoformat()
        task.set_match_identity_obj(payload)
        task.save()
        self.assertIsNotNone(matching.IdentityScanSource().next_subject())

    def test_a_scan_written_before_the_retry_field_existed_is_still_offered(self):
        """
        The bug a live task found and no test here would have.

        `.exclude(match_identity__retry_not_before__gt=now)` reads as "not those
        still waiting" and is not: for a row whose JSON has no such key the
        lookup is SQL NULL, `NOT NULL` is NULL rather than true, and Postgres
        drops the row. `retry_not_before` was added in December 2026, so every
        scan row written before it was invisible -- and the runner idled beside a
        queued scan, logging nothing, because nothing was wrong as far as it
        could see.

        Every other test in this file creates its task through
        `set_match_identity_obj`, which always writes the key. This one writes the
        older shape on purpose.
        """
        task = self.a_scan()
        BackgroundTask.objects.filter(pk=task.pk).update(
            match_identity={
                "phase": "scanning",
                "force": False,
                "note": None,
                "frontier": {
                    "seed_section_pf": "main.ch2",
                    "radius": 0,
                    "exhausted": False,
                },
            }
        )
        subject = matching.IdentityScanSource().next_subject()
        self.assertIsNotNone(subject)
        self.assertEqual(subject.key, f"identity-task:{task.pk}")

    def test_a_scan_with_no_phase_at_all_is_offered_rather_than_dropped(self):
        # The same trap on the other condition: a task whose payload is empty is
        # queued, not dormant, and "not dormant" must include it.
        task = self.a_scan()
        BackgroundTask.objects.filter(pk=task.pk).update(match_identity={})
        self.assertIsNotNone(matching.IdentityScanSource().next_subject())

    def test_the_identity_waited_on_longest_goes_first(self):
        # last_sliced_at nulls first: one identity must not starve another.
        first = self.a_scan()
        first.last_sliced_at = timezone.now()
        first.save(update_fields=["last_sliced_at"])

        other = factories.make_identity(
            name="Utterson", qid="Q77", facet=self.facet, dossier=True
        )
        second, _ = scanning.ensure_match_task(other, self.sections["main.ch3"])

        subject = matching.IdentityScanSource().next_subject()
        self.assertEqual(subject.key, f"identity-task:{second.pk}")

    def test_the_scan_yields_to_gather_info(self):
        """
        Not "after you" but "not while you have anything outstanding at all": a
        slice is a model call long, so a scan squeezed in between two gather
        phases still delays the work somebody is waiting on.
        """
        self.a_scan()
        self.assertEqual(
            matching.IdentityScanSource().yields_to(), ("gather-info",)
        )

        class Busy(gather.GatherInfoSource):
            def next_subject(self):
                return mock.Mock(key="job:1")

        source, subject = choose([Busy(), matching.IdentityScanSource()])
        self.assertEqual(source.name, "gather-info")


class ScanFingerprintTests(ScanSourceTestCase):
    def test_building_a_dossier_moves_the_fingerprint(self):
        # The designed tuple -- phase and two cursor lengths -- had no term that
        # this moves, so the watchdog would have abandoned the scan.
        bare = factories.make_identity(name="Nobody", qid="Q5", facet=self.facet)
        factories.make_finding(
            self.sections["main.ch1"], self.facet, name="Nobody", identity=bare
        )
        task, _ = scanning.ensure_match_task(bare, self.sections["main.ch1"])
        subject = matching.IdentityScan(task)

        before = subject.fingerprint()
        asked = Asked(answer="A briefing.")
        with mock.patch.object(answering, "answer_question", asked.question_asked):
            outcome = subject.run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertNotEqual(before, self.subject_for(task).fingerprint())

    def test_comparing_moves_the_fingerprint(self):
        """
        The term that catches this is the count of candidates still at triage. A
        comparison moves a row out of it and nothing else in the tuple notices.
        """
        task = self.a_scan()
        context = self.a_context()
        factories.make_candidate(self.identity, context, triage_probability=0.8)

        subject = self.subject_for(task)
        before = subject.fingerprint()

        asked = Asked(
            fields={
                "same_entity": True,
                "probability": 0.9,
                "reasoning": "They agree.",
                "decisive_quotes": [],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            outcome = subject.run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertNotEqual(before, self.subject_for(task).fingerprint())

    def test_a_triage_batch_that_rejects_everything_still_moves_it(self):
        """
        The live-run bug. This is the scan's most productive slice -- dozens of
        contexts judged, a row written for each -- and every other term stands
        still: the phase and the frontier do not move, a rejection is not waiting
        at triage, and the cursor reads 0 before (the section had not been opened,
        so its cursor was null) and 0 after (the job is finished and no longer
        counted). The watchdog struck on every triage slice of a real scan and
        missed abandoning it only because an `expand` slice fell between each
        pair and reset the count.
        """
        task = self.a_scan()
        contexts = [self.a_context(name=f"Someone {index}") for index in range(3)]
        BackgroundJob.objects.create(of_task=task, in_section=self.sections["main.ch2"])

        subject = self.subject_for(task)
        before = subject.fingerprint()

        # Every answer below the keep threshold: all three are rejected.
        asked = Asked(probabilities={f"c{context.pk}": 0.01 for context in contexts})
        with mock.patch.object(answering, "decide", asked.decided):
            self.assertEqual(subject.run(), Outcome.WORKED)

        self.assertEqual(
            FindingCandidate.objects.filter(
                verdict=FindingCandidate.Verdict.REJECTED
            ).count(),
            3,
        )
        self.assertNotEqual(before, self.subject_for(task).fingerprint())

    def test_triaging_moves_the_fingerprint(self):
        task = self.a_scan()
        context = self.a_context()
        BackgroundJob.objects.create(of_task=task, in_section=context.in_section)

        subject = self.subject_for(task)
        before = subject.fingerprint()

        asked = Asked(probabilities={f"c{context.pk}": 0.9})
        with mock.patch.object(answering, "decide", asked.decided):
            outcome = subject.run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertNotEqual(before, self.subject_for(task).fingerprint())

    def test_expanding_the_frontier_moves_the_fingerprint(self):
        task = self.a_scan()
        for path_full in self.sections:
            self.a_context(path_full, name=f"Someone in {path_full}")
        subject = self.subject_for(task)
        before = subject.fingerprint()
        self.assertEqual(subject.run(), Outcome.WORKED)
        self.assertNotEqual(before, self.subject_for(task).fingerprint())


class ScanSliceTests(ScanSourceTestCase):
    def test_the_dossier_comes_before_anything_else(self):
        bare = factories.make_identity(name="Nobody", qid="Q5", facet=self.facet)
        factories.make_finding(
            self.sections["main.ch1"], self.facet, name="Nobody", identity=bare
        )
        task, _ = scanning.ensure_match_task(bare, self.sections["main.ch1"])
        self.assertEqual(task.get_match_identity_obj().phase, "build_dossier")

        asked = Asked(answer="A briefing.")
        with mock.patch.object(answering, "answer_question", asked.question_asked):
            matching.IdentityScan(task).run()

        task.refresh_from_db()
        payload = task.get_match_identity_obj()
        self.assertEqual(payload.phase, "scanning")
        self.assertFalse(payload.force)

    def test_a_dossier_with_nothing_behind_it_goes_dormant_rather_than_deferring(self):
        # Asking again in five minutes will not conjure a Wikipedia article or a
        # linked chapter. Dormant, with the reason where a person can read it.
        bare = factories.make_identity(name="Nobody", qid="Q5", facet=self.facet)
        task, _ = scanning.ensure_match_task(bare, self.sections["main.ch1"])
        outcome = matching.IdentityScan(task).run()

        self.assertEqual(outcome, Outcome.WORKED)
        task.refresh_from_db()
        payload = task.get_match_identity_obj()
        self.assertEqual(payload.phase, "dormant")
        self.assertIn("Nothing known about", payload.note)

    def test_comparing_comes_before_triaging_more(self):
        """
        Deliberately not the cheapest-first order: a readable proposal in front
        of the user after two ticks beats a complete triage nobody has seen.
        """
        task = self.a_scan()
        waiting = self.a_context(name="Waiting")
        factories.make_candidate(self.identity, waiting, triage_probability=0.8)
        # And a section full of untriaged contexts, which must NOT be touched.
        BackgroundJob.objects.create(
            of_task=task, in_section=self.sections["main.ch3"]
        )
        self.a_context("main.ch3", name="Untriaged")

        asked = Asked(
            fields={
                "same_entity": True,
                "probability": 0.9,
                "reasoning": "They agree.",
                "decisive_quotes": [],
            }
        )
        with mock.patch.object(answering, "answer_object", asked.object_asked):
            self.subject_for(task).run()

        self.assertEqual(asked.calls, 1)
        self.assertEqual(
            FindingCandidate.objects.filter(
                stage=FindingCandidate.Stage.COMPARED
            ).count(),
            1,
        )

    def test_a_refused_triage_defers_and_keeps_its_batch(self):
        task = self.a_scan()
        context = self.a_context()
        job = BackgroundJob.objects.create(
            of_task=task, in_section=context.in_section
        )

        with mock.patch.object(
            answering, "decide", side_effect=RuntimeError("the provider said no")
        ):
            outcome = self.subject_for(task).run()

        self.assertEqual(outcome, Outcome.DEFERRED)
        job.refresh_from_db()
        # Seeded, and not drained: the context is still owed an answer.
        self.assertEqual(job.match_identity_status["remaining_context_ids"], [context.pk])
        self.assertFalse(FindingCandidate.objects.exists())

        task.refresh_from_db()
        payload = task.get_match_identity_obj()
        self.assertIsNotNone(payload.retry_not_before)
        self.assertIn("the provider said no", payload.note)

    def test_a_deferred_scan_is_then_left_alone_for_a_while(self):
        # The loop has no clock, so without this the same batch would be asked
        # about again on the very next tick.
        task = self.a_scan()
        context = self.a_context()
        BackgroundJob.objects.create(of_task=task, in_section=context.in_section)
        with mock.patch.object(
            answering, "decide", side_effect=RuntimeError("no")
        ):
            self.subject_for(task).run()
        self.assertIsNone(matching.IdentityScanSource().next_subject())

    def test_an_undecided_context_stays_on_the_cursor(self):
        """Dropping it would silently lose a chapter."""
        task = self.a_scan()
        answered = self.a_context(name="Answered")
        refused = self.a_context(name="Refused")
        job = BackgroundJob.objects.create(
            of_task=task, in_section=self.sections["main.ch2"]
        )

        asked = Asked(probabilities={f"c{answered.pk}": 0.9})
        with mock.patch.object(answering, "decide", asked.decided):
            self.subject_for(task).run()

        job.refresh_from_db()
        self.assertEqual(
            job.match_identity_status["remaining_context_ids"], [refused.pk]
        )
        self.assertIsNone(job.finished_at)

    def test_a_section_whose_contexts_are_all_settled_is_finished(self):
        task = self.a_scan()
        context = self.a_context()
        job = BackgroundJob.objects.create(
            of_task=task, in_section=self.sections["main.ch2"]
        )
        asked = Asked(probabilities={f"c{context.pk}": 0.9})
        with mock.patch.object(answering, "decide", asked.decided):
            self.subject_for(task).run()
        job.refresh_from_db()
        self.assertEqual(job.match_identity_status["remaining_context_ids"], [])
        self.assertIsNotNone(job.finished_at)

    def test_an_exhausted_frontier_goes_dormant_with_a_note(self):
        task = self.a_scan()
        payload = task.get_match_identity_obj()
        payload.frontier.exhausted = True
        task.set_match_identity_obj(payload)
        task.save()

        outcome = self.subject_for(task).run()
        self.assertEqual(outcome, Outcome.WORKED)
        task.refresh_from_db()
        payload = task.get_match_identity_obj()
        self.assertEqual(payload.phase, "dormant")
        self.assertIn("linked to this identity", payload.note)

    def test_every_slice_stamps_the_fairness_column(self):
        task = self.a_scan()
        payload = task.get_match_identity_obj()
        payload.frontier.exhausted = True
        task.set_match_identity_obj(payload)
        task.save()
        self.assertIsNone(task.last_sliced_at)

        self.subject_for(task).run()
        task.refresh_from_db()
        self.assertIsNotNone(task.last_sliced_at)

    def test_it_is_stamped_even_when_the_slice_failed(self):
        # Otherwise one sick identity starves every other one.
        task = self.a_scan()
        context = self.a_context()
        BackgroundJob.objects.create(of_task=task, in_section=context.in_section)
        with mock.patch.object(
            answering, "decide", side_effect=RuntimeError("no")
        ):
            self.subject_for(task).run()
        task.refresh_from_db()
        self.assertIsNotNone(task.last_sliced_at)


class ScanGivingUpTests(ScanSourceTestCase):
    def test_giving_up_parks_the_task_and_touches_no_job(self):
        """
        A scan's slices are the task's, and its batch spans several jobs, so no
        job was given up on -- the task stopped asking. `stopped_reason` could
        not express this even if it were set.
        """
        task = self.a_scan()
        job = BackgroundJob.objects.create(
            of_task=task, in_section=self.sections["main.ch2"]
        )

        self.subject_for(task).give_up("no_progress")

        task.refresh_from_db()
        payload = task.get_match_identity_obj()
        self.assertEqual(payload.phase, "dormant")
        self.assertIn("no progress three slices running", payload.note)

        job.refresh_from_db()
        self.assertIsNone(job.stopped_reason)

    def test_a_parked_task_is_still_there_to_be_woken(self):
        task = self.a_scan()
        self.subject_for(task).give_up("no_progress")
        self.assertTrue(BackgroundTask.objects.filter(pk=task.pk).exists())

        woken, _ = scanning.ensure_match_task(
            self.identity, self.sections["main.ch4"]
        )
        self.assertEqual(woken.pk, task.pk)
        self.assertNotEqual(woken.get_match_identity_obj().phase, "dormant")

    def test_resuming_too_often_parks_it(self):
        task = self.a_scan()
        subject = self.subject_for(task)
        for _ in range(3):
            self.assertTrue(subject.note_resumed())
        self.assertFalse(subject.note_resumed())

        task.refresh_from_db()
        self.assertEqual(task.get_match_identity_obj().phase, "dormant")


class GatherSourceTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)
        cls.root = cls.book.sections.get(path_full="main")

    def park_at(self, phase):
        """
        A job sitting at a phase this runner has no function for.

        Since all six planned phases are now walked, the case has to be made
        rather than planned -- and it is still a real one: a task written by
        another version of this code can name a phase this one does not have, and
        a phase added to the planner before its tool lands reaches here too.
        """
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest"])
        )
        for job in task.jobs.all():
            status = job.gather_info_status
            status["phase"] = phase
            job.gather_info_status = status
            job.save(update_fields=["gather_info_status"])
        return task

    def test_only_a_phase_with_a_tool_behind_it_is_offered(self):
        """
        A job whose phase this runner cannot walk is left queued -- which is
        what it is -- rather than offered and failed, which would burn three
        attempts and then advance the job past work nobody did.
        """
        self.assertEqual(
            sorted(gather.PHASES),
            [
                "blocks_find_facets",
                "blocks_summarize",
                "section_cluster_findings",
                "section_essentials",
                "section_essentials_pyramid",
                "section_find_facets",
            ],
        )
        self.park_at("section_translate")
        self.assertTrue(BackgroundJob.objects.exists())
        self.assertIsNone(gather.GatherInfoSource().next_subject())

    def test_a_section_essentials_job_is_offered_for_real(self):
        """
        The first phase that needs no patching to be walked. Worth asserting
        without a stub, because `IMPLEMENTED_PHASES` is derived from `PHASES`
        and the two drifting apart is exactly what this filter cannot survive.
        """
        create_gather_info_task(self.root, needs(section_essentials=["digest"]))
        subject = gather.GatherInfoSource().next_subject()
        self.assertIsNotNone(subject)
        self.assertEqual(
            subject.job.gather_info_status["phase"], "section_essentials"
        )

    def test_it_says_in_the_log_what_it_cannot_walk(self):
        """
        Because the alternative was silence, and somebody hit it: a task, eight
        jobs, and a runner log with nothing in it but "advisory lock taken".
        """
        self.park_at("section_translate")
        source = gather.GatherInfoSource()

        with self.assertLogs("vault.runner.gather", level="WARNING") as logged:
            self.assertIsNone(source.next_subject())

        said = "\n".join(logged.output)
        self.assertIn("queued at phase 'section_translate'", said)
        self.assertIn("not built", said)
        self.assertIn(
            "Implemented phases: blocks_find_facets, blocks_summarize, "
            "section_cluster_findings, section_essentials, "
            "section_essentials_pyramid, section_find_facets",
            said,
        )

    def test_it_says_so_once_and_not_once_a_tick(self):
        # A line every twenty seconds for as long as the task exists would be
        # worse than the silence it replaces.
        self.park_at("section_translate")
        source = gather.GatherInfoSource()

        with self.assertLogs("vault.runner.gather", level="WARNING") as logged:
            for _ in range(5):
                source.next_subject()
        self.assertEqual(len(logged.output), 1)

    def test_a_job_at_an_implemented_phase_is_offered(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: "finished"}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            self.assertIsNotNone(subject)
            self.assertTrue(subject.key.startswith("job:"))

    def test_a_slice_advances_the_phase_and_releases_the_grip(self):
        task, _ = create_gather_info_task(
            self.root,
            needs(content_essentials=["digest"], content_facets=["people"]),
        )
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: "finished"}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            self.assertEqual(subject.run(), Outcome.WORKED)

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertEqual(job.gather_info_status["phase"], "blocks_find_facets")
        self.assertIsNone(job.started_at)
        self.assertIsNone(job.stopped_at)

    def test_an_unfinished_slice_keeps_the_phase_and_lets_go(self):
        create_gather_info_task(self.root, needs(content_essentials=["digest"]))
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: "not_finished"}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            subject.run()

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertEqual(job.gather_info_status["phase"], "blocks_summarize")
        # Started and stopped: a thread had it and gave it back, more work owing.
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.stopped_at)

    def test_a_failing_slice_lets_go_of_the_grip(self):
        # Otherwise the pane shows the job as running for ever.
        create_gather_info_task(self.root, needs(content_essentials=["digest"]))

        def explode(section, job):
            raise RuntimeError("the model said no")

        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": explode}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            with self.assertRaises(RuntimeError):
                subject.run()

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.stopped_at)

    def test_a_deferred_slice_keeps_the_phase_and_claims_nothing(self):
        """
        The third answer, and the reason it exists. The old server returned
        `finished` for a refused call and leaned on the unset manifest flag to
        make a later run redo it -- which advances the job past a section nobody
        summarised, and reads in the pane as a finished chapter that is not.
        """
        create_gather_info_task(self.root, needs(content_essentials=["digest"]))
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: gather.DEFERRED}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            self.assertEqual(subject.run(), Outcome.DEFERRED)

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertEqual(job.gather_info_status["phase"], "blocks_summarize")
        self.assertIsNone(job.finished_at)
        self.assertIsNone(job.stopped_reason)
        # The grip is let go: nothing is running, and more work remains.
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.stopped_at)

    def test_a_deferred_slice_earns_no_strike_from_the_watchdog(self):
        """
        DEFERRED is not a no-progress tick. A provider outage would otherwise
        abandon every job in the task after three idle periods.
        """
        create_gather_info_task(self.root, needs(content_essentials=["digest"]))
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: gather.DEFERRED}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            source = gather.GatherInfoSource()
            for _ in range(5):
                subject = source.next_subject()
                self.assertEqual(subject.run(), Outcome.DEFERRED)

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertIsNone(job.stopped_reason)

    def test_a_timed_out_slice_lets_go_of_the_grip(self):
        """
        The slice deadline does not derive from `Exception`, so a narrow catch
        around the phase call would let the alarm leave this job holding its
        grip -- which is the one state the pane cannot tell from work in
        progress.
        """
        create_gather_info_task(self.root, needs(content_essentials=["digest"]))

        def hang(section, job):
            raise SliceTimeout("slice exceeded its budget")

        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": hang}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            with self.assertRaises(SliceTimeout):
                subject.run()

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertIsNotNone(job.started_at)
        self.assertIsNotNone(job.stopped_at)
        self.assertEqual(job.gather_info_status["phase"], "blocks_summarize")

    def test_a_job_deleted_under_its_slice_is_not_resurrected(self):
        """
        Found by the first live gather run, as an IntegrityError on the task
        foreign key. A slice is a model call long and
        `create_gather_info_task` replaces whatever was running over a subtree,
        so pressing the button again mid-call deletes the job the runner holds.
        A bare `save()` whose UPDATE matches no row **inserts** it instead --
        putting back a job of a task that no longer exists.

        The slice itself reports WORKED: it did the work, and what it wrote is
        in the records rather than in the job row. What must not happen is the
        row coming back.
        """
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )

        def delete_it(section, job):
            BackgroundJob.objects.filter(pk=job.pk).delete()
            return "finished"

        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": delete_it}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            pk = subject.job.pk
            self.assertEqual(subject.run(), Outcome.WORKED)

        self.assertFalse(BackgroundJob.objects.filter(pk=pk).exists())

    def test_a_job_deleted_before_its_slice_is_not_resurrected_either(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: "finished"}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            subject = gather.GatherInfoSource().next_subject()
            pk = subject.job.pk
            BackgroundJob.objects.filter(pk=pk).delete()
            self.assertEqual(subject.run(), Outcome.NOTHING)

        self.assertFalse(BackgroundJob.objects.filter(pk=pk).exists())

    def test_a_job_with_no_section_is_finished_rather_than_picked_for_ever(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        job = task.jobs.first()
        job.in_section = None
        job.save(update_fields=["in_section"])

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        self.assertEqual(subject.run(), Outcome.NOTHING)
        job.refresh_from_db()
        self.assertIsNotNone(job.finished_at)

    def test_giving_up_on_a_job_writes_the_reason(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        subject = gather.GatherInfoJob(task.jobs.first())
        subject.give_up(BackgroundJob.StopReason.NO_PROGRESS)

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertEqual(job.stopped_reason, "no_progress")
        self.assertIsNotNone(job.stopped_at)

    def test_an_abandoned_job_is_not_offered_again(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        for job in task.jobs.all():
            gather.GatherInfoJob(job).give_up(BackgroundJob.StopReason.NO_PROGRESS)

        with mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            self.assertIsNone(gather.GatherInfoSource().next_subject())

    def test_resuming_too_often_abandons_the_job(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        subject = gather.GatherInfoJob(task.jobs.first())
        for _ in range(3):
            self.assertTrue(subject.note_resumed())
        self.assertFalse(subject.note_resumed())

        job = BackgroundJob.objects.get(pk=subject.job.pk)
        self.assertEqual(job.stopped_reason, "resume_limit")

    def test_a_finished_task_is_deleted_and_a_scan_beside_it_is_not(self):
        task, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        facet = factories.make_facet()
        identity = factories.make_identity(facet=facet)
        scan = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.MATCH_IDENTITY,
            for_identity=identity,
            in_book=self.book,
        )

        with mock.patch.dict(
            gather.PHASES, {"blocks_summarize": lambda section, job: "finished"}
        ), mock.patch.object(
            gather, "IMPLEMENTED_PHASES", frozenset({"blocks_summarize"})
        ):
            source = gather.GatherInfoSource()
            while True:
                subject = source.next_subject()
                if subject is None:
                    break
                subject.run()

        self.assertFalse(BackgroundTask.objects.filter(pk=task.pk).exists())
        self.assertTrue(BackgroundTask.objects.filter(pk=scan.pk).exists())


@WITH_KEY
class BlocksSummarizeSliceTests(NoProviderCalls, TestCase):
    """
    The first phase with a cursor, walked end to end with only the call stubbed.

    A chapter of a hundred paragraphs is twenty calls, so what matters here is
    not the writing -- `test_generating_blocks` covers that -- but that the
    cursor moves by exactly one batch a slice, survives a restart, and ends.
    """

    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1, paragraphs_per_section=7)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.asked = Asked(fields={"results": []})
        patcher = mock.patch.object(answering, "answer_object", self._answer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _answer(self, prompt, instruction, properties, model=None, name="answer"):
        """Answer for whichever block ids the prompt actually asked about."""
        self.asked.calls += 1
        self.asked.prompt = prompt
        ids = [
            line.split("Block ID: ", 1)[1].strip()
            for line in prompt.splitlines()
            if line.startswith("Block ID: ")
        ]
        return {
            "results": [
                {
                    "block_id": path_id,
                    "caption": f"caption {path_id}",
                    "summary": f"summary {path_id}",
                    "llm_summary": f"dense {path_id}",
                }
                for path_id in ids
            ]
        }

    def a_job(self):
        task, _ = create_gather_info_task(
            self.section, needs(content_essentials=["digest"])
        )
        return task.jobs.get(in_section=self.section)

    def test_one_slice_does_one_batch_and_leaves_the_rest_on_the_cursor(self):
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        self.assertEqual(subject.run(), Outcome.WORKED)

        job.refresh_from_db()
        self.assertEqual(self.asked.calls, 1)
        self.assertEqual(len(job.gather_info_status["remaining_blocks"]), 2)
        self.assertEqual(
            EssentialDigest.objects.filter(in_block__in_section=self.section).count(), 5
        )
        self.assertEqual(job.gather_info_status["phase"], "blocks_summarize")
        self.assertIsNone(job.finished_at)

    def test_the_second_slice_finishes_the_section(self):
        job = self.a_job()
        for _ in range(2):
            gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(self.asked.calls, 2)
        # Finishing the only job finishes the task, which is then deleted: the
        # durable record of the run is the manifest, not the job.
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())
        self.assertEqual(
            EssentialDigest.objects.filter(in_block__in_section=self.section).count(), 7
        )

    def test_the_cursor_is_what_a_restart_resumes_on(self):
        """
        The point of the cursor. A second slice must not redo the first batch,
        and the manifest is the backstop if it ever does.
        """
        job = self.a_job()
        gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()
        first_batch = [
            block.path_id for block in self.section.contents_ordered()[:5]
        ]

        gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        # The second call asked only about what was left.
        for path_id in first_batch:
            self.assertNotIn(f"Block ID: {path_id}", self.asked.prompt)

    def test_a_section_already_summarized_finishes_without_a_call(self):
        for block in self.section.contents_ordered():
            factories.make_content_manifest(block, essentials=["digest"])
        job = self.a_job()

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        self.assertEqual(subject.run(), Outcome.WORKED)

        self.assertEqual(self.asked.calls, 0)
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())

    def test_the_fingerprint_moves_with_the_cursor(self):
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()
        self.assertNotEqual(before, after)

    def test_a_failing_batch_is_consumed_rather_than_retried_for_ever(self):
        """
        One sick batch costs one call per run, not one per idle period. The
        blocks keep no flag, so a later run asks about them again -- failure
        mode 3, applied to a batch instead of a step.
        """
        job = self.a_job()
        with mock.patch.object(
            answering, "answer_object", side_effect=RuntimeError("provider said no")
        ):
            subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
            with self.assertLogs("vault.runner.gather", level="WARNING"):
                self.assertEqual(subject.run(), Outcome.WORKED)

        job.refresh_from_db()
        self.assertEqual(len(job.gather_info_status["remaining_blocks"]), 2)
        self.assertEqual(
            EssentialDigest.objects.filter(in_block__in_section=self.section).count(), 0
        )

    def test_blocks_deleted_under_the_run_are_dropped_from_the_cursor(self):
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        subject.run()  # seeds and does the first batch
        # Curation deletes exactly what the cursor still names.
        job.refresh_from_db()
        remaining = job.gather_info_status["remaining_blocks"]
        self.section.contents.filter(path_id__in=remaining).delete()

        with self.assertLogs("vault.runner.gather", level="INFO"):
            outcome = gather.GatherInfoJob(
                BackgroundJob.objects.get(pk=job.pk)
            ).run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())


@WITH_KEY
class BlocksFindFacetsSliceTests(NoProviderCalls, TestCase):
    """
    The phase with two cursors, and the only one where they are nested.

    A block done for people may still be owed for places, so the block cursor is
    re-seeded from each facet's own flags rather than reused. What is asserted
    here is that nesting: one batch of one facet per slice, the inner cursor
    starting again when the outer one moves, and the job ending exactly once.
    """

    def setUp(self):
        super().setUp()
        self.people = factories.make_facet(
            query_block={"en": "Find every person."}
        )
        self.places = factories.make_facet(
            singular="place", plural="places", name="Place",
            query_block={"en": "Find every place."},
        )
        self.book = factories.make_book(sections=1, paragraphs_per_section=7)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.calls = []
        patcher = mock.patch.object(answering, "answer_object", self._answer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _answer(self, prompt, instruction, properties, model=None, name="answer"):
        """Record which facet was asked about which blocks, and find nothing."""
        facet = "people" if "Find every person." in instruction else "places"
        ids = [
            line.split("Block ID: ", 1)[1].strip()
            for line in prompt.splitlines()
            if line.startswith("Block ID: ")
        ]
        self.calls.append((facet, ids))
        return {"results": []}

    def a_job(self, facets=("people", "places")):
        task, _ = create_gather_info_task(
            self.section, needs(content_facets=list(facets))
        )
        job = task.jobs.get(in_section=self.section)
        # The plan is blocks_find_facets then section_cluster_findings; this test
        # is about the first of those.
        return job

    def run_slices(self, job, limit=12):
        outcomes = []
        for _ in range(limit):
            if not BackgroundJob.objects.filter(
                pk=job.pk, finished_at__isnull=True
            ).exists():
                break
            subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
            if (subject.job.gather_info_status or {}).get("phase") != "blocks_find_facets":
                break
            outcomes.append(subject.run())
        return outcomes

    def test_one_slice_asks_one_facet_about_one_batch(self):
        job = self.a_job()
        gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(len(self.calls), 1)
        facet, ids = self.calls[0]
        self.assertEqual(facet, "people")
        self.assertEqual(len(ids), 5)

        job.refresh_from_db()
        self.assertEqual(job.gather_info_status["remaining_facets"], ["people", "places"])
        self.assertEqual(len(job.gather_info_status["remaining_blocks"]), 2)

    def test_the_block_cursor_starts_again_for_the_next_facet(self):
        """
        The nesting. Seven blocks and two facets is two batches each, plus the
        slice that turns the outer cursor.
        """
        job = self.a_job()
        self.run_slices(job)

        asked = [facet for facet, _ids in self.calls]
        self.assertEqual(asked, ["people", "people", "places", "places"])
        # Every block was asked about once per facet, and no block twice for one.
        for facet in ("people", "places"):
            ids = [i for f, batch in self.calls if f == facet for i in batch]
            self.assertEqual(len(ids), 7)
            self.assertEqual(len(set(ids)), 7)

    def test_the_phase_ends_and_the_job_moves_on(self):
        job = self.a_job()
        self.run_slices(job)

        job.refresh_from_db()
        # Clustering is planned after this phase, so the job advances rather
        # than finishing -- and the advance clears both cursors, because the
        # next phase seeds its own.
        self.assertEqual(job.gather_info_status["phase"], "section_cluster_findings")
        self.assertIsNone(job.gather_info_status["remaining_facets"])

    def test_a_facet_the_blocks_are_already_done_for_costs_no_call(self):
        for block in self.section.contents_ordered():
            factories.make_content_manifest(block, facets=["people"])
        job = self.a_job()
        self.run_slices(job)

        self.assertEqual([facet for facet, _ in self.calls], ["places", "places"])

    def test_a_facet_that_has_been_deleted_is_dropped_from_the_run(self):
        """
        Otherwise the job can never finish: the cursor names something that
        cannot be fetched, and every slice would fail on it for ever.
        """
        job = self.a_job(facets=["people", "places"])
        self.places.delete()

        with self.assertLogs("vault.runner.gather", level="WARNING"):
            self.run_slices(job)

        self.assertEqual([facet for facet, _ in self.calls], ["people", "people"])
        job.refresh_from_db()
        self.assertEqual(job.gather_info_status["phase"], "section_cluster_findings")

    def test_the_fingerprint_moves_on_the_slice_that_turns_the_outer_cursor(self):
        """
        That slice consumes no blocks and makes no call -- it only re-seeds --
        so without the facet cursor in the fingerprint it would look like a
        no-progress tick.
        """
        job = self.a_job()
        # Walk to the end of the first facet.
        for _ in range(2):
            gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()

        self.assertNotEqual(before, after)


@WITH_KEY
class PyramidSliceTests(NoProviderCalls, TestCase):
    """
    One pyramid step per slice, and the bookkeeping that bounds a bad one.

    The phase keeps no itinerary: the walk is rebuilt from the live tree every
    slice. What the job carries is `pyramid_attempts`, and it is written
    **before** the call -- a slice killed mid-call still counted its attempt,
    which is what stops a step that always times out from being retried for ever.
    """

    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1)
        self.root = self.book.sections.get(path_full="main")
        self.steps = []
        patcher = mock.patch.object(
            gather.generating_pyramid, "run_pyramid_step", self._step
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.worked = True

    def _step(self, walk, step):
        self.steps.append(step.key)
        if self.worked:
            # Write the durable marker the walk reads, so the itinerary moves on.
            if step.kind == "down":
                factories.make_digest(step.node.section, own=True)
                factories.make_manifest(
                    step.node.section, essentials=["digest", "outline"]
                )
            else:
                factories.make_digest(step.node.section, absorbed=True)
                factories.make_manifest(
                    step.node.section, essentials=["digest", "outline", "absorbed"]
                )
        return self.worked

    def a_job(self):
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["absorbed"])
        )
        return task.jobs.get(in_section=self.root)

    def slices(self, job, limit=12):
        for _ in range(limit):
            if not BackgroundJob.objects.filter(pk=job.pk).exists():
                break
            gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

    def test_only_the_root_job_walks_the_pyramid(self):
        """
        Every job of the task is at this phase, but `phase_applies` gives the
        walk to the root's -- a book-wide run is one job taking one step per
        slice, not every job discovering it has nothing to do.
        """
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["absorbed"])
        )
        self.assertEqual(task.jobs.count(), 2)

        offered = []
        for _ in range(3):
            subject = gather.GatherInfoSource().next_subject()
            if subject is None:
                break
            offered.append(str(subject.job.in_section.path_full))
            subject.run()

        self.assertEqual(set(offered), {"main"})

    def test_one_slice_takes_one_step_down_the_tree(self):
        """
        The first step is the chapter, not the root: a section with no text of
        its own has nothing to write a representation *from*, so it has no down
        step at all -- only the up step that synthesises its children.
        """
        job = self.a_job()
        outcome = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertEqual(self.steps, ["down:main.ch1"])

    def test_the_walk_goes_down_then_up_and_the_job_finishes(self):
        job = self.a_job()
        self.slices(job)

        self.assertEqual(self.steps, ["down:main.ch1", "up:main"])
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())

    def test_the_attempt_is_counted_before_the_call_not_after(self):
        """
        A slice killed mid-call -- by the deadline, by a restart -- must still
        have counted. Counting afterwards would let a step that always times out
        be retried without limit, which costs money quietly.
        """
        job = self.a_job()
        seen = {}

        def record(walk, step):
            seen["attempts"] = dict(
                BackgroundJob.objects.get(pk=job.pk).gather_info_status[
                    "pyramid_attempts"
                ]
            )
            return False

        with mock.patch.object(gather.generating_pyramid, "run_pyramid_step", record):
            gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(seen["attempts"], {"down:main.ch1": 1})

    def test_a_step_that_always_fails_is_abandoned_after_three_attempts(self):
        """
        And the phase then finishes rather than sitting on it: the flags of an
        abandoned step stay unset, so a later run picks it up.
        """
        self.worked = False
        job = self.a_job()
        self.slices(job)

        self.assertEqual(self.steps.count("down:main.ch1"), 3)
        self.assertEqual(self.steps.count("up:main"), 3)
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())

    def test_the_fingerprint_moves_on_a_step_that_writes_no_cursor(self):
        """
        A down step changes nothing a cursor can see -- the itinerary is
        recomputed every tick -- so without the pyramid term in the fingerprint
        the watchdog stops the phase on its third step, every time.
        """
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()

        self.assertNotEqual(before, after)


@WITH_KEY
class SectionFindFacetsSliceTests(NoProviderCalls, TestCase):
    """
    The section-level facet phase: one facet per slice, and the slice is two
    calls on purpose -- the manifest flag means every enabled variant of that
    facet ran, so the variants cannot be split across slices.
    """

    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1, paragraphs_per_section=2)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.people = factories.make_facet(
            query_section_one={"en": "Who matters here?"},
            schema_section_one={"name": {"type": "string"}},
        )
        self.places = factories.make_facet(
            singular="place",
            plural="places",
            name="Place",
            query_section_one={"en": "Where is this?"},
            schema_section_one={"name": {"type": "string"}},
        )
        for facet in (self.people, self.places):
            factories.make_facet_application(
                facet, book=self.book, use_section_one=True, use_content_all=False
            )
        self.calls = []
        patcher = mock.patch.object(answering, "answer_object", self._answer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _answer(self, prompt, instruction, properties, model=None, name="answer"):
        self.calls.append(name)
        if "analysis" in properties:
            return {"analysis": "A prose reading of the chapter."}
        return {"name": "Something"}

    def a_job(self, facets=("people", "places")):
        task, _ = create_gather_info_task(
            self.section, needs(section_facets=list(facets))
        )
        return task.jobs.get(in_section=self.section)

    def test_one_slice_does_one_facet_in_two_calls(self):
        job = self.a_job()
        outcome = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertEqual(self.calls, ["facet_prose", "person_one"])
        job.refresh_from_db()
        self.assertEqual(job.gather_info_status["remaining_facets"], ["places"])

    def test_the_second_slice_takes_the_second_facet_and_ends_the_job(self):
        job = self.a_job()
        for _ in range(2):
            if BackgroundJob.objects.filter(pk=job.pk).exists():
                gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(
            self.calls, ["facet_prose", "person_one", "facet_prose", "place_one"]
        )
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())
        self.assertEqual(
            sorted(
                FindingOccurrence.objects.values_list(
                    "of_facet__machine_name_plural", flat=True
                )
            ),
            ["people", "places"],
        )

    def test_a_facet_the_section_owes_nothing_on_costs_no_call(self):
        """
        Not asked for, no variant enabled, or already flagged: the slice still
        turns the cursor, so the job finishes rather than idling on it.
        """
        factories.make_manifest(self.section, facets=["people", "places"])
        job = self.a_job()
        for _ in range(2):
            if BackgroundJob.objects.filter(pk=job.pk).exists():
                gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(self.calls, [])
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())

    def test_the_fingerprint_moves_as_the_facet_cursor_does(self):
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()

        self.assertNotEqual(before, after)


@WITH_KEY
class ClusterFindingsSliceTests(NoProviderCalls, TestCase):
    """
    The clustering phase: one facet per slice, and no inner cursor -- every
    unclustered mention of the facet goes in one call, because deciding that two
    mentions are the same entity is the judgement that needs to see them
    together.
    """

    def setUp(self):
        super().setUp()
        self.people = factories.make_facet()
        self.places = factories.make_facet(
            singular="place", plural="places", name="Place"
        )
        self.book = factories.make_book(sections=1, paragraphs_per_section=2)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.block = self.section.contents_ordered()[0]
        for facet in (self.people, self.places):
            factories.make_content_manifest(self.block, facets=[])
            FindingOccurrence.objects.create(
                of_facet=facet,
                scope=FindingOccurrence.Scope.CONTENT,
                in_book=self.book,
                in_section=self.section,
                in_block=self.block,
                in_block_pi=self.block.path_id,
                name=f"A {facet.machine_name_singular}",
                description="Mentioned once.",
                quote="a quote",
            )
        self.calls = []
        patcher = mock.patch.object(answering, "answer_object", self._answer)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _answer(self, prompt, instruction, properties, model=None, name="answer"):
        facet = "people" if "mentions of people" in instruction else "places"
        self.calls.append(facet)
        return {"clusters": [{"name": "One entity", "mention_ids": ["M1"]}]}

    def a_job(self):
        task, _ = create_gather_info_task(
            self.section, needs(context_facets=["people", "places"])
        )
        return task.jobs.get(in_section=self.section)

    def test_the_phase_is_planned_from_contexts_alone(self):
        job = self.a_job()
        self.assertEqual(
            job.of_task.gather_info["estimated_phases"], ["section_cluster_findings"]
        )
        self.assertEqual(
            job.gather_info_status["phase"], "section_cluster_findings"
        )

    def test_one_slice_clusters_one_facet(self):
        job = self.a_job()
        outcome = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(outcome, Outcome.WORKED)
        self.assertEqual(self.calls, ["people"])
        job.refresh_from_db()
        self.assertEqual(job.gather_info_status["remaining_facets"], ["places"])
        self.assertEqual(
            FindingOccurrence.objects.filter(of_context__isnull=False).count(), 1
        )

    def test_the_second_slice_takes_the_second_facet_and_ends_the_job(self):
        job = self.a_job()
        for _ in range(2):
            if BackgroundJob.objects.filter(pk=job.pk).exists():
                gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(self.calls, ["people", "places"])
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())
        self.assertEqual(
            FindingOccurrence.objects.filter(of_context__isnull=True).count(), 0
        )

    def test_a_facet_that_has_been_deleted_is_dropped(self):
        job = self.a_job()
        self.places.delete()

        with self.assertLogs("vault.runner.gather", level="WARNING"):
            for _ in range(2):
                if BackgroundJob.objects.filter(pk=job.pk).exists():
                    gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).run()

        self.assertEqual(self.calls, ["people"])
        self.assertFalse(BackgroundJob.objects.filter(pk=job.pk).exists())

    def test_the_fingerprint_moves_as_the_facet_cursor_does(self):
        job = self.a_job()
        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()

        self.assertNotEqual(before, after)


@WITH_KEY
class SectionEssentialsSliceTests(NoProviderCalls, TestCase):
    """
    The first phase walked end to end, with only the model call stubbed.

    Everything between the poll and the manifest is real here: the queryset that
    offers the job, the grip, the generating tool, the records it writes and the
    phase advance. It is the shape of the check that §14's step 5 asks for, and
    the only thing it cannot cover is what a real model answers.
    """

    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=2)
        self.root = self.book.sections.get(path_full="main")

    def answering_with(self, raises=None):
        asked = Asked(
            fields={
                "caption": "A quiet harbour",
                "theme": "Arrival and silence",
                "prose_summary": "A stranger arrives.",
                "brief_summary": "A stranger arrives.",
                "llm_summary": "Arrival; silence.",
                "paragraph_segments": [
                    {
                        "ranges": ["1-2"],
                        "caption": "The arrival",
                        "description": "The stranger reaches the harbour.",
                        "keywords": ["arrival"],
                    }
                ],
            }
        )
        if raises is not None:

            def refuse(*args, **kwargs):
                asked.calls += 1
                raise raises

            patcher = mock.patch.object(answering, "answer_object", refuse)
        else:
            patcher = mock.patch.object(
                answering, "answer_object", asked.object_asked
            )
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def test_a_slice_writes_the_records_and_finishes_the_job(self):
        asked = self.answering_with()
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest", "outline"])
        )
        job = task.jobs.get(in_section=self.book.sections.get(path_full="main.ch1"))

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        self.assertEqual(subject.run(), Outcome.WORKED)

        self.assertEqual(asked.calls, 1)
        section = self.book.sections.get(path_full="main.ch1")
        self.assertTrue(
            EssentialDigest.objects.filter(in_section=section, in_block=None).exists()
        )
        self.assertTrue(
            EssentialOutline.objects.filter(in_section=section, in_block=None).exists()
        )
        self.assertIn(
            "digest",
            manifests.read_completed(SectionInfoRecord, section)["essentials"],
        )
        # One phase in the plan, so finishing it finishes the job.
        job.refresh_from_db()
        self.assertIsNotNone(job.finished_at)

    def test_the_fingerprint_moves_on_the_slice_that_finishes_the_job(self):
        """
        The watchdog's only evidence, and the term this phase added to it.

        `section_essentials` keeps no cursor, and it is the last phase of most
        plans -- so the slice that does the work advances nothing a cursor-and-
        phase tuple can see: the phase name stays put and the job is finished
        instead. Nothing would be abandoned for it today, since a finished job
        leaves the poll, but it is the pyramid trap's shape and the term is free.
        """
        self.answering_with()
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest"], section_facets=["people"])
        )
        job = task.jobs.get(in_section=self.book.sections.get(path_full="main.ch1"))
        # Point it at the essentials phase: the plan puts facets first.
        reset_job_to(BackgroundJob.objects.get(pk=job.pk), "section_essentials")

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        before = subject.fingerprint()
        subject.run()
        after = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk)).fingerprint()

        self.assertNotEqual(before, after)

    def test_a_refused_call_defers_and_leaves_the_job_where_it_was(self):
        self.answering_with(raises=RuntimeError("the provider said no"))
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest"])
        )
        job = task.jobs.get(in_section=self.book.sections.get(path_full="main.ch1"))

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        with self.assertLogs("vault.runner.gather", level="WARNING"):
            self.assertEqual(subject.run(), Outcome.DEFERRED)

        job.refresh_from_db()
        self.assertEqual(job.gather_info_status["phase"], "section_essentials")
        self.assertIsNone(job.finished_at)
        section = self.book.sections.get(path_full="main.ch1")
        self.assertEqual(
            manifests.read_completed(SectionInfoRecord, section)["essentials"], []
        )
        self.assertFalse(EssentialDigest.objects.filter(in_section=section).exists())

    def test_a_section_already_done_costs_no_call_and_still_advances(self):
        """
        What makes a re-run cheap. The slice is honest work -- the job moves on --
        but nothing was asked and nothing was paid for.
        """
        section = self.book.sections.get(path_full="main.ch1")
        factories.make_manifest(section, essentials=["digest", "outline"])
        asked = self.answering_with()
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest", "outline"])
        )
        job = task.jobs.get(in_section=section)

        subject = gather.GatherInfoJob(BackgroundJob.objects.get(pk=job.pk))
        self.assertEqual(subject.run(), Outcome.WORKED)

        self.assertEqual(asked.calls, 0)
        job.refresh_from_db()
        self.assertIsNotNone(job.finished_at)

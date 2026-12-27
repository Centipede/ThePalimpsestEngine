"""
Planning a gather-info run, and the rows it writes.

Nothing here runs a phase -- the runner does that -- so what is worth asserting is
what the rows SAY: which phases were planned, which job owns the pyramid, which
jobs were finished before they started, and what a second run over the same
subtree does to the first.
"""

from django.test import TestCase

from vault.models import BackgroundJob, BackgroundTask
from vault.tests import factories
from vault.tools.essentials import ABSORBED
from vault.tools.scheduling import (
    PYRAMID_PHASE,
    create_gather_info_task,
    plan_gather_info_phases,
    pyramid_root_pf,
)


def needs(
    *,
    section_essentials=(),
    section_facets=(),
    context_facets=(),
    content_essentials=(),
    content_facets=(),
):
    return BackgroundTask.GINeeds(
        for_sections=BackgroundTask.GIOrderList(
            essentials=list(section_essentials), facets=list(section_facets)
        ),
        for_contexts=BackgroundTask.GIContextList(facets=list(context_facets)),
        for_content=BackgroundTask.GIOrderList(
            essentials=list(content_essentials), facets=list(content_facets)
        ),
        for_segments=BackgroundTask.GIOrderList(essentials=[], facets=[]),
    )


class PlanningTests(TestCase):
    def test_nothing_asked_for_plans_nothing(self):
        self.assertEqual(plan_gather_info_phases(needs()), [])

    def test_block_digests_plan_the_summarize_phase(self):
        self.assertEqual(
            plan_gather_info_phases(needs(content_essentials=["digest"])),
            ["blocks_summarize"],
        )

    def test_block_facets_imply_clustering(self):
        # Unclustered occurrences are of no use to anyone, so finding them always
        # implies the grouping phase.
        self.assertEqual(
            plan_gather_info_phases(needs(content_facets=["people"])),
            ["blocks_find_facets", "section_cluster_findings"],
        )

    def test_clustering_can_be_asked_for_on_its_own(self):
        self.assertEqual(
            plan_gather_info_phases(needs(context_facets=["people"])),
            ["section_cluster_findings"],
        )

    def test_absorbed_asks_for_the_pyramid_and_not_the_plain_phase(self):
        # The pyramid's down step IS the plain call with the ascent context
        # added. Planning both would let the plain phase overwrite a section's
        # absorbed summaries with own-text ones, in an order nobody controls.
        plan = plan_gather_info_phases(
            needs(section_essentials=["digest", "outline", ABSORBED])
        )
        self.assertEqual(plan, [PYRAMID_PHASE])
        self.assertNotIn("section_essentials", plan)

    def test_section_essentials_without_absorbed_plan_the_plain_phase(self):
        self.assertEqual(
            plan_gather_info_phases(needs(section_essentials=["digest"])),
            ["section_essentials"],
        )

    def test_the_phases_come_out_in_pipeline_order(self):
        plan = plan_gather_info_phases(
            needs(
                content_essentials=["digest"],
                content_facets=["people"],
                section_facets=["places"],
                section_essentials=["digest"],
            )
        )
        self.assertEqual(
            plan,
            [
                "blocks_summarize",
                "blocks_find_facets",
                "section_cluster_findings",
                "section_find_facets",
                "section_essentials",
            ],
        )


class CreateTaskTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=3)
        cls.root = cls.book.sections.get(path_full="main")
        cls.chapter = cls.book.sections.get(path_full="main.ch1")

    def test_a_run_that_would_do_nothing_is_refused(self):
        task, error = create_gather_info_task(self.chapter, needs())
        self.assertIsNone(task)
        self.assertIn("No phases planned", error)
        self.assertFalse(BackgroundTask.objects.exists())

    def test_one_job_per_section_in_the_subtree(self):
        task, error = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        self.assertIsNone(error)
        self.assertEqual(task.goal, BackgroundTask.Goal.GATHER_INFO)
        self.assertEqual(task.jobs.count(), 4)  # the root and its three chapters
        self.assertEqual(
            set(task.jobs.values_list("gather_info_status__phase", flat=True)),
            {"blocks_summarize"},
        )

    def test_the_root_section_owns_the_pyramid_and_the_others_are_done(self):
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=["digest", ABSORBED])
        )
        walker = task.jobs.filter(
            gather_info_status__phase=PYRAMID_PHASE
        ).select_related("in_section")
        self.assertEqual(walker.count(), 1)
        self.assertEqual(str(walker.first().in_section.path_full), "main")

        # The rest are finished before anything starts: on a large book that
        # saves a tick per section, which is minutes against an hour.
        others = task.jobs.exclude(pk=walker.first().pk)
        self.assertEqual(others.count(), 3)
        self.assertTrue(all(job.finished_at is not None for job in others))

    def test_a_skipped_job_has_no_phase_key_at_all(self):
        # Not a stored null: a JSON null still matches phase__isnull=False, so a
        # null would make the runner pick the job up for ever.
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=[ABSORBED])
        )
        skipped = task.jobs.filter(finished_at__isnull=False).first()
        self.assertNotIn("phase", skipped.gather_info_status)

    def test_the_pyramid_root_is_recorded_rather_than_elected(self):
        task, _ = create_gather_info_task(
            self.chapter, needs(section_essentials=[ABSORBED])
        )
        self.assertEqual(task.gather_info["pyramid_root_pf"], "main.ch1")
        self.assertEqual(pyramid_root_pf(task), "main.ch1")

    def test_a_task_with_no_recorded_root_elects_the_shallowest_section(self):
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=[ABSORBED])
        )
        task.gather_info["pyramid_root_pf"] = None
        task.save(update_fields=["gather_info"])
        self.assertEqual(pyramid_root_pf(task), "main")

    def test_a_start_time_is_recorded_so_a_forced_run_can_end(self):
        # Without it a forced pyramid cannot tell a step it has already done this
        # run from one it has not, which is the difference between finishing and
        # looping.
        task, _ = create_gather_info_task(
            self.root, needs(section_essentials=[ABSORBED]), force=True
        )
        self.assertIsNotNone(task.gather_info["pyramid_started_at"])
        self.assertTrue(task.gather_info["force"])

    def test_a_second_run_over_the_same_subtree_replaces_the_first(self):
        first, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        second, _ = create_gather_info_task(
            self.chapter, needs(content_essentials=["digest"])
        )
        self.assertFalse(BackgroundTask.objects.filter(pk=first.pk).exists())
        self.assertEqual(BackgroundTask.objects.count(), 1)
        self.assertEqual(second.jobs.count(), 1)

    def test_a_refused_run_leaves_the_running_one_alone(self):
        running, _ = create_gather_info_task(
            self.root, needs(content_essentials=["digest"])
        )
        task, error = create_gather_info_task(self.root, needs())
        self.assertIsNotNone(error)
        self.assertTrue(BackgroundTask.objects.filter(pk=running.pk).exists())

    def test_an_identity_scan_over_the_same_sections_survives(self):
        """
        The old server deleted every task with a job in the subtree, which took
        the identity scans with it: a match-identity task has one job per section
        it is triaging, so a gather run over a book wiped the scans over that
        book -- and with them the frontier and the dormancy the scan is designed
        to keep. Only gather-info tasks are replaced here.
        """
        facet = factories.make_facet()
        identity = factories.make_identity(facet=facet)
        scan = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.MATCH_IDENTITY,
            for_identity=identity,
            in_book=self.book,
        )
        BackgroundJob.objects.create(of_task=scan, in_section=self.chapter)

        create_gather_info_task(self.root, needs(content_essentials=["digest"]))

        self.assertTrue(BackgroundTask.objects.filter(pk=scan.pk).exists())
        self.assertEqual(scan.jobs.count(), 1)

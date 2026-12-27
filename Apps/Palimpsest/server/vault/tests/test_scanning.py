"""
Starting and steering an identity scan -- the half a request is allowed to do.

No model is called anywhere in this module's subject, which is the point: the
queryset layer narrows the field, the task records where to start, and the
frontier reaches one ring further out. Everything that costs money is the
runner's.
"""

from django.test import TestCase
from django.utils import timezone

from vault.models import BackgroundJob, BackgroundTask, FindingCandidate
from vault.tests import factories
from vault.tools.scanning import (
    RING_STEP,
    candidate_contexts_in_section,
    ensure_match_task,
    expand_frontier,
    request_dossier_rebuild,
    start_identity_scan,
)


class ScanningTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=6)
        cls.sections = {
            str(section.path_full): section for section in cls.book.sections.all()
        }
        cls.identity = factories.make_identity(
            facet=cls.facet,
            dossier=True,
            # A built dossier is not automatically a current one: with no
            # recorded occurrence count `_corpus_is_stale` says it is behind, and
            # a task would start at build_dossier. The scans below are about the
            # frontier, so the dossier is made current here on purpose.
            dossier_info={"corpus_occurrence_count": 500},
        )

    def a_context_in(self, path_full, name="Mr Hyde", identity=None):
        context, _ = factories.make_finding(
            self.sections[path_full], self.facet, name=name, identity=identity
        )
        return context


class CandidateContextTests(ScanningTestCase):
    def test_only_contexts_of_the_same_facet_are_candidates(self):
        other_facet = factories.make_facet(
            singular="place", plural="places", name="Place"
        )
        self.a_context_in("main.ch1")
        factories.make_finding(
            self.sections["main.ch1"], other_facet, name="The harbour"
        )
        found = candidate_contexts_in_section(
            self.sections["main.ch1"], self.identity
        )
        self.assertEqual(found.count(), 1)

    def test_an_identified_context_is_not_a_candidate(self):
        self.a_context_in("main.ch1", identity=self.identity)
        self.assertFalse(
            candidate_contexts_in_section(
                self.sections["main.ch1"], self.identity
            ).exists()
        )

    def test_a_context_already_decided_about_is_not_a_candidate(self):
        context = self.a_context_in("main.ch1")
        factories.make_candidate(self.identity, context)
        self.assertFalse(
            candidate_contexts_in_section(
                self.sections["main.ch1"], self.identity
            ).exists()
        )


class EnsureTaskTests(ScanningTestCase):
    def test_an_identity_without_a_facet_is_refused_in_words(self):
        bare = factories.make_identity(name="Nobody", qid="Q9", facet=None)
        task, error = ensure_match_task(bare, self.sections["main.ch1"])
        self.assertIsNone(task)
        self.assertIn("no facet", error)

    def test_a_seed_is_required(self):
        task, error = ensure_match_task(self.identity, None)
        self.assertIsNone(task)
        self.assertIn("seed section", error)

    def test_a_new_task_starts_at_the_seed(self):
        task, error = ensure_match_task(self.identity, self.sections["main.ch2"])
        self.assertIsNone(error)
        payload = task.get_match_identity_obj()
        self.assertEqual(payload.frontier.seed_section_pf, "main.ch2")
        self.assertEqual(payload.frontier.radius, 0)
        self.assertFalse(payload.frontier.exhausted)
        self.assertEqual(task.for_identity, self.identity)
        self.assertEqual(task.in_book, self.book)

    def test_an_identity_with_a_fresh_dossier_goes_straight_to_scanning(self):
        task, _ = ensure_match_task(self.identity, self.sections["main.ch1"])
        self.assertEqual(task.get_match_identity_obj().phase, "scanning")

    def test_an_identity_with_no_dossier_builds_one_first(self):
        bare = factories.make_identity(name="Utterson", qid="Q22", facet=self.facet)
        task, _ = ensure_match_task(bare, self.sections["main.ch1"])
        self.assertEqual(task.get_match_identity_obj().phase, "build_dossier")

    def test_a_grown_corpus_makes_the_dossier_stale_again(self):
        # Without this the first chapter's summary would be used for ever, and
        # the dossier would never learn the names later chapters introduce.
        self.identity.dossier_info = {"corpus_occurrence_count": 1}
        self.identity.save(update_fields=["dossier_info"])
        for index in range(1, 4):
            factories.make_finding(
                self.sections[f"main.ch{index}"],
                self.facet,
                name="Hyde",
                identity=self.identity,
            )
        task, _ = ensure_match_task(self.identity, self.sections["main.ch1"])
        self.assertEqual(task.get_match_identity_obj().phase, "build_dossier")

    def test_there_is_only_ever_one_task_per_identity(self):
        first, _ = ensure_match_task(self.identity, self.sections["main.ch1"])
        second, _ = ensure_match_task(self.identity, self.sections["main.ch4"])
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(
            BackgroundTask.objects.filter(
                goal=BackgroundTask.Goal.MATCH_IDENTITY
            ).count(),
            1,
        )

    def test_a_dormant_task_is_woken_and_re_seeded(self):
        """
        The difference from a gather-info task: it is never deleted when it runs
        out of work, so the tenth chapter the user links becomes a fresh start.
        """
        task, _ = ensure_match_task(self.identity, self.sections["main.ch1"])
        payload = task.get_match_identity_obj()
        payload.phase = "dormant"
        payload.note = "Frontier exhausted."
        payload.frontier.radius = 20
        payload.frontier.exhausted = True
        task.set_match_identity_obj(payload)
        task.save()

        woken, _ = ensure_match_task(self.identity, self.sections["main.ch5"])
        payload = woken.get_match_identity_obj()
        self.assertEqual(payload.phase, "scanning")
        self.assertIsNone(payload.note)
        self.assertEqual(payload.frontier.seed_section_pf, "main.ch5")
        self.assertEqual(payload.frontier.radius, 0)
        self.assertFalse(payload.frontier.exhausted)


class FrontierTests(ScanningTestCase):
    def setUp(self):
        # Every chapter holds one unidentified person, so the rings have
        # something to find in each direction.
        for path_full in self.sections:
            self.a_context_in(path_full, name=f"Someone in {path_full}")
        self.task, _ = ensure_match_task(self.identity, self.sections["main.ch3"])

    def test_one_expansion_enqueues_a_ring_step_of_sections(self):
        result, error = expand_frontier(self.task)
        self.assertIsNone(error)
        self.assertEqual(len(result["added"]), RING_STEP)
        self.assertEqual(self.task.jobs.count(), RING_STEP)

    def test_it_reaches_outwards_from_the_seed_in_both_directions(self):
        result, _ = expand_frontier(self.task)
        self.assertEqual(set(result["added"]), {"main.ch2", "main.ch4"})

    def test_a_second_expansion_goes_one_ring_further(self):
        expand_frontier(self.task)
        result, _ = expand_frontier(self.task)
        self.assertEqual(set(result["added"]), {"main.ch1", "main.ch5"})

    def test_a_section_with_nothing_to_look_at_is_not_enqueued(self):
        # A chapter that mentions nobody must not become a job with no work.
        self.task.jobs.all().delete()
        self.sections["main.ch2"].findingcontexts.all().delete()
        result, _ = expand_frontier(self.task)
        self.assertNotIn("main.ch2", result["added"])

    def test_a_section_that_already_has_a_job_is_not_enqueued_twice(self):
        """
        path_full is a django_ltree PathValue, which neither equals nor hashes
        equal to its own string form. Comparing raw values against str(...) makes
        this guard silently useless -- and a re-wake resets the radius to 0, so
        every ring would be walked again.
        """
        expand_frontier(self.task)
        before = set(self.task.jobs.values_list("in_section__path_full", flat=True))
        woken, _ = ensure_match_task(self.identity, self.sections["main.ch3"])
        expand_frontier(woken)
        counts = {}
        for path in woken.jobs.values_list("in_section__path_full", flat=True):
            counts[str(path)] = counts.get(str(path), 0) + 1
        self.assertTrue(before)
        self.assertEqual(max(counts.values()), 1)

    def test_the_frontier_is_exhausted_only_once_the_rings_run_out(self):
        for _ in range(10):
            result, _ = expand_frontier(self.task)
            if result["exhausted"]:
                break
        self.assertTrue(result["exhausted"])

    def test_a_vanished_seed_exhausts_the_frontier_with_a_note(self):
        payload = self.task.get_match_identity_obj()
        payload.frontier.seed_section_pf = "main.gone"
        self.task.set_match_identity_obj(payload)
        self.task.save()

        result, error = expand_frontier(self.task)
        self.assertIsNone(error)
        self.assertTrue(result["exhausted"])
        self.assertIn("is gone", self.task.get_match_identity_obj().note)

    def test_a_task_with_no_book_is_refused_rather_than_scanning_another(self):
        self.task.in_book = None
        self.task.save(update_fields=["in_book"])
        result, error = expand_frontier(self.task)
        self.assertIsNone(result)
        self.assertIn("no book", error)


class StartScanTests(ScanningTestCase):
    def test_without_a_seed_the_last_touched_linked_chapter_is_used(self):
        factories.make_finding(
            self.sections["main.ch4"],
            self.facet,
            name="Hyde",
            identity=self.identity,
        )
        result, error = start_identity_scan(self.identity)
        self.assertIsNone(error)
        self.assertEqual(str(result["seed_section"].path_full), "main.ch4")

    def test_an_identity_linked_to_nothing_is_told_what_to_do(self):
        result, error = start_identity_scan(self.identity)
        self.assertIsNone(result)
        self.assertIn("Link a finding to it first", error)

    def test_an_explicit_seed_is_honoured(self):
        result, error = start_identity_scan(
            self.identity, seed_section=self.sections["main.ch2"]
        )
        self.assertIsNone(error)
        self.assertEqual(str(result["seed_section"].path_full), "main.ch2")


class DossierRebuildTests(ScanningTestCase):
    def test_a_rebuild_is_queued_by_setting_the_phase(self):
        task, _ = ensure_match_task(self.identity, self.sections["main.ch1"])
        payload = task.get_match_identity_obj()
        payload.phase = "dormant"
        task.set_match_identity_obj(payload)
        task.save()

        result, error = request_dossier_rebuild(self.identity)
        self.assertIsNone(error)
        self.assertEqual(result["mode"], "queued")
        payload = result["task"].get_match_identity_obj()
        self.assertEqual(payload.phase, "build_dossier")
        self.assertTrue(payload.force)

    def test_an_identity_with_no_task_is_told_to_start_a_scan(self):
        result, error = request_dossier_rebuild(self.identity)
        self.assertIsNone(result)
        self.assertIn("no scan task", error)


class ApiTests(ScanningTestCase):
    """The two identity endpoints, which were 501 until the runner existed."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from django.contrib.auth import get_user_model

        users = get_user_model().objects
        cls.curator = users.create_user(
            username="curator-scan", password="x", is_staff=True
        )
        cls.reader = users.create_user(username="reader-scan", password="x")

    def as_curator(self):
        self.client.force_login(self.curator)
        return self.client

    def test_start_scan_seeds_a_task_and_reports_the_phase(self):
        factories.make_finding(
            self.sections["main.ch2"],
            self.facet,
            name="Hyde",
            identity=self.identity,
        )
        response = self.as_curator().post(
            f"/api/vault/found-identity/{self.identity.pk}/start_scan/",
            {},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["phase"], "scanning")
        self.assertEqual(body["seed_section"]["path_full"], "main.ch2")
        self.assertTrue(
            BackgroundTask.objects.filter(
                pk=body["task_id"], goal=BackgroundTask.Goal.MATCH_IDENTITY
            ).exists()
        )

    def test_start_scan_accepts_an_explicit_seed(self):
        response = self.as_curator().post(
            f"/api/vault/found-identity/{self.identity.pk}/start_scan/",
            {"seed_section_id": self.sections["main.ch5"].pk},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["seed_section"]["path_full"], "main.ch5")

    def test_start_scan_relays_a_refusal_as_400(self):
        response = self.as_curator().post(
            f"/api/vault/found-identity/{self.identity.pk}/start_scan/",
            {},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Link a finding to it first", response.json()["error"])

    def test_start_scan_is_staff_only(self):
        self.client.force_login(self.reader)
        response = self.client.post(
            f"/api/vault/found-identity/{self.identity.pk}/start_scan/",
            {},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    def test_rebuild_dossier_queues_rather_than_building(self):
        ensure_match_task(self.identity, self.sections["main.ch1"])
        response = self.as_curator().post(
            f"/api/vault/found-identity/{self.identity.pk}/rebuild_dossier/",
            {},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["mode"], "queued")

    def test_rebuild_dossier_refuses_the_old_inline_escape_hatch(self):
        # It built the dossier in the request on the old server. There is no
        # model client here to do that with, and saying so is better than
        # answering "queued" to someone who asked for the blocking path.
        ensure_match_task(self.identity, self.sections["main.ch1"])
        response = self.as_curator().post(
            f"/api/vault/found-identity/{self.identity.pk}/rebuild_dossier/",
            {"inline": True},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 501)
        self.assertIn("no model client", response.json()["error"])


class StartGatherInfoApiTests(ScanningTestCase):
    """The two section buttons, likewise."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        from django.contrib.auth import get_user_model

        cls.curator = get_user_model().objects.create_user(
            username="curator-gather", password="x", is_staff=True
        )

    def url(self, action, path_full="main.ch1"):
        return (
            f"/api/vault/book/{self.book.machine_name}/section/{path_full}"
            f"/maintenance/job/{action}"
        )

    def test_start_gather_info_writes_a_task(self):
        self.client.force_login(self.curator)
        response = self.client.post(
            self.url("start_gather_info"),
            {"content": {"essentials": ["digest"]}},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        task = BackgroundTask.objects.get(pk=response.json()["task_id"])
        self.assertEqual(task.gather_info["estimated_phases"], ["blocks_summarize"])
        self.assertEqual(task.jobs.count(), 1)

    def test_start_gather_info_refuses_an_empty_request_in_words(self):
        self.client.force_login(self.curator)
        response = self.client.post(
            self.url("start_gather_info"), {}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("No phases planned", response.json()["message"])

    def test_start_essentials_pyramid_plans_the_pyramid_and_reports_the_walk(self):
        self.client.force_login(self.curator)
        response = self.client.post(
            self.url("start_essentials_pyramid", "main"),
            {},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        body = response.json()
        task = BackgroundTask.objects.get(pk=body["task_id"])
        self.assertEqual(
            task.gather_info["needs"]["for_sections"]["essentials"],
            ["digest", "outline", "absorbed"],
        )
        self.assertIn("totals", body)
        self.assertIn("next_step", body)

    def test_the_pyramid_can_be_asked_for_without_an_outline(self):
        self.client.force_login(self.curator)
        response = self.client.post(
            self.url("start_essentials_pyramid", "main"),
            {"outline": False},
            content_type="application/json",
        )
        task = BackgroundTask.objects.get(pk=response.json()["task_id"])
        self.assertEqual(
            task.gather_info["needs"]["for_sections"]["essentials"],
            ["digest", "absorbed"],
        )

    def test_the_section_buttons_are_staff_only(self):
        reader = __import__("django.contrib.auth", fromlist=["get_user_model"])
        user = reader.get_user_model().objects.create_user(
            username="reader-gather", password="x"
        )
        self.client.force_login(user)
        response = self.client.post(
            self.url("start_gather_info"), {}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 403)

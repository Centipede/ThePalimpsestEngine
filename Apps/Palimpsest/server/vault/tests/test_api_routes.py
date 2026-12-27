"""
The route table, the 501s, search and the Wikidata lookup.

What this module is really about is **the answers given to requests this backend
cannot fulfil.** Three different answers, and the difference between them is the
whole point:

  * a route that exists and works -> 200;
  * a route that exists and needs something this backend has not got -> 501
    **with a reason naming what is missing**, because a staff user will press the
    button and that sentence is their entire experience of the feature;
  * a route the frontend never calls -> 501 from the catch-all, with the path,
    rather than Django's HTML 404, which is indistinguishable from a routing
    mistake.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from vault import views
from vault.models import BackgroundJob, BackgroundTask
from vault.tests import factories


class RoutesTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reader = users.create_user(username="reader", password="x")
        cls.curator = users.create_user(username="curator", password="x", is_staff=True)
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=1)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.reader)

    def as_curator(self):
        client = APIClient()
        client.force_authenticate(user=self.curator)
        return client


class NotMigratedTests(RoutesTestCase):
    def section_kwargs(self):
        return {"bookmn": self.book.machine_name, "secpf": "main.ch1"}

    def test_each_staff_button_answers_501_with_its_own_reason(self):
        """
        Not the generic sentence. Each of these is a button in the staff UI, and
        a reason that merely says "not migrated" has not answered the person who
        pressed it.

        Two reasons used to be here and are gone: the four routes that only had
        to write a row for a background process now do exactly that. The facet
        editor's "draft these prompts" button went the same way in December 2026
        -- it is a real action on the viewset now. What is left is the per-block
        gather, kept deliberately: the pipeline gathers over six phases at three
        levels, and a synchronous button that does one block of it no longer
        earns its place.
        """
        cases = {
            reverse(
                "content-run-gather-info",
                kwargs={**self.section_kwargs(), "blockpi": "0.p"},
            ): "language model",
        }

        client = self.as_curator()
        for url, expected in cases.items():
            with self.subTest(url=url):
                response = client.post(url, {}, format="json")
                self.assertEqual(response.status_code, 501)
                self.assertIn(expected, response.json()["detail"])

    def test_a_reasoned_501_still_requires_authentication(self):
        """
        These stand in for real staff endpoints. Answering them to a stranger
        would say more about the system than a stranger should learn.
        """
        anonymous = APIClient()
        url = reverse(
            "content-run-gather-info",
            kwargs={**self.section_kwargs(), "blockpi": "0.p"},
        )
        self.assertEqual(anonymous.post(url, {}, format="json").status_code, 401)

    def test_an_unrouted_path_answers_501_with_the_path(self):
        """
        Rather than an HTML 404. These are the endpoints the frontend does not
        call -- search-ai, the page view, the wikipedia and wiktionary lookups --
        and falling through is the right answer for them.
        """
        for path in (
            "/api/vault/search/",
            "/api/vault/search-ai/",
            f"/api/vault/book/{self.book.machine_name}/page/12/",
            "/api/vault/lookup/wikipedia/",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 501)
                self.assertIn(path, response.json()["error"])

    def test_the_catch_all_answers_without_authentication(self):
        """
        It says nothing but "this path is not here", which is not a secret, and
        a 401 would be a worse answer to a routing question.
        """
        anonymous = APIClient()
        self.assertEqual(anonymous.get("/api/vault/nonsense/").status_code, 501)

    def test_the_catch_all_does_not_suppress_the_appended_slash(self):
        """
        Mounting a catch-all switches `APPEND_SLASH` off for the whole prefix,
        because Django appends the slash by noticing a path did *not* resolve.
        The library's own calls all carry the slash, so nothing here depends on
        this today -- it is asserted on both prefixes because the study side was
        broken by exactly this and the next unslashed call could be either.
        """
        response = self.client.get(f"/api/vault/book/{self.book.machine_name}")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(
            response["Location"], f"/api/vault/book/{self.book.machine_name}/"
        )

    def test_a_path_that_is_absent_with_or_without_the_slash_is_not_redirected(self):
        """
        The catch-all matches the slashed form too, so the naive check calls
        every path valid and answers a *permanent* redirect -- which a browser
        caches -- before giving the same 501 one request later.
        """
        self.assertEqual(self.client.get("/api/vault/nonsense").status_code, 501)


class MaintenanceRouteTests(RoutesTestCase):
    def section_kwargs(self):
        return {"bookmn": self.book.machine_name, "secpf": "main.ch1"}

    def test_the_three_answerable_maintenance_routes_need_staff(self):
        urls = [
            reverse("section-active-background-task", kwargs=self.section_kwargs()),
            reverse("section-pyramid-status", kwargs=self.section_kwargs()),
        ]
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(self.as_curator().get(url).status_code, 200)

    def test_remove_records_needs_staff(self):
        url = reverse("section-remove-records", kwargs=self.section_kwargs())
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 403)
        self.assertEqual(
            self.as_curator().post(url, {}, format="json").status_code, 200
        )

    def test_active_background_task_is_empty_when_nothing_ran(self):
        """
        Which is the truth here: nothing in this backend runs a worker, so the
        pane shows "no task" and is right to.

        An **empty body**, which is what `Response(None)` renders and what the
        old server sent. SectionAdminInfoPanel reads it with `jsonOrNull`, so
        this is the shape it is built for; sending a literal `null` instead
        would also work, and sending `{}` would not.
        """
        url = reverse("section-active-background-task", kwargs=self.section_kwargs())
        response = self.as_curator().get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b"")

    def test_a_scan_is_reported_with_the_name_of_who_is_being_looked_for(self):
        """
        "match-identity" over a list of chapter rows says nothing about which
        person is being looked for, and a scan has no title.
        """
        facet = factories.make_facet()
        identity = factories.make_identity(facet=facet, name="Edward Hyde")
        task = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.MATCH_IDENTITY,
            for_identity=identity,
            in_book=self.book,
            match_identity={"phase": "scanning", "note": None},
        )
        BackgroundJob.objects.create(
            of_task=task,
            in_section=self.book.sections.get(path_full="main.ch1"),
            match_identity_status={"remaining_context_ids": [7, 8]},
        )

        url = reverse("section-active-background-task", kwargs=self.section_kwargs())
        payload = self.as_curator().get(url).json()
        self.assertEqual(payload["goal"], "match-identity")
        self.assertEqual(payload["identity_name"], "Edward Hyde")
        self.assertEqual(payload["match_identity"]["phase"], "scanning")
        self.assertEqual(
            payload["jobs"][0]["match_identity_status"]["remaining_context_ids"],
            [7, 8],
        )

    def test_a_scan_queued_over_a_book_does_not_hide_the_run_in_this_section(self):
        """
        `-started_at` puts NULLs first in Postgres, and a scan's jobs are never
        started one at a time -- so the old ordering showed an idle scan instead
        of the gather-info run actually working here.
        """
        section = self.book.sections.get(path_full="main.ch1")
        facet = factories.make_facet()
        identity = factories.make_identity(facet=facet, name="Edward Hyde")
        scan = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.MATCH_IDENTITY,
            for_identity=identity,
            in_book=self.book,
        )
        BackgroundJob.objects.create(of_task=scan, in_section=section)

        gathering = BackgroundTask.objects.create(
            goal=BackgroundTask.Goal.GATHER_INFO, title="Gathering"
        )
        BackgroundJob.objects.create(
            of_task=gathering, in_section=section, started_at=timezone.now()
        )

        url = reverse("section-active-background-task", kwargs=self.section_kwargs())
        payload = self.as_curator().get(url).json()
        self.assertEqual(payload["goal"], "gather-info")

    def test_the_pyramid_status_reports_without_making_a_model_call(self):
        url = reverse("section-pyramid-status", kwargs=self.section_kwargs())
        payload = self.as_curator().get(url).json()
        self.assertEqual(payload["root"], "main.ch1")
        self.assertIn("steps_remaining", payload["totals"])

    def test_removing_a_sections_findings_clears_the_matching_flag(self):
        """
        The half that matters as much as the deleting: a flag left standing is a
        claim that the work is done, and the next run never looks again.
        """
        from vault.models import SectionInfoRecord
        from vault.tools import manifests

        factories.make_finding(self.section, self.facet)
        factories.make_manifest(
            self.section, facets=["people"], facet_contexts=["people"]
        )

        response = self.as_curator().post(
            reverse("section-remove-records", kwargs=self.section_kwargs()),
            {"content": {"facets": ["people"], "essentials": []}},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["deleted_counts"]["finding_occurrences"], 1)
        completed = manifests.read_completed(SectionInfoRecord, self.section)
        self.assertEqual(completed["facet_contexts"], [])

    def test_an_identified_group_is_preserved_and_reported(self):
        """
        The identity on a group is human-made work. What a rule kept comes back
        in preserved_counts, so a caller who finds the group still there need
        not go looking for a bug.
        """
        identity = factories.make_identity(facet=self.facet)
        factories.make_finding(self.section, self.facet, identity=identity)

        response = self.as_curator().post(
            reverse("section-remove-records", kwargs=self.section_kwargs()),
            {"contexts": {"facets": ["people"], "include_identified": False}},
            format="json",
        )

        payload = response.json()
        self.assertEqual(payload["preserved_counts"]["identified_contexts"], 1)
        self.assertEqual(payload["deleted_counts"]["finding_contexts"], 0)

    def test_removing_an_absorbed_digest_restores_the_own_text_version(self):
        """
        Not a deletion: the row stays and goes back to describing the section
        alone, as a complete set -- an absorbed caption above an own-text theme
        would be worse than either.
        """
        digest = factories.make_digest(
            self.section, absorbed=True, caption="The whole part"
        )
        digest.own_caption = "This chapter alone"
        digest.save(update_fields=["own_caption"])

        response = self.as_curator().post(
            reverse("section-remove-records", kwargs=self.section_kwargs()),
            {"section": {"essentials": ["absorbed"], "facets": []}},
            format="json",
        )

        self.assertEqual(response.json()["restored_counts"]["absorbed_digests"], 1)
        digest.refresh_from_db()
        self.assertEqual(digest.caption, "This chapter alone")
        self.assertIsNone(digest.absorbed_at)


class SearchTests(RoutesTestCase):
    def url(self):
        return reverse("search-corpus")

    def corpus(self):
        return {
            "op_kind": "picking",
            "steps": [
                {
                    "strategy": "include",
                    "expansion": "descendants",
                    "properties": "contents",
                    "selection": [
                        {
                            "obj_kind": "book",
                            "id": self.book.pk,
                            "abbrev": self.book.abbrev,
                            "machine_name": self.book.machine_name,
                        }
                    ],
                }
            ],
        }

    def test_no_corpus_answers_no_hits_rather_than_searching_everything(self):
        """
        Deliberate. Searching the whole library because the reader had selected
        nothing would be the one answer they did not ask for.
        """
        response = self.client.post(
            self.url(), {"expression": "harbour"}, format="json"
        )
        self.assertEqual(response.json(), {"hits": []})

    def test_no_expression_answers_no_hits(self):
        response = self.client.post(
            self.url(), {"corpus": self.corpus()}, format="json"
        )
        self.assertEqual(response.json(), {"hits": []})

    def test_a_valid_corpus_searches_and_answers_in_hits(self):
        response = self.client.post(
            self.url(),
            {"expression": "harbour", "corpus": self.corpus()},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("hits", response.json())

    def test_a_malformed_corpus_is_a_400(self):
        response = self.client.post(
            self.url(),
            {"expression": "harbour", "corpus": {"op_kind": "telepathy"}},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_an_unmigrated_search_operator_answers_501(self):
        """
        Not an empty hit list, which would read as "the corpus contains no
        match" -- a lie about the library.
        """
        response = self.client.post(
            self.url(),
            {
                "expression": "harbour",
                "corpus": {
                    "op_kind": "search_semantic_vector",
                    "query": "harbour",
                    "input_types": ["section"],
                    "output_type": "content",
                },
            },
            format="json",
        )
        self.assertEqual(response.status_code, 501)
        self.assertIn("embedding model", response.json()["detail"])

    def test_a_hit_carries_everything_the_result_row_renders(self):
        """
        The expression matches nothing because the fixture leaves search_pg_fts
        NULL -- so the shape is checked by filling it the way the ingest does.
        """
        from django.contrib.postgres.search import SearchVector

        self.section.contents.update(
            search_pg_fts=SearchVector("content_text", config="english")
        )

        response = self.client.post(
            self.url(),
            {"expression": "harbour", "corpus": self.corpus()},
            format="json",
        )
        hits = response.json()["hits"]
        self.assertTrue(hits, "the fixture prose should contain the search term")
        hit = hits[0]
        self.assertEqual(
            set(hit),
            {
                "in_book",
                "by_author",
                "in_section",
                "in_block",
                "in_block_pi",
                "on_page",
                "published",
                "book_thumbnail_url",
                "html_highlighted",
                "rank",
            },
        )
        self.assertIn("<em>", hit["html_highlighted"])
        self.assertEqual(hit["in_section"]["path_coded"], "Chapter 1")


class WikidataLookupTests(RoutesTestCase):
    """
    The parameter name is the whole of this view, and getting it wrong cost
    weeks: it read `q`, the app sends `query`, and a search for the empty string
    answers 200 with an empty list rather than complaining. Every test here was
    written against `q` and passed throughout.
    """

    def search_returning(self, result=None, error=None):
        return mock.patch(
            "vault.tools.wikidata.search",
            return_value=(result if error is None else None, error),
        )

    def test_the_parameter_is_the_one_the_app_sends(self):
        """
        `Apps/Palimpsest-Web/src/api/findings.ts` appends `query`. Asserted here
        by name rather than by behaviour, because every behavioural test below
        passes whatever the view happens to read -- which is how a view that read
        only `q` kept a green suite while the app searched for the empty string.
        The frontend is not importable from here, so this is a pin, not a check:
        if the app's parameter ever changes, the two must move together.
        """
        self.assertEqual(views.LookupWikidataView.QUERY_PARAMS[0], "query")

    def test_a_search_passes_the_facet_through(self):
        with self.search_returning({"results": [], "totalhits": 0}) as search:
            response = self.client.get(
                reverse("lookup-wikidata"), {"query": "hyde", "facet": "person"}
            )
        self.assertEqual(response.status_code, 200)
        search.assert_called_once_with("hyde", facet="person")

    def test_the_old_servers_aliases_are_still_read(self):
        for name in ("term", "q"):
            with self.subTest(parameter=name):
                with self.search_returning({"results": [], "totalhits": 0}) as search:
                    response = self.client.get(
                        reverse("lookup-wikidata"), {name: "hyde"}
                    )
                self.assertEqual(response.status_code, 200)
                search.assert_called_once_with("hyde", facet=None)

    def test_nothing_to_look_up_is_a_400_rather_than_an_empty_list(self):
        """
        The 200 with an empty list is what made a wrong parameter name
        invisible: nothing in the log, nothing in the console, no result ever.
        """
        for params in ({}, {"query": "   "}, {"querty": "hyde"}):
            with self.subTest(params=params):
                with self.search_returning({"results": [], "totalhits": 0}) as search:
                    response = self.client.get(reverse("lookup-wikidata"), params)
                self.assertEqual(response.status_code, 400)
                self.assertIn("?query=", response.json()["detail"])
                search.assert_not_called()

    def test_an_outage_answers_503_not_500(self):
        """
        Nothing is wrong with this server, and the message says so -- so the
        reader knows to try again rather than report a bug.
        """
        with self.search_returning(
            error="The Wikidata lookup is unavailable: timed out"
        ):
            response = self.client.get(reverse("lookup-wikidata"), {"query": "hyde"})
        self.assertEqual(response.status_code, 503)
        self.assertIn("unavailable", response.json()["error"])

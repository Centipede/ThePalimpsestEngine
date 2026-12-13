"""
The findings, identity and candidate endpoints.

Two things are being checked, and the second matters as much as the first:

  * the payloads, as the identity work area reads them, including the
    `?include_dossier=1` opt-in that keeps several KB per row off the wire; and
  * **which verbs are staff-gated.** The frontend branches on `isStaff` to
    decide what to even show, so a read that turns out to need staff, or a
    curation action that turns out not to, is a bug either way. Each one here is
    checked against what the old server guarded.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from vault.models import FindingContext
from vault.tests import factories


class FindingsAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        users = get_user_model().objects
        cls.reader = users.create_user(username="reader", password="x")
        cls.curator = users.create_user(username="curator", password="x", is_staff=True)

        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        cls.blocks = list(cls.section.contents.order_by("order_key"))
        cls.identity = factories.make_identity(facet=cls.facet, dossier=True)
        cls.context, cls.occurrence = factories.make_finding(
            cls.section, cls.facet, name="Mr Hyde", content=cls.blocks[0]
        )
        cls.candidate = factories.make_candidate(
            cls.identity, cls.context, probability=0.88
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.reader)

    def as_curator(self):
        client = APIClient()
        client.force_authenticate(user=self.curator)
        return client


class IdentityTests(FindingsAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # A group the identity is already linked to, in a second chapter: the
        # row's context_count and book_count count these, not the pending
        # proposals, and an identity with none has never been found anywhere.
        cls.linked, _ = factories.make_finding(
            cls.book.sections.get(path_full="main.ch2"),
            cls.facet,
            name="Edward Hyde",
            identity=cls.identity,
        )

    def test_the_list_is_rows_with_their_chip_counts(self):
        payload = self.client.get(reverse("found-identity-list")).json()
        self.assertEqual(len(payload), 1)
        row = payload[0]
        self.assertEqual(row["candidate_counts"]["compared"], 1)
        self.assertEqual(row["candidate_counts"]["basis"], "identity")
        self.assertEqual(row["context_count"], 1)
        self.assertEqual(row["book_count"], 1)
        self.assertTrue(row["has_dossier"])
        self.assertEqual(row["facet"]["machine_name_plural"], "people")

    def test_the_dossier_is_absent_unless_asked_for(self):
        """Several KB per row, and only the work area's detail pane reads it."""
        url = reverse("found-identity-detail", kwargs={"pk": self.identity.pk})
        payload = self.client.get(url).json()
        self.assertNotIn("llm_wikipedia", payload)

        payload = self.client.get(url, {"include_dossier": "1"}).json()
        self.assertIn("llm_wikipedia", payload)

    def test_articles_is_an_empty_list_rather_than_absent(self):
        """FindingArticle is deferred by decision, not missing. See compat.py."""
        url = reverse("found-identity-detail", kwargs={"pk": self.identity.pk})
        self.assertEqual(self.client.get(url).json()["articles"], [])

    def test_filtering_by_facet_accepts_a_machine_name(self):
        response = self.client.get(reverse("found-identity-list"), {"of_facet": "people"})
        self.assertEqual(len(response.json()), 1)
        response = self.client.get(reverse("found-identity-list"), {"of_facet": "places"})
        self.assertEqual(len(response.json()), 0)

    def test_filtering_by_book_finds_an_identity_linked_there(self):
        self.context.of_identity = self.identity
        self.context.save(update_fields=["of_identity"])
        response = self.client.get(
            reverse("found-identity-list"), {"book_mn": self.book.machine_name}
        )
        self.assertEqual(len(response.json()), 1)

    def test_the_filter_box_searches_the_group_names_too(self):
        """
        Broadly inclusive on purpose: a curator types what they remember seeing
        in the chapter, which may be the group's name rather than the identity's.
        """
        response = self.client.get(reverse("found-identity-list"), {"q": "hyde"})
        self.assertEqual(len(response.json()), 1)

    def test_has_candidates_narrows_to_the_review_queue(self):
        response = self.client.get(
            reverse("found-identity-list"), {"has_candidates": "1"}
        )
        self.assertEqual(len(response.json()), 1)

    def test_found_in_is_readable_by_any_authenticated_user(self):
        """It mirrors the section payload, which readers see."""
        self.context.of_identity = self.identity
        self.context.save(update_fields=["of_identity"])
        url = reverse("found-identity-found-in", kwargs={"pk": self.identity.pk})
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_match_status_is_readable_too(self):
        url = reverse("found-identity-match-status", kwargs={"pk": self.identity.pk})
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_a_limit_opts_into_the_paginated_envelope(self):
        response = self.client.get(reverse("found-identity-list"), {"limit": "1"})
        self.assertEqual(set(response.json()), {"count", "next", "previous", "results"})

    def test_an_absurd_limit_is_capped(self):
        """
        The ceiling the project default lacks. `?limit=100000` on this list is a
        request to serialize every identity in the corpus.
        """
        from vault.pagination import OptInLimitOffsetPagination

        self.assertEqual(OptInLimitOffsetPagination.max_limit, 500)


class ContextTests(FindingsAPITestCase):
    def test_creating_a_group_needs_staff(self):
        url = reverse("finding-context-list")
        body = {
            "name_probably": "Edward Hyde",
            "of_facet": self.facet.pk,
            "in_section": self.section.pk,
        }
        self.assertEqual(self.client.post(url, body, format="json").status_code, 403)
        response = self.as_curator().post(url, body, format="json")
        self.assertEqual(response.status_code, 201)

    def test_a_created_group_is_stamped_from_its_section(self):
        """
        The denormalized columns come from the resolved section, never from the
        caller, so they cannot disagree with the FKs.
        """
        response = self.as_curator().post(
            reverse("finding-context-list"),
            {
                "name_probably": "Edward Hyde",
                "of_facet": self.facet.pk,
                "in_section": self.section.pk,
                "in_book_mn": "a-lie",
            },
            format="json",
        )
        created = FindingContext.objects.get(pk=response.json()["id"])
        self.assertEqual(created.in_book_mn, self.book.machine_name)
        self.assertEqual(str(created.in_section_pf), "main.ch1")

    def test_merging_needs_staff(self):
        other, _ = factories.make_finding(
            self.section, self.facet, name="Mr H", content=self.blocks[1]
        )
        url = reverse("finding-context-merge", kwargs={"pk": self.context.pk})
        body = {"source_context_ids": [other.pk]}

        self.assertEqual(self.client.post(url, body, format="json").status_code, 403)
        self.assertEqual(
            self.as_curator().post(url, body, format="json").status_code, 200
        )

    def test_a_refused_merge_answers_400_with_the_reason(self):
        other_identity = factories.make_identity(name="Henry Jekyll", qid="Q999")
        self.context.of_identity = self.identity
        self.context.save(update_fields=["of_identity"])
        conflicting, _ = factories.make_finding(
            self.section,
            self.facet,
            name="Jekyll",
            identity=other_identity,
            content=self.blocks[1],
        )

        response = self.as_curator().post(
            reverse("finding-context-merge", kwargs={"pk": self.context.pk}),
            {"source_context_ids": [conflicting.pk]},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json())

    def test_linking_an_identity_fetches_its_name_from_wikidata(self):
        url = reverse(
            "finding-context-link-identity", kwargs={"pk": self.context.pk}
        )
        with mock.patch(
            "vault.tools.wikidata.english_label", return_value="Edward Hyde"
        ), mock.patch(
            "vault.tools.wikidata.wikipedia_link",
            return_value={"title": "Edward Hyde", "url": "https://en.wikipedia.org/x"},
        ):
            response = self.client.post(url, {"wikidata_id": "Q7259"}, format="json")

        self.assertEqual(response.status_code, 200)
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity.name, "Edward Hyde")
        self.assertEqual(self.context.of_identity.of_facet_id, self.facet.pk)

    def test_a_wikidata_outage_does_not_cost_the_reader_the_link(self):
        """
        The identity is created and linked with its QID standing in for the
        name. retry_wikipedia_link is the second chance.
        """
        url = reverse(
            "finding-context-link-identity", kwargs={"pk": self.context.pk}
        )
        with mock.patch(
            "vault.tools.wikidata.english_label", return_value=None
        ), mock.patch("vault.tools.wikidata.wikipedia_link", return_value=None):
            response = self.client.post(url, {"wikidata_id": "Q7259"}, format="json")

        self.assertEqual(response.status_code, 200)
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity.name, "Q7259")
        self.assertIsNone(self.context.of_identity.wikipedia_url)

    def test_linking_without_a_qid_is_refused(self):
        response = self.client.post(
            reverse("finding-context-link-identity", kwargs={"pk": self.context.pk}),
            {},
            format="json",
        )
        self.assertEqual(response.status_code, 400)

    def test_unlinking_leaves_the_group_standing(self):
        self.context.of_identity = self.identity
        self.context.save(update_fields=["of_identity"])
        response = self.client.post(
            reverse("finding-context-unlink-identity", kwargs={"pk": self.context.pk}),
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.context.refresh_from_db()
        self.assertIsNone(self.context.of_identity_id)
        self.assertTrue(FindingContext.objects.filter(pk=self.context.pk).exists())


class OccurrenceTests(FindingsAPITestCase):
    def test_reading_a_mention_needs_no_staff(self):
        url = reverse("finding-occurrence-detail", kwargs={"pk": self.occurrence.pk})
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_editing_a_mention_needs_staff(self):
        url = reverse("finding-occurrence-detail", kwargs={"pk": self.occurrence.pk})
        body = {"description": "Named again."}
        self.assertEqual(self.client.patch(url, body, format="json").status_code, 403)
        self.assertEqual(
            self.as_curator().patch(url, body, format="json").status_code, 200
        )

    def test_a_mention_cannot_be_created_through_the_collection(self):
        """
        The serializer is read-shaped -- it exposes in_block_pi but not the FK --
        so a POST through it would make a row with no block pointer.
        """
        response = self.as_curator().post(
            reverse("finding-occurrence-list"), {"name": "Nobody"}, format="json"
        )
        self.assertEqual(response.status_code, 405)

    def test_create_manual_records_a_finding_the_run_missed(self):
        block = self.blocks[1]
        response = self.as_curator().post(
            reverse("finding-occurrence-create-manual"),
            {
                "book_mn": self.book.machine_name,
                "section_pf": "main.ch1",
                "block_pi": block.path_id,
                "facet": "person",
                "quote": block.content_text[:40],
                "name": "Edward Hyde",
                "new_context": {"name_probably": "Edward Hyde"},
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertTrue(payload["quote_located"])
        self.assertTrue(payload["context_created"])
        self.assertEqual(payload["occurrence"]["scope"], "content")

    def test_the_nested_route_creates_the_same_thing_by_path(self):
        """
        The reader's "I found one here" button, which posts from a paragraph it
        already knows the path of -- and names the keys the way the occurrence
        serializer does.
        """
        block = self.blocks[1]
        url = reverse(
            "content-finding-occurrence",
            kwargs={
                "bookmn": self.book.machine_name,
                "secpf": "main.ch1",
                "blockpi": block.path_id,
            },
        )
        response = self.as_curator().post(
            url,
            {
                "of_facet": "person",
                "quote": block.content_text[:30],
                "name": "Edward Hyde",
                "of_context": self.context.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(
            response.json()["occurrence"]["of_context"], self.context.pk
        )

    def test_the_nested_route_needs_staff(self):
        url = reverse(
            "content-finding-occurrence",
            kwargs={
                "bookmn": self.book.machine_name,
                "secpf": "main.ch1",
                "blockpi": self.blocks[0].path_id,
            },
        )
        self.assertEqual(self.client.post(url, {}, format="json").status_code, 403)


class CandidateTests(FindingsAPITestCase):
    def test_the_list_defaults_to_the_review_queue(self):
        payload = self.client.get(reverse("finding-candidate-list")).json()
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["verdict"], "pending")

    def test_a_list_row_carries_its_navigation_target(self):
        row = self.client.get(reverse("finding-candidate-list")).json()[0]
        self.assertEqual(row["in_book"]["machine_name"], self.book.machine_name)
        self.assertEqual(row["in_section"]["path_coded"], "Chapter 1")
        self.assertEqual(row["occurrence_count"], 1)

    def test_a_list_row_carries_only_a_preview_of_the_reasoning(self):
        """The full text and the evidence are the detail view's payload."""
        row = self.client.get(reverse("finding-candidate-list")).json()[0]
        self.assertIn("reasoning_preview", row)
        self.assertNotIn("reasoning", row)
        self.assertNotIn("evidence", row)

    def test_the_detail_nests_the_group_with_its_quotes(self):
        url = reverse("finding-candidate-detail", kwargs={"pk": self.candidate.pk})
        payload = self.client.get(url).json()
        self.assertEqual(len(payload["of_context"]["occurrences"]), 1)
        self.assertIn("reasoning", payload)

    def test_reading_the_queue_needs_no_staff(self):
        """The section chip needs the same counts."""
        self.assertEqual(
            self.client.get(reverse("finding-candidate-list")).status_code, 200
        )

    def test_deciding_needs_staff(self):
        url = reverse("finding-candidate-accept", kwargs={"pk": self.candidate.pk})
        self.assertEqual(self.client.post(url, format="json").status_code, 403)
        self.assertEqual(self.as_curator().post(url, format="json").status_code, 200)

    def test_accepting_links_the_group(self):
        self.as_curator().post(
            reverse("finding-candidate-accept", kwargs={"pk": self.candidate.pk}),
            format="json",
        )
        self.context.refresh_from_db()
        self.assertEqual(self.context.of_identity_id, self.identity.pk)

    def test_bulk_decide_reports_what_did_not_go_through(self):
        other = factories.make_identity(name="Henry Jekyll", qid="Q999")
        self.context.of_identity = other
        self.context.save(update_fields=["of_identity"])

        response = self.as_curator().post(
            reverse("finding-candidate-bulk-decide"),
            {"candidate_ids": [self.candidate.pk], "verdict": "accepted"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["decided_ids"], [])
        self.assertIn(str(self.candidate.pk), {str(k) for k in response.json()["failed"]})

    def test_the_queue_costs_a_bounded_number_of_queries(self):
        """
        A page of forty proposals, each with a section whose coded path is an
        ltree walk, is the shape this guards against.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        counts = []
        for extra in (0, 5):
            for index in range(extra):
                group, _ = factories.make_finding(
                    self.section, self.facet, name=f"Another {index}"
                )
                factories.make_candidate(self.identity, group, probability=0.5)
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(reverse("finding-candidate-list"))
            self.assertEqual(response.status_code, 200)
            counts.append(len(captured))

        self.assertEqual(counts[0], counts[1], f"query count grew with the page: {counts}")


class FacetTests(FindingsAPITestCase):
    def test_the_facet_list_carries_its_applications(self):
        factories.make_facet_application(self.facet, book=self.book)
        payload = self.client.get(reverse("facet-query-list")).json()
        self.assertEqual(len(payload[0]["facet_applications"]), 1)

    def test_the_counts_are_opt_in(self):
        """Two counting queries per facet, which the list must not pay."""
        url = reverse("facet-query-detail", kwargs={"pk": self.facet.pk})
        self.assertNotIn("occurrences_count", self.client.get(url).json())

        payload = self.client.get(url, {"stats": "1"}).json()
        self.assertEqual(payload["occurrences_count"], 1)
        self.assertEqual(payload["contexts_count"], 1)

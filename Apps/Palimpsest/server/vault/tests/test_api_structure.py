"""
The structure endpoints: the table of contents, the sections, the section being
read.

**The query counts in here are the point of the module.** Every other property
these endpoints have is visible in a payload diff; the number of queries is not,
and it is the one that degrades silently. A transcription of these views without
its prefetches returns exactly the right JSON and makes a real book's table of
contents unusable, so each count is asserted rather than described.

The counts are exact numbers because an inequality does not catch the regression
this guards: going from a constant to one-per-section still satisfies "fewer
than fifty". If one of these numbers has to change, the question to answer first
is whether it grew with the size of the fixture.
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from vault.models import ContentInfoRecord
from vault.tests import factories


class StructureAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=3)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def structure_url(self):
        return reverse("book-structure", kwargs={"bookmn": self.book.machine_name})

    def section_url(self, path_full=None):
        return reverse(
            "book-section",
            kwargs={
                "bookmn": self.book.machine_name,
                "secpf": path_full or str(self.section.path_full),
            },
        )


class StructureTests(StructureAPITestCase):
    def test_the_payload_is_book_plus_flows(self):
        payload = self.client.get(self.structure_url()).json()
        self.assertEqual(set(payload), {"book", "flows"})
        self.assertEqual(payload["flows"][0]["name"], "main")

    def test_no_tree_depth_means_no_tree(self):
        """
        null, not an empty object: the frontend asks for a depth when it wants
        one, and Study Home asks for none.
        """
        payload = self.client.get(self.structure_url()).json()
        self.assertIsNone(payload["flows"][0]["tree"])

    def test_the_tree_nests_to_the_requested_depth(self):
        payload = self.client.get(self.structure_url(), {"tree_depth": "5"}).json()
        tree = payload["flows"][0]["tree"]
        self.assertEqual(tree["path_full"], "main")
        self.assertEqual(len(tree["subsections"]), 3)

    def test_the_depth_runs_out_as_null_not_as_an_empty_list(self):
        """
        `Section.subsections` is `Section[] | null`, and null is how the
        frontend knows the depth ran out rather than that the section is a leaf.
        """
        payload = self.client.get(self.structure_url(), {"tree_depth": "1"}).json()
        tree = payload["flows"][0]["tree"]
        self.assertEqual(len(tree["subsections"]), 3)
        self.assertIsNone(tree["subsections"][0]["subsections"])

    def test_the_subsections_are_in_reading_order(self):
        payload = self.client.get(self.structure_url(), {"tree_depth": "5"}).json()
        titles = [s["title_text"] for s in payload["flows"][0]["tree"]["subsections"]]
        self.assertEqual(titles, ["Chapter 1", "Chapter 2", "Chapter 3"])

    def test_main_comes_first_among_the_flows(self):
        from vault.models import LSFlow

        LSFlow.objects.create(of_book=self.book, name="appendix", properties={})
        payload = self.client.get(self.structure_url()).json()
        self.assertEqual([f["name"] for f in payload["flows"]], ["main", "appendix"])

    def test_a_book_with_no_main_flow_says_so(self):
        """
        Rather than serving {flows: []}, which the frontend reads as a book with
        no chapters.
        """
        self.book.flows.filter(name="main").delete()
        response = self.client.get(self.structure_url())
        self.assertEqual(response.status_code, 500)
        self.assertIn("main", response.json()["detail"])

    def test_pageinfo_gives_each_section_its_first_and_last_page(self):
        payload = self.client.get(
            self.structure_url(), {"tree_depth": "5", "pageinfo": "1"}
        ).json()
        chapter = payload["flows"][0]["tree"]["subsections"][0]
        self.assertEqual(chapter["pageinfo"]["first_page"]["page_name"], "1")
        self.assertEqual(chapter["pageinfo"]["last_page"]["page_name"], "2")

    def test_path_coded_gives_each_section_the_authors_numbering(self):
        payload = self.client.get(
            self.structure_url(), {"tree_depth": "5", "path_coded": "1"}
        ).json()
        chapter = payload["flows"][0]["tree"]["subsections"][0]
        self.assertEqual(chapter["path_coded"], "Chapter 1")

    def test_pm_gives_each_section_its_manifest(self):
        payload = self.client.get(
            self.structure_url(), {"tree_depth": "5", "pm": "1"}
        ).json()
        chapter = payload["flows"][0]["tree"]["subsections"][0]
        self.assertIn("processing_manifest", chapter["info"])


class StructureQueryCountTests(StructureAPITestCase):
    """
    The gate. `?tree_depth=5&pageinfo=1&pm=1` is what the table of contents
    actually sends.
    """

    def test_the_full_toc_costs_a_bounded_number_of_queries(self):
        with self.assertNumQueries(13):
            response = self.client.get(
                self.structure_url(),
                {"tree_depth": "5", "pageinfo": "1", "pm": "1", "path_coded": "1"},
            )
        self.assertEqual(response.status_code, 200)

    def test_a_bigger_book_costs_the_same(self):
        """
        The property the exact number above is standing in for. A book with
        three times the chapters must cost the same, or the count is per section
        and the next real book is a wait.
        """
        big = factories.make_book(machine_name="big-book", abbrev="BB", sections=9)
        url = reverse("book-structure", kwargs={"bookmn": big.machine_name})

        with self.assertNumQueries(13):
            response = self.client.get(
                url, {"tree_depth": "5", "pageinfo": "1", "pm": "1", "path_coded": "1"}
            )
        self.assertEqual(len(response.json()["flows"][0]["tree"]["subsections"]), 9)


class SectionTests(StructureAPITestCase):
    def test_the_payload_is_section_segments_contents(self):
        payload = self.client.get(self.section_url()).json()
        self.assertEqual(set(payload), {"section", "segments", "contents"})
        self.assertEqual(len(payload["contents"]), 2)

    def test_an_unknown_section_is_a_404(self):
        self.assertEqual(self.client.get(self.section_url("main.nowhere")).status_code, 404)

    def test_the_optional_parts_are_null_when_not_requested(self):
        section = self.client.get(self.section_url()).json()["section"]
        for key in ("findings", "essentials", "pageinfo", "ancestors"):
            with self.subTest(key=key):
                self.assertIsNone(section[key])

    def test_ancestors_are_root_to_self_inclusive(self):
        """Which is what a breadcrumb wants: the section itself is the last crumb."""
        section = self.client.get(self.section_url(), {"ancestors": "1"}).json()["section"]
        self.assertEqual(
            [a["path_full"] for a in section["ancestors"]], ["main", "main.ch1"]
        )

    def test_section_findings_come_in_the_four_buckets(self):
        factories.make_finding(self.section, self.facet, name="Mr Hyde")
        section = self.client.get(
            self.section_url(), {"sec_info": "findings"}
        ).json()["section"]
        self.assertEqual(
            set(section["findings"]),
            {"contexts", "section_one", "section_few", "section_many"},
        )
        self.assertEqual(len(section["findings"]["contexts"]["people"]), 1)

    def test_a_grouped_finding_carries_its_chip_counts(self):
        context, _ = factories.make_finding(self.section, self.facet)
        identity = factories.make_identity(facet=self.facet)
        factories.make_candidate(identity, context, probability=0.8)

        section = self.client.get(
            self.section_url(), {"sec_info": "findings"}
        ).json()["section"]
        chip = section["findings"]["contexts"]["people"][0]["candidate_counts"]
        self.assertEqual(chip["compared"], 1)

    def test_the_chip_is_null_when_findings_were_not_asked_for(self):
        """Costing nothing is the point: every curation response skips it."""
        factories.make_finding(self.section, self.facet)
        payload = self.client.get(self.section_url()).json()
        self.assertIsNone(payload["section"]["findings"])

    def test_block_emphases_are_served_because_the_reader_renders_them(self):
        """
        The migration plan expected the content info records to serve manifests
        only. ContentBlockView.vue genuinely draws `block.info.emphases` as
        highlights over the paragraph, and SectionDetailView asks for them by
        name -- so EMPHASIS is read as well as PROCESSING_MANIFEST.
        """
        block = self.section.contents.order_by("order_key").first()
        ContentInfoRecord.objects.create(
            of_content=block,
            of_content_pi=block.path_id,
            in_section_pf=str(self.section.path_full),
            in_book_mn=self.book.machine_name,
            kind=ContentInfoRecord.Kind.EMPHASIS,
            content_js={"color": "amber", "fragment": "a quiet harbour"},
        )

        contents = self.client.get(
            self.section_url(), {"cont_info": "emphasis"}
        ).json()["contents"]
        self.assertEqual(
            contents[0]["info"]["emphases"],
            [{"color": "amber", "fragment": "a quiet harbour"}],
        )

    def test_a_half_written_emphasis_is_skipped(self):
        """A fragment with no colour would highlight nothing, or colour nothing."""
        block = self.section.contents.order_by("order_key").first()
        ContentInfoRecord.objects.create(
            of_content=block,
            of_content_pi=block.path_id,
            in_section_pf=str(self.section.path_full),
            in_book_mn=self.book.machine_name,
            kind=ContentInfoRecord.Kind.EMPHASIS,
            content_js={"fragment": "a quiet harbour"},
        )
        contents = self.client.get(
            self.section_url(), {"cont_info": "emphasis"}
        ).json()["contents"]
        self.assertEqual(contents[0]["info"]["emphases"], [])

    def test_block_essentials_are_served_when_asked_for(self):
        payload = self.client.get(
            self.section_url(), {"cont_info": "essentials"}
        ).json()
        self.assertIn("essentials", payload["contents"][0])
        self.assertIsNotNone(payload["contents"][0]["essentials"])

    def test_the_root_segments_come_with_the_section(self):
        payload = self.client.get(self.section_url()).json()
        self.assertEqual(len(payload["segments"]), 1)
        self.assertTrue(payload["segments"][0]["is_root"])


class SectionQueryCountTests(StructureAPITestCase):
    """
    The second gate: the full section payload, as SectionDetailView sends it.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        for block in cls.section.contents.all():
            context, _ = factories.make_finding(
                cls.section, cls.facet, name=f"Someone in {block.path_id}", content=block
            )
            factories.make_digest(cls.section)

    def test_the_full_section_payload_costs_a_bounded_number_of_queries(self):
        with self.assertNumQueries(26):
            response = self.client.get(
                self.section_url(),
                {
                    "sec_info": "essentials,findings,pm",
                    "cont_info": "essentials,findings,emphasis,pm",
                    "path_coded": "1",
                    "pageinfo": "1",
                    "ancestors": "1",
                },
            )
        self.assertEqual(response.status_code, 200)

    def test_more_paragraphs_in_the_chapter_cost_the_same(self):
        """
        Compared rather than counted, because this is the assertion the exact
        numbers above are only a proxy for: whatever the constant is, it must
        not move when the chapter gets longer.
        """
        from django.test.utils import CaptureQueriesContext
        from django.db import connection

        params = {
            "sec_info": "essentials,findings,pm",
            "cont_info": "essentials,findings,emphasis,pm",
            "path_coded": "1",
            "pageinfo": "1",
            "ancestors": "1",
        }

        counts = []
        for paragraphs in (2, 6):
            book = factories.make_book(
                machine_name=f"len-{paragraphs}",
                abbrev=f"L{paragraphs}",
                sections=1,
                paragraphs_per_section=paragraphs,
            )
            url = reverse(
                "book-section",
                kwargs={"bookmn": book.machine_name, "secpf": "main.ch1"},
            )
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(url, params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(response.json()["contents"]), paragraphs)
            counts.append(len(captured))

        self.assertEqual(counts[0], counts[1], f"query count grew with the chapter: {counts}")

    def test_more_findings_in_the_chapter_cost_the_same(self):
        """
        The chip counts and the nested occurrences are the two that would
        otherwise be one query per grouped finding.
        """
        for index in range(6):
            factories.make_finding(
                self.section, self.facet, name=f"Extra {index}"
            )

        with self.assertNumQueries(26):
            response = self.client.get(
                self.section_url(),
                {
                    "sec_info": "essentials,findings,pm",
                    "cont_info": "essentials,findings,emphasis,pm",
                    "path_coded": "1",
                    "pageinfo": "1",
                    "ancestors": "1",
                },
            )
        self.assertEqual(response.status_code, 200)


class SectionBatchTests(StructureAPITestCase):
    def url(self):
        return reverse("book-sections", kwargs={"bookmn": self.book.machine_name})

    def test_several_sections_by_path(self):
        response = self.client.get(self.url(), {"paths": "main.ch1,main.ch2"})
        self.assertEqual(
            sorted(s["path_full"] for s in response.json()),
            ["main.ch1", "main.ch2"],
        )

    def test_post_takes_the_same_paths_in_a_body(self):
        """
        Because a reader deep in a long book can ask for more paths than fit in
        a URL.
        """
        response = self.client.post(
            self.url(), {"paths": ["main.ch1"], "code": True}, format="json"
        )
        self.assertEqual(response.json()[0]["path_coded"], "Chapter 1")

    def test_paths_that_are_not_a_list_are_refused(self):
        response = self.client.post(self.url(), {"paths": "main.ch1"}, format="json")
        self.assertEqual(response.status_code, 400)

    def test_real_content_adds_the_first_and_last_paragraph(self):
        response = self.client.get(
            self.url(), {"paths": "main.ch1", "real_content": "1"}
        )
        payload = response.json()[0]
        self.assertEqual(payload["first_real_content"]["path_id"], "0.p")
        self.assertEqual(payload["first_page"], 1)


class SurroundingContentTests(StructureAPITestCase):
    def url(self):
        return reverse(
            "section-surrounding-content",
            kwargs={
                "bookmn": self.book.machine_name,
                "secpf": str(self.section.path_full),
            },
        )

    def test_blocks_by_index(self):
        response = self.client.get(self.url(), {"indices": "0,1"})
        self.assertEqual([item["index"] for item in response.json()], [0, 1])
        self.assertEqual(response.json()[0]["content"]["path_id"], "0.p")

    def test_an_index_outside_the_section_is_null_rather_than_dropped(self):
        """
        So the caller can tell "there is nothing there" from "the server skipped
        it" -- which is what SurroundingContentItem types.
        """
        response = self.client.get(self.url(), {"indices": "-1,0,99"})
        payload = response.json()
        self.assertEqual([item["index"] for item in payload], [-1, 0, 99])
        self.assertIsNone(payload[0]["content"])
        self.assertIsNone(payload[2]["content"])

    def test_a_window_around_a_path_id(self):
        response = self.client.get(self.url(), {"path_id": "1.p", "before": "1", "after": "1"})
        self.assertEqual([item["index"] for item in response.json()], [0, 1, 2])

    def test_an_unknown_path_id_is_refused_by_name(self):
        response = self.client.get(self.url(), {"path_id": "99.p"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("path_id", response.json()["error"])

    def test_non_integer_indices_are_refused(self):
        response = self.client.get(self.url(), {"indices": "one,two"})
        self.assertEqual(response.status_code, 400)


class SectionInfoTests(StructureAPITestCase):
    def url(self):
        return reverse(
            "section-info",
            kwargs={
                "bookmn": self.book.machine_name,
                "secpf": str(self.section.path_full),
            },
        )

    def test_the_payload_is_essentials_plus_findings(self):
        response = self.client.get(self.url())
        self.assertEqual(set(response.json()), {"essentials", "findings"})

    def test_the_digest_comes_in_its_detail_form(self):
        """
        The `own_*` fields, which the structure payloads deliberately leave out:
        a second copy of every summary would double their size.
        """
        factories.make_digest(self.section, own=True)
        payload = self.client.get(self.url()).json()
        self.assertIn("own_llm_summary", payload["essentials"]["digest"])

    def test_the_structure_payload_leaves_the_own_fields_out(self):
        factories.make_digest(self.section, own=True)
        payload = self.client.get(
            self.section_url(), {"sec_info": "essentials"}
        ).json()
        self.assertNotIn(
            "own_llm_summary", payload["section"]["essentials"]["digest"]
        )

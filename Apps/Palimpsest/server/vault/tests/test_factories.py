"""
Tests for the dummy-data builders, and through them for the model chain.

These are not tests of the factories for their own sake. The builders wire
LSContent -> TSBlockElement -> TSContentArea -> Page by hand, because that is how
`pageinfo` resolves, and every assertion below is really about one of the derived
accessors that chain exists to serve. If `first_page()` returns None, either the
accessor is wrong or the fixture is -- and both matter, because the endpoint
tests in PR 2 are built on this fixture.

TransactionTestCase is not needed; a plain TestCase is, because unlike
test_trees.py every one of these touches the database.
"""

from django.test import TestCase

from vault.models import (
    FindingOccurrence,
    LSSection,
    SectionInfoRecord,
    derive_finding_scope,
)
from vault.tests import factories


class BookChainTests(TestCase):
    """The paper/logic chain, which is the fixture's reason for existing."""

    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2, paragraphs_per_section=2)

    def test_the_book_has_a_root_and_two_chapters(self):
        self.assertEqual(self.book.sections.count(), 3)
        roots = self.book.sections.filter(path_full="main")
        self.assertEqual(roots.count(), 1)

    def test_a_chapter_knows_which_pages_it_is_printed_on(self):
        """
        The whole point of carrying Page, TSContentArea and TSBlockElement over.
        Four content blocks across two chapters, one page each, numbered from 1.
        """
        chapter1 = self.book.sections.get(path_id="ch1")
        chapter2 = self.book.sections.get(path_id="ch2")

        self.assertEqual(chapter1.first_page().page_number, 1)
        self.assertEqual(chapter1.last_page().page_number, 2)
        self.assertEqual(chapter2.first_page().page_number, 3)
        self.assertEqual(chapter2.last_page().page_number, 4)

    def test_a_content_block_resolves_to_its_page_in_one_hop(self):
        content = self.book.sections.get(path_id="ch1").contents.first()
        self.assertEqual(content.first_real_block.on_page(), content.first_page())

    def test_the_tree_walks_both_ways(self):
        """django_ltree's own accessors, over the fixture's two levels."""
        root = self.book.sections.get(path_full="main")
        chapter = self.book.sections.get(path_id="ch1")

        self.assertEqual(chapter.parent().pk, root.pk)
        self.assertEqual(
            sorted(s.path_id for s in root.children()), ["ch1", "ch2"]
        )

    def test_subsections_come_back_in_reading_order(self):
        root = self.book.sections.get(path_full="main")
        self.assertEqual(
            [s.path_id for s in root.subsections_ordered()], ["ch1", "ch2"]
        )

    def test_contents_come_back_in_reading_order(self):
        chapter = self.book.sections.get(path_id="ch1")
        self.assertEqual(
            [c.path_id for c in chapter.contents_ordered()], ["0.p", "1.p"]
        )

    def test_a_chapters_coded_path_is_the_authors_own_numbering(self):
        """
        `full_path_coded` walks ancestors, prefers number_code over path_id, and
        **drops the first ancestor** -- which is the flow root, and is not part
        of anybody's chapter numbering. So `main.ch1` is 'Chapter 1', not
        'main.Chapter 1'.

        tools/paths.py will have to reproduce that exactly in PR 2, including the
        dropped root, or the same section gets one label in a search hit and
        another in a candidate row.
        """
        chapter = self.book.sections.get(path_id="ch1")
        self.assertEqual(chapter.full_path_coded(), "Chapter 1")
        self.assertEqual(
            self.book.sections.get(path_id="ch2").full_path_coded(), "Chapter 2"
        )

    def test_the_sections_root_segment_is_the_one_nobody_owns(self):
        content = self.book.sections.get(path_id="ch1").contents.first()
        segment = content.get_shared_root_segment()

        self.assertIsNotNone(segment)
        self.assertIsNone(segment.owned_by)
        self.assertTrue(segment.is_root)
        self.assertEqual(segment.covers_content.count(), 2)


class ManifestTests(TestCase):
    """
    The one convention the gather pipeline turns on: a name in `completed` means
    the work is done, and removing it is how you ask for it again.
    """

    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=1, paragraphs_per_section=1)
        cls.section = cls.book.sections.get(path_id="ch1")

    def test_a_fresh_manifest_claims_nothing(self):
        record = self.section.get_processing_manifest_record()

        self.assertIsNotNone(record)
        self.assertEqual(record.kind, SectionInfoRecord.Kind.PROCESSING_MANIFEST)

        manifest = SectionInfoRecord.ProcessingManifest.model_validate(
            record.content_js
        )
        self.assertEqual(manifest.completed.facets, [])
        self.assertEqual(manifest.completed.essentials, [])
        self.assertEqual(manifest.log, [])

    def test_a_manifest_validates_from_an_empty_dict(self):
        """
        The defaults are not decoration. Production holds manifests written
        before fields were added, and `content_js` defaults to {} -- so a
        manifest that cannot be read from {} means the pipeline falls through to
        an unvalidated save.
        """
        manifest = SectionInfoRecord.ProcessingManifest.model_validate({})
        self.assertEqual(manifest.completed.facets, [])

    def test_names_in_completed_survive_a_round_trip(self):
        record = factories.make_manifest(
            self.section, facets=["people"], essentials=["digest", "absorbed"]
        )
        manifest = SectionInfoRecord.ProcessingManifest.model_validate(
            record.content_js
        )
        self.assertEqual(manifest.completed.facets, ["people"])
        self.assertEqual(manifest.completed.essentials, ["digest", "absorbed"])


class DigestTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=1, paragraphs_per_section=1)
        cls.section = cls.book.sections.get(path_id="ch1")

    def test_an_unabsorbed_digest_describes_the_section_alone(self):
        digest = factories.make_digest(self.section)
        self.assertIsNone(digest.absorbed_at)
        self.assertIsNone(digest.own_caption)

    def test_an_absorbed_digest_keeps_what_the_section_itself_established(self):
        """
        Both halves meaningful at once is the only state in which `own_*` means
        anything, and `absorbed_at` is what tells a reader which they have.
        """
        digest = factories.make_digest(self.section, absorbed=True)
        self.assertIsNotNone(digest.absorbed_at)
        self.assertEqual(digest.own_caption, digest.caption)
        self.assertEqual(digest.own_llm_summary, digest.llm_summary)

    def test_an_outline_validates_against_its_pydantic_shape(self):
        outline = factories.make_outline(self.section)
        segments = outline.get_segments_obj()

        self.assertEqual(len(segments.paragraph_segments), 1)
        self.assertEqual(segments.paragraph_segments[0].ranges, ["0-1"])


class FindingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(sections=1, paragraphs_per_section=2)
        cls.section = cls.book.sections.get(path_id="ch1")

    def test_an_occurrence_in_a_block_is_content_scope(self):
        _, occurrence = factories.make_finding(self.section, self.facet)

        self.assertEqual(occurrence.scope, FindingOccurrence.Scope.CONTENT)
        self.assertIsNotNone(occurrence.in_block)
        self.assertIsNotNone(occurrence.on_page)
        self.assertEqual(occurrence.in_block_pi, occurrence.in_block.path_id)

    def test_derive_scope_agrees_with_what_the_factory_built(self):
        _, occurrence = factories.make_finding(self.section, self.facet)
        self.assertEqual(
            derive_finding_scope(in_block=occurrence.in_block), occurrence.scope
        )
        self.assertEqual(
            derive_finding_scope(), FindingOccurrence.Scope.SECTION
        )

    def test_an_identity_reaches_its_occurrences_through_its_contexts(self):
        identity = factories.make_identity(facet=self.facet, dossier=True)
        _, occurrence = factories.make_finding(
            self.section, self.facet, identity=identity
        )

        self.assertEqual(
            [o.pk for o in identity.linked_occurrences()], [occurrence.pk]
        )
        self.assertIn("Edward Hyde", identity.dossier_text())

    def test_an_identity_without_a_dossier_says_so_with_none(self):
        """None rather than '', so "no dossier" and "an empty one" differ."""
        identity = factories.make_identity(facet=self.facet, qid="Q999")
        self.assertIsNone(identity.dossier_text())

    def test_one_identity_cannot_be_proposed_twice_for_one_context(self):
        from django.db import IntegrityError, transaction

        identity = factories.make_identity(facet=self.facet)
        context, _ = factories.make_finding(self.section, self.facet)
        factories.make_candidate(identity, context, probability=0.8)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                factories.make_candidate(identity, context)

    def test_compared_candidates_sort_above_merely_triaged_ones(self):
        """
        What nulls_last is for: a candidate with no probability yet must not
        float to the top of the work area.
        """
        identity = factories.make_identity(facet=self.facet)
        other = factories.make_identity(facet=self.facet, qid="Q222", name="A. Other")

        first = factories.make_finding(self.section, self.facet)[0]
        second = factories.make_finding(
            self.section, self.facet, name="Someone Else",
            content=self.section.contents.last(),
        )[0]

        triaged = factories.make_candidate(identity, second, triage_probability=0.9)
        compared = factories.make_candidate(other, first, probability=0.4)

        from vault.models import FindingCandidate

        self.assertEqual(
            [c.pk for c in FindingCandidate.objects.all()],
            [compared.pk, triaged.pk],
        )


class SearchBlockTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=1, paragraphs_per_section=2)
        cls.section = cls.book.sections.get(path_id="ch1")

    def test_a_search_block_records_every_content_id_it_spans(self):
        block = factories.make_search_block(self.section)
        contents = list(self.section.contents.order_by("order_key"))

        self.assertEqual(block.used_contents, [c.id for c in contents])
        self.assertEqual(block.first_included, contents[0])
        self.assertEqual(block.last_included, contents[-1])
        self.assertEqual(block.language, "en")

    def test_the_vector_column_accepts_a_768_dimension_embedding(self):
        """
        Cheap, and it is the one field whose type cannot be checked by reading:
        pgvector has to be installed, the extension created, and the dimension
        has to match or Postgres refuses the row.
        """
        block = factories.make_search_block(self.section)
        block.search_mpnet_v2 = [0.0] * 768
        block.save(update_fields=["search_mpnet_v2"])

        block.refresh_from_db()
        self.assertEqual(len(block.search_mpnet_v2), 768)


class LibraryTests(TestCase):
    """The whole fixture `make_dummy_library` builds."""

    @classmethod
    def setUpTestData(cls):
        cls.made = factories.make_library(books=2)

    def test_it_builds_two_books_on_a_shared_topic(self):
        self.assertEqual(len(self.made["books"]), 2)
        for book in self.made["books"]:
            self.assertEqual(
                [t.name for t in book.topics.all()], ["Maritime History"]
            )

    def test_the_facet_cascades_from_the_book_to_each_of_its_sections(self):
        from vault.models import cascade_facets_for_book

        for book in self.made["books"]:
            application = cascade_facets_for_book(book, self.made["facet"])
            self.assertIsNotNone(application)
            self.assertEqual(application.book_id, book.pk)

    def test_a_topic_level_application_is_the_fallback_and_not_the_winner(self):
        """
        The cascade's one rule. Both levels present, and the book's wins.
        """
        from vault.models import cascade_facets_for_book

        book = self.made["books"][0]
        topic = book.topics.first()
        factories.make_facet_application(self.made["facet"], topic=topic)

        application = cascade_facets_for_book(book, self.made["facet"])
        self.assertEqual(application.book_id, book.pk)
        self.assertIsNone(application.topic_id)

    def test_the_bulk_cascade_agrees_with_the_single_one(self):
        """
        Two implementations of one rule, which is the risk. The bulk form reads
        prefetched data in Python; they must not be able to disagree.
        """
        from vault.models import (
            FacetQuery,
            cascade_facets_for_book,
            cascade_facets_for_book_bulk,
            load_topic_facet_applications,
        )

        facets = list(FacetQuery.objects.order_by("order_key"))
        topic_applications = load_topic_facet_applications()

        for book in self.made["books"]:
            bulk = cascade_facets_for_book_bulk(book, facets, topic_applications)
            one_by_one = [
                cascade_facets_for_book(book, facet)
                for facet in facets
                if cascade_facets_for_book(book, facet)
                and not cascade_facets_for_book(book, facet).disable
            ]
            self.assertEqual([a.pk for a in bulk], [a.pk for a in one_by_one])

    def test_the_second_books_findings_are_unidentified_and_have_candidates(self):
        """
        Deliberate asymmetry in the fixture: book one is done, book two is the
        work. Without it the candidate work area has nothing to render.
        """
        from vault.models import FindingCandidate, FindingContext

        first, second = self.made["books"]

        identified = FindingContext.objects.filter(in_book_mn=first.machine_name)
        self.assertTrue(identified.exists())
        self.assertTrue(all(c.of_identity_id for c in identified))

        pending = FindingContext.objects.filter(in_book_mn=second.machine_name)
        self.assertTrue(pending.exists())
        self.assertTrue(all(c.of_identity_id is None for c in pending))

        candidates = FindingCandidate.objects.filter(
            in_book_mn=second.machine_name
        )
        self.assertEqual(candidates.count(), pending.count())
        self.assertTrue(
            all(c.verdict == FindingCandidate.Verdict.PENDING for c in candidates)
        )

    def test_every_chapter_has_a_digest_that_stands_for_its_subtree(self):
        from vault.models import EssentialDigest

        chapters = LSSection.objects.exclude(path_full="main")
        self.assertEqual(
            EssentialDigest.objects.filter(absorbed_at__isnull=False).count(),
            chapters.count(),
        )

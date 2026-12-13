"""
Processing manifests: what has been generated, and what has been invalidated.

The whole data structure rests on one convention: **a name present in
`completed` means that work is done.** So the only way to invalidate anything is
to take a name out, and this module is almost entirely about that -- there is no
`update_manifest` here at all, because setting a flag is a claim that generation
finished and nothing in this backend generates.

The failure this guards against is silent in the worst way: a section that keeps
claiming its findings are clustered while holding none is simply never looked at
again.
"""

from django.test import TestCase

from vault.models import ContentInfoRecord, SectionInfoRecord
from vault.tests import factories
from vault.tools import manifests


class ReadingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def test_a_section_with_no_record_reads_as_nothing_done(self):
        section = self.book.sections.get(path_full="main")
        section.inforecords.all().delete()
        completed = manifests.read_completed(SectionInfoRecord, section)
        self.assertEqual(
            completed, {"facets": [], "facet_contexts": [], "essentials": []}
        )

    def test_a_missing_record_is_not_created_by_reading_it(self):
        """Reading must not write: the status endpoints poll these."""
        section = self.book.sections.get(path_full="main")
        section.inforecords.all().delete()
        manifests.read_completed(SectionInfoRecord, section)
        self.assertFalse(section.inforecords.exists())

    def test_completed_has_answers_for_each_kind_of_name(self):
        completed = {
            "facets": ["people"],
            "facet_contexts": ["places"],
            "essentials": ["digest"],
        }
        self.assertTrue(manifests.completed_has(completed, facet="people"))
        self.assertFalse(manifests.completed_has(completed, facet="places"))
        self.assertTrue(manifests.completed_has(completed, facet_context="places"))
        self.assertTrue(manifests.completed_has(completed, essential="digest"))
        self.assertFalse(manifests.completed_has(completed, essential="absorbed"))

    def test_a_batch_read_costs_one_query_for_any_number_of_sections(self):
        sections = list(self.book.sections.all())
        with self.assertNumQueries(1):
            completed = manifests.read_completed_batch(SectionInfoRecord, sections)
        self.assertEqual(set(completed), {s.pk for s in sections})


class RemovalTests(TestCase):
    def setUp(self):
        self.book = factories.make_book(sections=1)
        self.section = self.book.sections.get(path_full="main.ch1")
        factories.make_manifest(
            self.section, facets=["people", "places"], essentials=["digest", "outline"]
        )

    def completed(self):
        return manifests.read_completed(SectionInfoRecord, self.section)

    def test_removing_a_facet_leaves_the_others_alone(self):
        manifests.remove_from_manifest(
            SectionInfoRecord, self.section, facets=["people"], operation="test"
        )
        completed = self.completed()
        self.assertEqual(completed["facets"], ["places"])
        self.assertEqual(sorted(completed["essentials"]), ["digest", "outline"])

    def test_removing_a_name_that_is_not_there_is_not_an_error(self):
        manifests.remove_from_manifest(
            SectionInfoRecord, self.section, facets=["dragons"], operation="test"
        )
        self.assertEqual(sorted(self.completed()["facets"]), ["people", "places"])

    def test_a_removal_is_recorded_in_the_log(self):
        """
        The log is how a reader of a reset section finds out why it is empty.
        """
        manifests.remove_from_manifest(
            SectionInfoRecord,
            self.section,
            essentials=["digest"],
            operation="manual_removal",
        )
        record = self.section.get_processing_manifest_record()
        self.assertTrue(
            any(
                entry.get("notes", {}).get("operation") == "manual_removal"
                for entry in record.content_js["log"]
            )
        )

    def test_log_only_touches_no_flag(self):
        """
        The replacement for the old pattern of calling the updater with no flags
        set, which read as "record that something happened" but went through the
        code path whose job is to claim work finished.
        """
        before = self.completed()
        manifests.log_only(
            SectionInfoRecord, self.section, "note", {"detail": "nothing changed"}
        )
        self.assertEqual(self.completed(), before)

    def test_a_batch_removal_reaches_every_block(self):
        blocks = list(self.section.contents.all())
        for block in blocks:
            factories.make_content_manifest(block, facets=["people", "places"])

        manifests.remove_from_manifest_batch(
            ContentInfoRecord, blocks, facets=["people"], operation="test"
        )

        self.assertTrue(blocks)
        for block in blocks:
            with self.subTest(block=block.path_id):
                self.assertEqual(
                    manifests.read_completed(ContentInfoRecord, block)["facets"],
                    ["places"],
                )

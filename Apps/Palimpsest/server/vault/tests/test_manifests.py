"""
Processing manifests: what has been generated, and what has been invalidated.

The whole data structure rests on one convention: **a name present in
`completed` means that work is done.** So the only way to invalidate anything is
to take a name out, which is what the removal tests are about -- and, since the
first gather-info phase arrived, the only way to claim it is to put one in,
which is what `SettingTests` is about. A flag set for work that did not happen
and a flag lost for work that did are the two failures, and they are not
symmetrical: the first is silent for ever and the second costs one re-run.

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


class SettingTests(TestCase):
    """
    The write half, which arrived with the first gather-info phase.

    Its one rule is the mirror of the removal half's: a flag appears only when
    the work it stands for genuinely finished. Everything here is about the two
    ways that can go wrong -- claiming something that did not happen, and losing
    the claim for something that did.
    """

    def setUp(self):
        self.book = factories.make_book(sections=1)
        self.section = self.book.sections.get(path_full="main.ch1")

    def completed(self):
        return manifests.read_completed(SectionInfoRecord, self.section)

    def test_setting_a_flag_on_a_section_with_no_record_creates_one(self):
        self.section.inforecords.all().delete()
        manifests.update_section_manifest(
            self.section, essential="digest", operation="gather-essentials"
        )
        self.assertEqual(self.completed()["essentials"], ["digest"])

    def test_a_created_record_is_stamped_from_the_target_itself(self):
        """
        The denormalized columns come from the section's own relations, never
        from another row -- a stale path copied forward is unfindable later.
        """
        self.section.inforecords.all().delete()
        manifests.update_section_manifest(self.section, essential="digest")
        record = self.section.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertEqual(record.of_section_pf, str(self.section.path_full))
        self.assertEqual(record.in_book_mn, self.book.machine_name)

    def test_setting_one_flag_leaves_the_others_standing(self):
        factories.make_manifest(
            self.section, facets=["people"], essentials=["outline"]
        )
        manifests.update_section_manifest(self.section, essential="digest")
        completed = self.completed()
        self.assertEqual(completed["facets"], ["people"])
        self.assertEqual(completed["essentials"], ["digest", "outline"])

    def test_setting_the_same_flag_twice_does_not_double_it(self):
        manifests.update_section_manifest(self.section, essential="digest")
        manifests.update_section_manifest(self.section, essential="digest")
        self.assertEqual(self.completed()["essentials"], ["digest"])

    def test_naming_no_flag_records_the_failure_and_claims_nothing(self):
        """
        How a phase reports a call that came back unusable. The flag staying
        unset is what makes a later run pick the section up again, so this is
        the single most load-bearing behaviour in the module.
        """
        before = self.completed()
        manifests.update_section_manifest(
            self.section,
            operation="gather-essentials",
            errors=["The model returned no structured response"],
        )
        self.assertEqual(self.completed(), before)
        record = self.section.get_processing_manifest_record()
        self.assertEqual(
            record.content_js["log"][-1]["errors"],
            ["The model returned no structured response"],
        )

    def test_a_write_is_recorded_in_the_log_with_its_notes(self):
        manifests.update_section_manifest(
            self.section,
            essential="digest",
            operation="gather-essentials",
            notes={"digest_record_id": 7},
        )
        entry = self.section.get_processing_manifest_record().content_js["log"][-1]
        self.assertEqual(entry["notes"]["operation"], "gather-essentials")
        self.assertEqual(entry["notes"]["digest_record_id"], 7)

    def test_the_callers_notes_dict_is_not_written_into(self):
        """
        `operation` used to be injected straight into the caller's own dict,
        which a caller reusing one dict across a batch would carry onwards.
        """
        notes = {"digest_record_id": 7}
        manifests.update_section_manifest(
            self.section, essential="digest", operation="gather-essentials", notes=notes
        )
        self.assertEqual(notes, {"digest_record_id": 7})

    def test_a_block_manifest_does_not_grow_a_section_only_key(self):
        """
        `facet_contexts` is a section-level idea. A content manifest that has
        never had one must not acquire an empty list of them, because the
        payload is read by code that predates this phase.
        """
        block = self.section.contents.first()
        manifests.update_content_manifest(block, essential="digest")
        record = block.inforecords.get(
            kind=ContentInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertNotIn("facet_contexts", record.content_js["completed"])

    def test_a_payload_that_predates_the_completed_block_is_tolerated(self):
        record = self.section.get_processing_manifest_record()
        record.content_js = {"log": [], "something_else": True}
        record.save()
        manifests.update_section_manifest(self.section, facet="people")
        self.assertEqual(self.completed()["facets"], ["people"])


class PendingTests(TestCase):
    """
    The cursor's seed: which targets still owe a piece of work.

    One batch read for any number of targets, because a phase asks this of every
    block in a chapter before it schedules anything -- and a section whose blocks
    are all done must schedule nothing at all.
    """

    def setUp(self):
        self.book = factories.make_book(sections=1, paragraphs_per_section=4)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.blocks = list(self.section.contents_ordered())

    def test_nothing_done_means_everything_is_pending(self):
        self.assertEqual(
            manifests.pending_block_path_ids(self.blocks, essential="digest"),
            [block.path_id for block in self.blocks],
        )

    def test_a_done_block_drops_out_and_the_order_is_kept(self):
        factories.make_content_manifest(self.blocks[1], essentials=["digest"])
        self.assertEqual(
            manifests.pending_block_path_ids(self.blocks, essential="digest"),
            [self.blocks[0].path_id, self.blocks[2].path_id, self.blocks[3].path_id],
        )

    def test_force_keeps_everything(self):
        for block in self.blocks:
            factories.make_content_manifest(block, essentials=["digest"])
        self.assertEqual(
            len(manifests.pending_block_path_ids(
                self.blocks, essential="digest", force=True
            )),
            4,
        )

    def test_pending_is_per_facet(self):
        """A block done for people may still be owed for places."""
        factories.make_content_manifest(self.blocks[0], facets=["people"])
        self.assertNotIn(
            self.blocks[0].path_id,
            manifests.pending_block_path_ids(self.blocks, facet="people"),
        )
        self.assertIn(
            self.blocks[0].path_id,
            manifests.pending_block_path_ids(self.blocks, facet="places"),
        )

    def test_naming_no_flag_filters_nothing(self):
        for block in self.blocks:
            factories.make_content_manifest(block, essentials=["digest"])
        self.assertEqual(len(manifests.filter_pending(ContentInfoRecord, self.blocks)), 4)

    def test_the_whole_cursor_costs_one_query(self):
        with self.assertNumQueries(1):
            manifests.pending_block_path_ids(self.blocks, essential="digest")

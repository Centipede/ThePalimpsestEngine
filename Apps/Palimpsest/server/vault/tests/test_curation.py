"""
Curating findings: merge, split, move, remove, create by hand.

Every function here returns `(result, None)` or `(None, "why not")`, and the
refusals are the interesting half. They encode rules that protect human work:

  * an **identified** group always survives a merge, whichever pk the request
    was addressed to -- because the identity on it is something a person decided;
  * two groups carrying **different** identities refuse to merge at all, since
    either answer would be a guess;
  * a group left holding nothing is deleted, because an empty group is not a
    finding;
  * detaching a mention does not delete it -- `of_context` goes to NULL and the
    mention stays visible in the block, which is where an unclustered finding
    lives and what makes it re-clusterable.
"""

from django.test import TestCase

from vault.models import FindingContext, FindingOccurrence
from vault.tests import factories
from vault.tools.curation import (
    _coerce_id_list,
    add_occurrences_to_context,
    cluster_occurrences_to_new_context,
    create_manual_occurrence,
    merge_finding_contexts,
    move_occurrences_to_existing_context,
    move_occurrences_to_new_context,
    remove_occurrences,
)


class IdListTests(TestCase):
    def test_duplicates_are_collapsed_and_order_is_stable(self):
        self.assertEqual(_coerce_id_list([1, 2, 2, 3], "ids"), ([1, 2, 3], None))

    def test_an_empty_list_is_refused_by_name(self):
        ids, error = _coerce_id_list([], "occurrence_ids")
        self.assertIsNone(ids)
        self.assertIn("occurrence_ids", error)

    def test_something_that_is_not_a_list_is_refused(self):
        ids, error = _coerce_id_list("12", "ids")
        self.assertIsNone(ids)
        self.assertIsNotNone(error)


class CurationTestCase(TestCase):
    def setUp(self):
        self.facet = factories.make_facet()
        self.book = factories.make_book(sections=1)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.blocks = list(self.section.contents.order_by("order_key"))

    def group(self, name, *, identity=None, content=None):
        return factories.make_finding(
            self.section,
            self.facet,
            name=name,
            identity=identity,
            content=content or self.blocks[0],
        )


class MergeTests(CurationTestCase):
    def test_two_unidentified_groups_merge_into_the_addressed_one(self):
        target, _ = self.group("Hyde")
        source, source_occurrence = self.group("Mr Hyde", content=self.blocks[1])

        result, error = merge_finding_contexts(target, [source.pk])

        self.assertIsNone(error)
        self.assertEqual(result["target_context"].pk, target.pk)
        self.assertEqual(result["deleted_context_ids"], [source.pk])
        source_occurrence.refresh_from_db()
        self.assertEqual(source_occurrence.of_context_id, target.pk)
        self.assertFalse(FindingContext.objects.filter(pk=source.pk).exists())

    def test_an_identified_group_survives_even_when_it_is_the_source(self):
        """
        The rule that protects a person's decision: the identity is the work,
        and which pk the request happened to be addressed to is not.
        """
        identity = factories.make_identity(facet=self.facet)
        plain, _ = self.group("Hyde")
        identified, _ = self.group(
            "Edward Hyde", identity=identity, content=self.blocks[1]
        )

        result, error = merge_finding_contexts(plain, [identified.pk])

        self.assertIsNone(error)
        self.assertEqual(result["target_context"].pk, identified.pk)
        self.assertEqual(result["deleted_context_ids"], [plain.pk])

    def test_two_different_identities_refuse_to_merge(self):
        one = factories.make_identity(name="Edward Hyde", qid="Q1", facet=self.facet)
        two = factories.make_identity(name="Henry Jekyll", qid="Q2", facet=self.facet)
        first, _ = self.group("Hyde", identity=one)
        second, _ = self.group("Jekyll", identity=two, content=self.blocks[1])

        result, error = merge_finding_contexts(first, [second.pk])

        self.assertIsNone(result)
        self.assertIsNotNone(error)
        self.assertEqual(FindingContext.objects.count(), 2)

    def test_a_renaming_merge_takes_the_given_name(self):
        target, _ = self.group("Hyde")
        source, _ = self.group("Mr H", content=self.blocks[1])
        result, error = merge_finding_contexts(
            target, [source.pk], name="Edward Hyde"
        )
        self.assertIsNone(error)
        self.assertEqual(result["target_context"].name_probably, "Edward Hyde")


class SplitTests(CurationTestCase):
    def test_moving_every_mention_out_deletes_the_source(self):
        source, occurrence = self.group("Hyde")

        result, error = move_occurrences_to_new_context(source, [occurrence.pk])

        self.assertIsNone(error)
        self.assertTrue(result["source_deleted"])
        self.assertFalse(FindingContext.objects.filter(pk=source.pk).exists())
        occurrence.refresh_from_db()
        self.assertEqual(occurrence.of_context_id, result["new_context"].pk)

    def test_moving_some_mentions_out_leaves_the_source_standing(self):
        source, first = self.group("Hyde")
        second = FindingOccurrence.objects.create(
            of_context=source,
            of_facet=self.facet,
            scope=FindingOccurrence.Scope.CONTENT,
            in_book=self.book,
            in_book_mn=self.book.machine_name,
            in_section=self.section,
            in_section_pf=str(self.section.path_full),
            in_block=self.blocks[1],
            in_block_pi=self.blocks[1].path_id,
            name="Hyde",
            quote="again",
        )

        result, error = move_occurrences_to_new_context(source, [second.pk])

        self.assertIsNone(error)
        self.assertFalse(result["source_deleted"])
        first.refresh_from_db()
        self.assertEqual(first.of_context_id, source.pk)

    def test_splitting_an_identified_group_is_refused(self):
        """
        Splitting would leave half the mentions attributed to a person nobody
        said they belonged to.
        """
        identity = factories.make_identity(facet=self.facet)
        source, occurrence = self.group("Edward Hyde", identity=identity)

        result, error = move_occurrences_to_new_context(source, [occurrence.pk])

        self.assertIsNone(result)
        self.assertIsNotNone(error)

    def test_moving_into_an_existing_group_of_another_section_is_refused(self):
        other_book = factories.make_book(machine_name="other-book", abbrev="OB", sections=1)
        other_section = other_book.sections.get(path_full="main.ch1")
        elsewhere = factories.make_finding(
            other_section, self.facet, name="Hyde"
        )[0]
        source, occurrence = self.group("Hyde")

        result, error = move_occurrences_to_existing_context(
            source, [occurrence.pk], elsewhere.pk
        )

        self.assertIsNone(result)
        self.assertIsNotNone(error)


class RemoveTests(CurationTestCase):
    def test_detaching_keeps_the_mention_and_drops_its_group(self):
        group, occurrence = self.group("Hyde")

        result, error = remove_occurrences([occurrence.pk], delete_from_block=False)

        self.assertIsNone(error)
        self.assertEqual(result["detached_occurrence_ids"], [occurrence.pk])
        self.assertEqual(result["deleted_occurrence_ids"], [])
        occurrence.refresh_from_db()
        self.assertIsNone(occurrence.of_context_id)
        # The group is gone: it held nothing else.
        self.assertFalse(FindingContext.objects.filter(pk=group.pk).exists())

    def test_deleting_from_the_block_removes_the_mention_outright(self):
        _, occurrence = self.group("Hyde")

        result, error = remove_occurrences([occurrence.pk], delete_from_block=True)

        self.assertIsNone(error)
        self.assertEqual(result["deleted_occurrence_ids"], [occurrence.pk])
        self.assertFalse(FindingOccurrence.objects.filter(pk=occurrence.pk).exists())


class ClusterTests(CurationTestCase):
    def test_loose_mentions_cluster_into_a_new_group(self):
        _, first = self.group("Hyde")
        first.of_context = None
        first.save(update_fields=["of_context"])
        FindingContext.objects.all().delete()

        result, error = cluster_occurrences_to_new_context(
            [first.pk], name="Edward Hyde"
        )

        self.assertIsNone(error)
        self.assertEqual(result["new_context"].name_probably, "Edward Hyde")
        first.refresh_from_db()
        self.assertEqual(first.of_context_id, result["new_context"].pk)

    def test_adding_a_mention_to_an_existing_group(self):
        target, _ = self.group("Hyde")
        _, loose = self.group("Mr H", content=self.blocks[1])
        loose.of_context = None
        loose.save(update_fields=["of_context"])

        result, error = add_occurrences_to_context(target, [loose.pk])

        self.assertIsNone(error)
        loose.refresh_from_db()
        self.assertEqual(loose.of_context_id, target.pk)


class ManualCreationTests(CurationTestCase):
    def test_a_finding_can_be_recorded_by_path(self):
        block = self.blocks[0]
        result, error = create_manual_occurrence(
            book_mn=self.book.machine_name,
            section_pf=str(self.section.path_full),
            block_pi=block.path_id,
            facet="person",
            quote=block.content_text[:40],
            name="Edward Hyde",
            description="Named on arrival.",
            new_context={"name_probably": "Edward Hyde"},
        )

        self.assertIsNone(error)
        self.assertTrue(result["context_created"])
        self.assertTrue(result["quote_located"])
        self.assertEqual(result["occurrence"].in_block_id, block.pk)
        # Derived, never chosen by the caller: a block means content scope.
        self.assertEqual(
            result["occurrence"].scope, FindingOccurrence.Scope.CONTENT
        )

    def test_a_quote_that_cannot_be_found_is_still_accepted(self):
        """
        The finding is the reader's; only the highlight depends on locating the
        words. `quote_located` reports which happened.
        """
        result, error = create_manual_occurrence(
            block_id=self.blocks[0].pk,
            facet="person",
            quote="a sentence from some entirely different book altogether",
            name="Edward Hyde",
            new_context={"name_probably": "Edward Hyde"},
        )

        self.assertIsNone(error)
        self.assertFalse(result["quote_located"])
        self.assertIsNotNone(result["occurrence"].pk)

    def test_an_unknown_facet_is_refused_by_name(self):
        result, error = create_manual_occurrence(
            block_id=self.blocks[0].pk,
            facet="dragons",
            quote="x",
            name="Smaug",
        )
        self.assertIsNone(result)
        self.assertIn("dragons", error)

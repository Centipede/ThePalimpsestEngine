"""
Block-level findings: what is asked, and what is refused on the way back.

The writing is the easy half. What earns tests here is everything this module
*declines* to write, because each case reached a reader's screen once:

  * a non-finding placeholder -- "no time period found", answered in English
    over a Danish book, and shown as an entity of that name;
  * a finding filed against a block that was not in the batch;
  * a finding whose quote is not in the paragraph it was filed against, which
    means it was invented or misfiled, and either way is not evidence;
  * the debris of a half-finished earlier run, which must go before new rows
    land on top of it -- except anything a person made by hand.

And one thing it must always do: flag **every** block in the batch, including
the ones that yielded nothing. A paragraph that mentions nobody is done, and
flagging only the productive ones re-asks the barren ones for ever.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import (
    ContentInfoRecord,
    FindingContext,
    FindingOccurrence,
    SectionInfoRecord,
)
from vault.tests import factories
from vault.tools import manifests
from vault.tools.findings import discard_block_leftovers, resolve_clusters
from vault.tools.generating import findings as generating

QUOTE = "Mr Hyde arrived on the fourth morning"


def a_finding(block, name="Mr Hyde", quote=None, description="Named on arrival."):
    return {
        "block_id": block.path_id,
        "name": name,
        "justification": "A person is named.",
        "description": description,
        "quote": quote if quote is not None else QUOTE,
    }


@WITH_KEY
class FindingsGeneratingTestCase(NoProviderCalls, TestCase):
    def setUp(self):
        super().setUp()
        self.facet = factories.make_facet(
            query_block={"en": "Find every person named in the text."}
        )
        self.book = factories.make_book(sections=1, paragraphs_per_section=3)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.blocks = list(self.section.contents_ordered())
        # The factory's paragraphs do not contain our quote, so put it where the
        # findings say it is: quote verification is one of the things under test.
        for block in self.blocks:
            block.content_text = f"{block.content_text} {QUOTE}."
            block.save(update_fields=["content_text"])

    def answering_with(self, results=None, raises=None):
        asked = Asked(fields={"results": results or []})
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

    def flags(self, block):
        return manifests.read_completed(ContentInfoRecord, block)["facets"]


class WritingTests(FindingsGeneratingTestCase):
    def test_a_finding_becomes_a_block_scoped_occurrence(self):
        batch = self.blocks[:2]
        self.answering_with([a_finding(batch[0])])

        result, error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertIsNone(error)
        self.assertEqual(result["created"], 1)
        occurrence = FindingOccurrence.objects.get()
        self.assertEqual(occurrence.scope, FindingOccurrence.Scope.CONTENT)
        self.assertEqual(occurrence.in_block, batch[0])
        self.assertEqual(occurrence.in_section, self.section)
        self.assertEqual(occurrence.of_facet, self.facet)
        self.assertIsNone(occurrence.of_context_id)

    def test_the_quote_offsets_are_kept(self):
        """So the reader highlights the passage instead of searching for it."""
        batch = self.blocks[:1]
        self.answering_with([a_finding(batch[0])])

        generating.blocks_find_facets_batch(self.section, batch, self.facet)

        data = FindingOccurrence.objects.get().extracted_data
        self.assertIn("quote_start", data)
        self.assertEqual(
            batch[0].content_text[data["quote_start"]: data["quote_end"]].strip(". "),
            QUOTE,
        )
        self.assertEqual(data["justification"], "A person is named.")

    def test_every_block_in_the_batch_is_flagged_not_only_the_productive_ones(self):
        batch = self.blocks[:3]
        self.answering_with([a_finding(batch[0])])

        generating.blocks_find_facets_batch(self.section, batch, self.facet)

        for block in batch:
            with self.subTest(block=block.path_id):
                self.assertIn("people", self.flags(block))

    def test_a_batch_with_no_findings_at_all_is_still_done(self):
        """An empty result is a completed result -- the whole manifest rests on it."""
        batch = self.blocks[:2]
        asked = self.answering_with([])

        result, error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertIsNone(error)
        self.assertEqual(asked.calls, 1)
        self.assertEqual(result["created"], 0)
        for block in batch:
            self.assertIn("people", self.flags(block))

    def test_findings_stand_down_the_sections_clustering_claim(self):
        factories.make_manifest(self.section, facet_contexts=["people"])
        batch = self.blocks[:1]
        self.answering_with([a_finding(batch[0])])

        generating.blocks_find_facets_batch(self.section, batch, self.facet)

        completed = manifests.read_completed(SectionInfoRecord, self.section)
        self.assertEqual(completed["facet_contexts"], [])

    def test_a_barren_batch_leaves_the_clustering_claim_alone(self):
        factories.make_manifest(self.section, facet_contexts=["people"])
        self.answering_with([])

        generating.blocks_find_facets_batch(self.section, self.blocks[:1], self.facet)

        completed = manifests.read_completed(SectionInfoRecord, self.section)
        self.assertEqual(completed["facet_contexts"], ["people"])

    def test_a_facet_with_no_query_in_this_language_is_skipped(self):
        other = factories.make_facet(
            singular="place", plural="places", name="Place",
            query_block={"da": "Find hvert sted."},
        )
        asked = self.answering_with([])

        result, error = generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], other
        )

        self.assertIsNone(error)
        self.assertTrue(result["skipped"])
        self.assertEqual(asked.calls, 0)
        # And no flag: nothing was asked, so nothing is done.
        self.assertEqual(self.flags(self.blocks[0]), [])


class RefusalTests(FindingsGeneratingTestCase):
    def test_a_non_finding_placeholder_is_dropped(self):
        batch = self.blocks[:1]
        self.answering_with(
            [a_finding(batch[0], name="No person found", description="none mentioned")]
        )

        result, error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertIsNone(error)
        self.assertEqual(result["created"], 0)
        self.assertFalse(FindingOccurrence.objects.exists())
        # Dropped, but the block is still done: the query did run over it.
        self.assertIn("people", self.flags(batch[0]))

    def test_a_non_finding_in_the_books_own_language_is_dropped_too(self):
        self.book.language = "dk"
        self.book.save(update_fields=["language"])
        self.facet.query_block = {"dk": "Find hver person."}
        self.facet.save(update_fields=["query_block"])
        batch = self.blocks[:1]
        self.answering_with(
            [a_finding(batch[0], name="Ingen personer", description="ingen nævnt")]
        )

        generating.blocks_find_facets_batch(self.section, batch, self.facet)

        self.assertFalse(FindingOccurrence.objects.exists())

    def test_a_finding_for_a_block_outside_the_batch_is_dropped(self):
        batch = self.blocks[:1]
        self.answering_with([a_finding(self.blocks[2])])

        with self.assertLogs("vault.tools.generating.findings", level="WARNING"):
            result, _error = generating.blocks_find_facets_batch(
                self.section, batch, self.facet
            )

        self.assertEqual(result["created"], 0)

    def test_a_finding_whose_quote_is_not_in_the_block_is_dropped(self):
        """Invented, or filed against the wrong paragraph. Not evidence either way."""
        batch = self.blocks[:1]
        self.answering_with(
            [a_finding(batch[0], quote="a sentence that is nowhere in this book")]
        )

        result, error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertIsNone(error)
        self.assertEqual(result["created"], 0)
        self.assertFalse(FindingOccurrence.objects.exists())

    def test_a_quote_the_model_tidied_on_the_way_out_still_counts(self):
        """
        The match is fuzzy on purpose: collapsed whitespace, a swapped dash, a
        dropped diacritic are all benign, and refusing them would throw away
        most of what a model copies correctly.
        """
        batch = self.blocks[:1]
        self.answering_with(
            [a_finding(batch[0], quote="Mr  Hyde arrived on the  fourth morning")]
        )

        result, _error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertEqual(result["created"], 1)

    def test_a_failed_call_is_recorded_against_every_block_and_flags_nothing(self):
        batch = self.blocks[:2]
        self.answering_with(raises=RuntimeError("the provider said no"))

        result, error = generating.blocks_find_facets_batch(
            self.section, batch, self.facet
        )

        self.assertIsNone(result)
        self.assertIn("the provider said no", error)
        for block in batch:
            with self.subTest(block=block.path_id):
                self.assertEqual(self.flags(block), [])
                record = block.inforecords.get(
                    kind=ContentInfoRecord.Kind.PROCESSING_MANIFEST
                )
                self.assertTrue(record.content_js["log"][-1]["errors"])

    def test_the_slice_deadline_is_not_turned_into_a_message(self):
        from service.runner.loop import SliceTimeout

        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))
        with self.assertRaises(SliceTimeout):
            generating.blocks_find_facets_batch(
                self.section, self.blocks[:1], self.facet
            )


class LeftoverTests(FindingsGeneratingTestCase):
    def test_the_debris_of_an_unflagged_run_is_cleared_first(self):
        """
        An unflagged block's findings are not trusted, by the manifest's own
        rule. Without clearing them a re-run stacks a second copy on top.
        """
        _context, occurrence = factories.make_finding(
            self.section, self.facet, content=self.blocks[0]
        )
        self.answering_with([a_finding(self.blocks[0], name="Hyde again")])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet
        )

        self.assertFalse(FindingOccurrence.objects.filter(pk=occurrence.pk).exists())
        self.assertEqual(
            list(FindingOccurrence.objects.values_list("name", flat=True)),
            ["Hyde again"],
        )

    def test_hand_made_findings_survive_a_re_run(self):
        """
        A person reading the page is not debris. Without the exemption a later
        pass over an unflagged block destroys curated work silently.
        """
        _context, occurrence = factories.make_finding(
            self.section, self.facet, content=self.blocks[0]
        )
        occurrence.extracted_data = {"manual": True}
        occurrence.save(update_fields=["extracted_data"])
        self.answering_with([])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet
        )

        self.assertTrue(FindingOccurrence.objects.filter(pk=occurrence.pk).exists())

    def test_an_occurrence_with_no_extracted_data_is_still_discarded(self):
        """
        The NULL-safety of the exemption. An `.exclude(extracted_data__manual=
        True)` would keep this row for ever: the lookup is SQL NULL, and NOT
        NULL is NULL rather than true, so the row falls out of the queryset.
        """
        _context, occurrence = factories.make_finding(
            self.section, self.facet, content=self.blocks[0]
        )
        FindingOccurrence.objects.filter(pk=occurrence.pk).update(extracted_data=None)

        discarded = discard_block_leftovers(
            self.section, [self.blocks[0]], self.facet
        )

        self.assertEqual(discarded, 1)
        self.assertFalse(FindingOccurrence.objects.filter(pk=occurrence.pk).exists())

    def test_a_context_emptied_by_the_discard_is_removed(self):
        """
        Otherwise the API serialises it as a real entity holding nothing -- an
        entity chip that opens onto no mentions at all.
        """
        context, _occurrence = factories.make_finding(
            self.section, self.facet, content=self.blocks[0]
        )

        discard_block_leftovers(self.section, [self.blocks[0]], self.facet)

        self.assertFalse(
            type(context).objects.filter(pk=context.pk).exists()
        )

    def test_a_context_still_holding_a_mention_elsewhere_survives(self):
        """
        The boundary: only the empty ones go. A mention on a block this run is
        not touching keeps both itself and the entity it belongs to -- which is
        what makes it safe to regenerate one batch of a section at a time.
        """
        context, first = factories.make_finding(
            self.section, self.facet, content=self.blocks[0]
        )
        second = FindingOccurrence.objects.create(
            of_context=context,
            of_facet=self.facet,
            scope=FindingOccurrence.Scope.CONTENT,
            in_book=self.book,
            in_section=self.section,
            in_block=self.blocks[1],
            in_block_pi=self.blocks[1].path_id,
            name="Mr Hyde",
            quote=QUOTE,
        )

        discard_block_leftovers(self.section, [self.blocks[0]], self.facet)

        self.assertFalse(FindingOccurrence.objects.filter(pk=first.pk).exists())
        second.refresh_from_db()
        self.assertEqual(second.of_context_id, context.pk)


class PromptTests(FindingsGeneratingTestCase):
    def test_the_other_active_facets_are_named_as_somewhere_else_to_put_things(self):
        places = factories.make_facet(
            singular="place", plural="places", name="Place",
            prose_description="Towns, countries, rivers.",
        )
        asked = self.answering_with([])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet,
            sibling_facets=[self.facet, places],
        )

        self.assertIn("OTHER FACETS", asked.instruction)
        self.assertIn("places (Place): Towns, countries, rivers.", asked.instruction)
        self.assertNotIn("- people (Person)", asked.instruction)

    def test_a_single_facet_book_gets_no_exclusions_paragraph(self):
        asked = self.answering_with([])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet, sibling_facets=[self.facet]
        )

        self.assertNotIn("OTHER FACETS", asked.instruction)

    def test_the_facets_own_query_is_the_instruction(self):
        asked = self.answering_with([])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet
        )

        self.assertIn("Find every person named in the text.", asked.instruction)

    def test_a_blocks_summary_travels_with_it_when_it_has_one(self):
        """
        Which is why `blocks_summarize` runs before this phase when both are
        asked for: a paragraph read with a sentence of context above it yields
        better findings than one read bare.
        """
        factories.make_digest(self.section)
        from vault.models import EssentialDigest

        EssentialDigest.objects.create(
            in_block=self.blocks[0],
            in_section=self.section,
            caption="The arrival",
            theme="The arrival",
            brief_summary="A stranger reaches the harbour.",
        )
        asked = self.answering_with([])

        generating.blocks_find_facets_batch(
            self.section, self.blocks[:1], self.facet
        )

        self.assertIn("Summary Context: A stranger reaches the harbour.", asked.prompt)


class ResolveClustersTests(TestCase):
    """
    The pure resolver, which decides what a clustering answer actually means
    before a single row is written. Resolving first is what keeps an empty
    cluster from becoming an entity with no mentions in it.
    """

    def setUp(self):
        self.by_id = {"M1": "a", "M2": "b", "M3": "c"}

    def test_a_cluster_resolves_to_its_mentions(self):
        resolved, unknown, dupes, empties, left = resolve_clusters(
            [{"name": "Hyde", "mention_ids": ["M1", "M3"]}], self.by_id
        )
        self.assertEqual(resolved, [("Hyde", ["a", "c"])])
        self.assertEqual((unknown, dupes, empties), ([], [], []))
        self.assertEqual(left, ["M2"])

    def test_the_first_cluster_to_claim_a_mention_keeps_it(self):
        """
        An occurrence belongs to one entity. Without this a later singleton
        quietly steals a mention out of an already assembled cluster.
        """
        resolved, _unknown, dupes, _empties, _left = resolve_clusters(
            [
                {"name": "Hyde", "mention_ids": ["M1", "M2"]},
                {"name": "Hyde again", "mention_ids": ["M2"]},
            ],
            self.by_id,
        )
        self.assertEqual(resolved, [("Hyde", ["a", "b"])])
        self.assertEqual(dupes, ["M2"])

    def test_an_id_that_was_never_in_the_list_is_reported_not_guessed(self):
        _resolved, unknown, _dupes, _empties, _left = resolve_clusters(
            [{"name": "Nobody", "mention_ids": ["M9"]}], self.by_id
        )
        self.assertEqual(unknown, ["M9"])

    def test_a_bare_number_is_an_unknown_id_rather_than_a_crash(self):
        """
        The schema asks for strings. A model that answers 1 has not told us
        whether it counts from zero, and guessing files a mention under the
        wrong entity while staying in range.
        """
        _resolved, unknown, _dupes, _empties, _left = resolve_clusters(
            [{"name": "Hyde", "mention_ids": [1, None]}], self.by_id
        )
        self.assertEqual(unknown, [1, None])

    def test_a_cluster_that_resolves_to_nothing_becomes_no_entity(self):
        resolved, _unknown, _dupes, empties, left = resolve_clusters(
            [{"name": "Ghost", "mention_ids": []}], self.by_id
        )
        self.assertEqual(resolved, [])
        self.assertEqual(empties, ["Ghost"])
        self.assertEqual(left, ["M1", "M2", "M3"])


@WITH_KEY
class ClusteringTests(FindingsGeneratingTestCase):
    """
    The clustering call, and the one thing it must get right: the flag goes on
    only when the facet is settled. Flagging while blocks are still owed would
    skip clustering next time and strand their findings for ever.
    """

    def setUp(self):
        super().setUp()
        self.occurrences = [
            FindingOccurrence.objects.create(
                of_facet=self.facet,
                scope=FindingOccurrence.Scope.CONTENT,
                in_book=self.book,
                in_section=self.section,
                in_block=self.blocks[index % len(self.blocks)],
                in_block_pi=self.blocks[index % len(self.blocks)].path_id,
                name=name,
                description="Named on arrival.",
                quote=QUOTE,
            )
            for index, name in enumerate(["Mr Hyde", "Hyde", "Utterson"])
        ]

    def clustering_with(self, clusters):
        asked = Asked(fields={"clusters": clusters})
        patcher = mock.patch.object(answering, "answer_object", asked.object_asked)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def done_blocks(self):
        for block in self.blocks:
            factories.make_content_manifest(block, facets=["people"])

    def section_flags(self):
        return manifests.read_completed(SectionInfoRecord, self.section)[
            "facet_contexts"
        ]

    def test_mentions_become_contexts_and_point_at_them(self):
        self.done_blocks()
        self.clustering_with(
            [
                {"name": "Mr Hyde", "mention_ids": ["M1", "M2"]},
                {"name": "Utterson", "mention_ids": ["M3"]},
            ]
        )

        result, error = generating.section_cluster_findings(self.section, self.facet)

        self.assertIsNone(error)
        self.assertEqual(result["clusters"], 2)
        first, second, third = (o.refresh_from_db() or o for o in self.occurrences)
        self.assertEqual(first.of_context_id, second.of_context_id)
        self.assertNotEqual(first.of_context_id, third.of_context_id)
        self.assertEqual(first.of_context.name_probably, "Mr Hyde")
        self.assertEqual(first.of_context.in_section, self.section)

    def test_the_mentions_are_listed_under_opaque_ids(self):
        """
        Not ordinals: a bare number invites the model to decide for itself
        whether the list is 0-based, and it has been seen deciding differently
        within one answer.
        """
        asked = self.clustering_with([])

        generating.section_cluster_findings(self.section, self.facet)

        self.assertIn("M1: Mr Hyde (Named on arrival.)", asked.prompt)
        self.assertIn("M3: Utterson", asked.prompt)

    def test_the_facet_is_flagged_when_every_block_is_done_too(self):
        self.done_blocks()
        self.clustering_with([{"name": "Everyone", "mention_ids": ["M1", "M2", "M3"]}])

        result, _error = generating.section_cluster_findings(self.section, self.facet)

        self.assertTrue(result["settled"])
        self.assertEqual(self.section_flags(), ["people"])

    def test_it_is_not_flagged_while_a_block_is_still_owed(self):
        """
        The clustering is real and is kept; the claim that the facet is finished
        is not made, because the blocks still to come will add mentions.
        """
        factories.make_content_manifest(self.blocks[0], facets=["people"])
        self.clustering_with([{"name": "Everyone", "mention_ids": ["M1", "M2", "M3"]}])

        result, _error = generating.section_cluster_findings(self.section, self.facet)

        self.assertEqual(result["clusters"], 1)
        self.assertFalse(result["settled"])
        self.assertEqual(self.section_flags(), [])

    def test_it_is_not_flagged_when_the_answer_left_a_mention_out(self):
        self.done_blocks()
        self.clustering_with([{"name": "Mr Hyde", "mention_ids": ["M1", "M2"]}])

        result, _error = generating.section_cluster_findings(self.section, self.facet)

        self.assertFalse(result["settled"])
        self.assertEqual(self.section_flags(), [])
        # And the mention left out keeps of_context NULL, which is what this
        # phase's own query filters on, so a later run picks it up.
        self.occurrences[2].refresh_from_db()
        self.assertIsNone(self.occurrences[2].of_context_id)

    def test_what_the_answer_got_wrong_is_recorded_rather_than_lost(self):
        self.done_blocks()
        self.clustering_with(
            [
                {"name": "Mr Hyde", "mention_ids": ["M1", "M1", "M9"]},
                {"name": "Ghost", "mention_ids": []},
            ]
        )

        with self.assertLogs("vault.tools.generating.findings", level="WARNING"):
            generating.section_cluster_findings(self.section, self.facet)

        record = self.section.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        said = " ".join(record.content_js["log"][-1]["errors"])
        self.assertIn("unknown mention id", said)
        self.assertIn("claimed by more than one cluster", said)
        self.assertIn("resolved to no occurrences", said)
        self.assertIn("left unclustered", said)

    def test_an_already_clustered_facet_costs_no_call(self):
        factories.make_manifest(self.section, facet_contexts=["people"])
        asked = self.clustering_with([])

        result, error = generating.section_cluster_findings(self.section, self.facet)

        self.assertIsNone(error)
        self.assertEqual(asked.calls, 0)
        self.assertTrue(result["settled"])

    def test_force_clusters_again_anyway(self):
        factories.make_manifest(self.section, facet_contexts=["people"])
        asked = self.clustering_with([{"name": "All", "mention_ids": ["M1"]}])

        generating.section_cluster_findings(self.section, self.facet, force=True)

        self.assertEqual(asked.calls, 1)

    def test_nothing_left_to_cluster_flags_the_facet_without_a_call(self):
        """
        Every mention already has its entity and every block is done: the facet
        is clustered, and saying so is what stops us looking again.
        """
        self.done_blocks()
        holder = FindingContext.objects.create(
            of_facet=self.facet, in_section=self.section, name_probably="All"
        )
        FindingOccurrence.objects.filter(
            pk__in=[o.pk for o in self.occurrences]
        ).update(of_context=holder)
        asked = self.clustering_with([])

        result, _error = generating.section_cluster_findings(self.section, self.facet)

        self.assertEqual(asked.calls, 0)
        self.assertTrue(result["settled"])
        self.assertEqual(self.section_flags(), ["people"])

    def test_nothing_to_cluster_but_blocks_still_owed_claims_nothing(self):
        asked = self.clustering_with([])
        FindingOccurrence.objects.all().delete()

        result, _error = generating.section_cluster_findings(self.section, self.facet)

        self.assertEqual(asked.calls, 0)
        self.assertFalse(result["settled"])
        self.assertEqual(self.section_flags(), [])

    def test_a_failed_call_is_recorded_and_flags_nothing(self):
        self.done_blocks()
        self.answering_with(raises=RuntimeError("the provider said no"))

        result, error = generating.section_cluster_findings(self.section, self.facet)

        self.assertIsNone(result)
        self.assertIn("the provider said no", error)
        self.assertEqual(self.section_flags(), [])
        record = self.section.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertTrue(record.content_js["log"][-1]["errors"])

    def test_the_slice_deadline_is_not_turned_into_a_message_here_either(self):
        from service.runner.loop import SliceTimeout

        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))
        with self.assertRaises(SliceTimeout):
            generating.section_cluster_findings(self.section, self.facet)

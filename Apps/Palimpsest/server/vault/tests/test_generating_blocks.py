"""
Block digests, five to a call -- and none of the calls real.

The section-level tool is one call for a whole chapter; this one is a call for a
batch, and the three judgements worth asserting all come from that difference:

  * a batch whose blocks are already done costs no call at all;
  * a failed call is recorded against **every block it was about** and the batch
    is then consumed, so one sick batch costs one call per run rather than one
    per idle period for ever;
  * a block missing from an otherwise good answer is not a batch failure: the
    rest is written, and that block alone keeps no flag.

The fourth is the rolling context, which is the reason the batches are walked in
order at all.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import ContentInfoRecord, EssentialDigest
from vault.tests import factories
from vault.tools import manifests
from vault.tools.generating import blocks as generating


def an_answer(blocks, dense="dense: the harbour, the stranger, the silence."):
    return {
        "results": [
            {
                "block_id": block.path_id,
                "caption": f"caption of {block.path_id}",
                "summary": f"summary of {block.path_id}",
                "llm_summary": f"{dense} ({block.path_id})",
            }
            for block in blocks
        ]
    }


@WITH_KEY
class BlocksGeneratingTestCase(NoProviderCalls, TestCase):
    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1, paragraphs_per_section=7)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.blocks = list(self.section.contents_ordered())

    def answering_with(self, answer=None, raises=None):
        asked = Asked(fields={"results": (answer or {}).get("results", [])})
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

    def completed(self, block):
        return manifests.read_completed(ContentInfoRecord, block)["essentials"]


class BatchTests(BlocksGeneratingTestCase):
    def test_a_batch_writes_a_digest_for_every_block_in_it(self):
        batch = self.blocks[:5]
        self.answering_with(an_answer(batch))

        dense, error = generating.blocks_summarize_batch(self.section, batch)

        self.assertIsNone(error)
        for block in batch:
            with self.subTest(block=block.path_id):
                digest = EssentialDigest.objects.get(in_block=block)
                self.assertEqual(digest.caption, f"caption of {block.path_id}")
                self.assertEqual(digest.prose_summary, f"summary of {block.path_id}")
                self.assertIn("digest", self.completed(block))
        # The chain carries the last block's dense summary onward.
        self.assertIn(batch[-1].path_id, dense)

    def test_a_block_digest_carries_no_section_only_fields(self):
        """
        `own_*` and `absorbed_at` belong to a section, which has a subtree to
        absorb. A paragraph does not.
        """
        batch = self.blocks[:2]
        self.answering_with(an_answer(batch))

        generating.blocks_summarize_batch(self.section, batch)

        digest = EssentialDigest.objects.get(in_block=batch[0])
        self.assertIsNone(digest.own_llm_summary)
        self.assertIsNone(digest.absorbed_at)
        self.assertEqual(digest.in_section, self.section)
        self.assertEqual(digest.in_block_pi, batch[0].path_id)

    def test_a_batch_already_done_costs_no_call(self):
        batch = self.blocks[:3]
        for block in batch:
            factories.make_content_manifest(block, essentials=["digest"])
        asked = self.answering_with(an_answer(batch))

        dense, error = generating.blocks_summarize_batch(
            self.section, batch, rolling_context="carried"
        )

        self.assertIsNone(error)
        self.assertEqual(asked.calls, 0)
        # The chain is not broken by a batch that did nothing.
        self.assertEqual(dense, "carried")

    def test_the_done_blocks_of_a_part_done_batch_are_not_asked_about(self):
        batch = self.blocks[:4]
        factories.make_content_manifest(batch[0], essentials=["digest"])
        asked = self.answering_with(an_answer(batch[1:]))

        generating.blocks_summarize_batch(self.section, batch)

        self.assertEqual(asked.calls, 1)
        self.assertNotIn(f"Block ID: {batch[0].path_id}", asked.prompt)
        self.assertIn(f"Block ID: {batch[1].path_id}", asked.prompt)

    def test_force_asks_about_blocks_that_are_already_done(self):
        batch = self.blocks[:2]
        for block in batch:
            factories.make_content_manifest(block, essentials=["digest"])
        asked = self.answering_with(an_answer(batch))

        generating.blocks_summarize_batch(self.section, batch, force=True)

        self.assertEqual(asked.calls, 1)

    def test_the_rolling_context_travels_in_the_prompt(self):
        batch = self.blocks[:2]
        asked = self.answering_with(an_answer(batch))

        generating.blocks_summarize_batch(
            self.section, batch, rolling_context="what came before"
        )

        self.assertIn("what came before", asked.prompt)
        self.assertIn("Rolling Context", asked.prompt)

    def test_the_answer_is_matched_by_block_id_and_not_by_order(self):
        """
        A model that reorders or drops a block would otherwise have its answers
        written onto the wrong paragraphs -- silently, in a column nobody
        re-reads.
        """
        batch = self.blocks[:3]
        answer = an_answer(batch)
        answer["results"] = list(reversed(answer["results"]))
        self.answering_with(answer)

        generating.blocks_summarize_batch(self.section, batch)

        for block in batch:
            with self.subTest(block=block.path_id):
                digest = EssentialDigest.objects.get(in_block=block)
                self.assertEqual(digest.caption, f"caption of {block.path_id}")


class RollingContextTests(BlocksGeneratingTestCase):
    def test_the_first_batch_of_a_section_has_no_context(self):
        self.assertEqual(
            generating.rolling_context_before(self.blocks, self.blocks[0].path_id), ""
        )

    def test_a_later_batch_reads_the_previous_blocks_dense_summary(self):
        """
        Read from the record, not carried in the job's JSON: a restart mid-
        section must continue with the context the previous batch produced.
        """
        batch = self.blocks[:5]
        self.answering_with(an_answer(batch))
        generating.blocks_summarize_batch(self.section, batch)

        carried = generating.rolling_context_before(
            self.blocks, self.blocks[5].path_id
        )
        self.assertIn(self.blocks[4].path_id, carried)

    def test_an_unsummarized_previous_block_is_an_empty_context(self):
        self.assertEqual(
            generating.rolling_context_before(self.blocks, self.blocks[3].path_id), ""
        )


class FailureTests(BlocksGeneratingTestCase):
    def test_a_failed_call_is_recorded_against_every_block_in_the_batch(self):
        """
        The batch is consumed whether or not the call worked, so the manifest
        log is the only trace these blocks were ever attempted -- the task is
        deleted when it finishes.
        """
        batch = self.blocks[:5]
        self.answering_with(raises=RuntimeError("the provider said no"))

        dense, error = generating.blocks_summarize_batch(
            self.section, batch, rolling_context="carried"
        )

        self.assertIsNone(dense)
        self.assertIn("the provider said no", error)
        for block in batch:
            with self.subTest(block=block.path_id):
                self.assertEqual(self.completed(block), [])
                record = block.inforecords.get(
                    kind=ContentInfoRecord.Kind.PROCESSING_MANIFEST
                )
                entry = record.content_js["log"][-1]
                self.assertEqual(entry["notes"]["batch_start"], batch[0].path_id)
                self.assertTrue(entry["errors"])

    def test_a_block_missing_from_the_answer_does_not_spoil_the_batch(self):
        batch = self.blocks[:3]
        answer = an_answer(batch)
        dropped = answer["results"].pop(1)
        self.answering_with(answer)

        dense, error = generating.blocks_summarize_batch(self.section, batch)

        self.assertIsNone(error)
        self.assertIn("digest", self.completed(batch[0]))
        self.assertIn("digest", self.completed(batch[2]))
        # The one left out keeps no flag and no digest, and says so in its log.
        missing = self.section.contents.get(path_id=dropped["block_id"])
        self.assertEqual(self.completed(missing), [])
        self.assertFalse(EssentialDigest.objects.filter(in_block=missing).exists())

    def test_the_slice_deadline_is_not_turned_into_a_message(self):
        from service.runner.loop import SliceTimeout

        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))
        with self.assertRaises(SliceTimeout):
            generating.blocks_summarize_batch(self.section, self.blocks[:2])

    def test_no_key_at_all_propagates(self):
        self.answering_with(raises=answering.ProviderUnavailable("no key"))
        with self.assertRaises(answering.ProviderUnavailable):
            generating.blocks_summarize_batch(self.section, self.blocks[:2])

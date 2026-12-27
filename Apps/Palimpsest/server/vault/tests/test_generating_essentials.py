"""
Writing a section's digest and outline -- without asking anybody anything.

Every answer is stubbed through `service/tests/provider.py`, and
`NoProviderCalls` makes building a client raise, so a test that forgets to stub
one fails loudly instead of quietly spending a request.

What is worth asserting here is not that a prompt was composed. It is the four
judgements this module makes:

  * a section that already has what was asked for is **not asked about**, which
    is the only thing that makes a re-run cheap;
  * a failed call writes no flag, so a later run picks the section up again --
    the single most load-bearing behaviour in the gather pipeline;
  * a leaf is absorbed on the spot and a parent's absorbed claim is stood down,
    because a digest that changed makes every summary above it a lie;
  * the five prose fields and their `own_*` twins are written as one set.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.runner.loop import SliceTimeout
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import EssentialDigest, EssentialOutline, SectionInfoRecord
from vault.tests import factories
from vault.tools import manifests
from vault.tools.generating import essentials as generating

SEGMENTS = [
    {
        "ranges": ["1-2"],
        "caption": "The arrival",
        "description": "The stranger reaches the harbour.",
        "keywords": ["arrival", "harbour"],
    }
]

ANSWER = {
    "caption": "A quiet harbour",
    "theme": "Arrival and silence",
    "prose_summary": "A stranger arrives and the town goes quiet.",
    "brief_summary": "A stranger arrives.",
    "llm_summary": "Arrival; silence; the tide turns.",
    "paragraph_segments": SEGMENTS,
}


@WITH_KEY
class EssentialsGeneratingTestCase(NoProviderCalls, TestCase):
    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=2)
        self.root = self.book.sections.get(path_full="main")
        self.section = self.book.sections.get(path_full="main.ch1")

    def answering_with(self, answer=None, raises=None):
        """Stub `answer_object`, and hand back what it recorded."""
        asked = Asked(fields=dict(answer or ANSWER))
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

    def completed(self, section=None):
        return manifests.read_completed(SectionInfoRecord, section or self.section)


class SkippingTests(EssentialsGeneratingTestCase):
    def test_a_section_that_has_everything_is_not_asked_about(self):
        """
        One call produces both records, so narrowing `needs` against the
        manifest before the call is the only thing that saves anything.
        """
        factories.make_manifest(self.section, essentials=["digest", "outline"])
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(self.section)

        self.assertIsNone(error)
        self.assertEqual(result["wrote"], [])
        self.assertEqual(sorted(result["skipped"]), ["digest", "outline"])
        self.assertEqual(asked.calls, 0)

    def test_a_section_owed_one_of_the_two_is_still_asked_once(self):
        factories.make_manifest(self.section, essentials=["digest"])
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(self.section)

        self.assertIsNone(error)
        self.assertEqual(result["wrote"], ["outline"])
        self.assertEqual(result["skipped"], ["digest"])
        self.assertEqual(asked.calls, 1)

    def test_force_asks_again_whatever_the_manifest_says(self):
        factories.make_manifest(self.section, essentials=["digest", "outline"])
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(self.section, force=True)

        self.assertIsNone(error)
        self.assertEqual(sorted(result["wrote"]), ["digest", "outline"])
        self.assertEqual(asked.calls, 1)

    def test_require_own_counts_a_legacy_digest_as_pending(self):
        """
        A digest written before the pyramid says 'digest' in the manifest and is
        not wrong about it, so the flag alone would hide exactly the sections
        the pyramid exists to upgrade. The absence of `own_llm_summary` is the
        marker -- and the walker decides by the same condition, or every done
        section costs a tick to discover.
        """
        factories.make_manifest(self.section, essentials=["digest", "outline"])
        factories.make_digest(self.section)  # legacy: no own_* values
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(
            self.section, needs=["digest"], require_own=True
        )

        self.assertIsNone(error)
        self.assertEqual(result["wrote"], ["digest"])
        self.assertEqual(asked.calls, 1)

    def test_a_section_with_no_text_is_neither_work_nor_failure(self):
        """
        A part heading with no paragraphs of its own. Nothing to summarize, so
        nothing is asked and no flag is claimed.
        """
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(self.root)

        self.assertIsNone(error)
        self.assertTrue(result["empty"])
        self.assertEqual(asked.calls, 0)
        self.assertEqual(self.completed(self.root)["essentials"], [])

    def test_needs_outside_the_vocabulary_are_dropped(self):
        """`absorbed` is the pyramid's flag and is not something one call makes."""
        asked = self.answering_with()

        result, error = generating.section_gather_essentials(
            self.section, needs=["absorbed"]
        )

        self.assertIsNone(error)
        self.assertEqual(result["wrote"], [])
        self.assertEqual(asked.calls, 0)


class WritingTests(EssentialsGeneratingTestCase):
    def test_the_five_prose_fields_are_written_with_their_own_twins(self):
        self.answering_with()

        generating.section_gather_essentials(self.section)

        digest = EssentialDigest.objects.get(in_section=self.section, in_block=None)
        for key, value in ANSWER.items():
            if key == "paragraph_segments":
                continue
            with self.subTest(field=key):
                self.assertEqual(getattr(digest, key), value)
                self.assertEqual(getattr(digest, f"own_{key}"), value)

    def test_a_leaf_is_absorbed_on_the_spot(self):
        """
        It has no subtree, so its own representation already stands for
        everything beneath it -- and saying so is what keeps the pyramid from
        scheduling an up step with nothing to do.
        """
        self.answering_with()

        generating.section_gather_essentials(self.section)

        digest = EssentialDigest.objects.get(in_section=self.section, in_block=None)
        self.assertIsNotNone(digest.absorbed_at)
        self.assertIn("absorbed", self.completed()["essentials"])

    def test_a_parent_loses_the_absorbed_claim_it_had(self):
        factories.make_content(self.root, path_id="0.p", text="A part opens.")
        factories.make_manifest(self.root, essentials=["digest", "absorbed"])
        factories.make_digest(self.root, absorbed=True)
        self.answering_with()

        generating.section_gather_essentials(self.root, force=True)

        digest = EssentialDigest.objects.get(in_section=self.root, in_block=None)
        self.assertIsNone(digest.absorbed_at)
        self.assertNotIn("absorbed", self.completed(self.root)["essentials"])

    def test_rewriting_a_chapter_stands_down_its_ancestors(self):
        """
        An absorbed representation stands for a whole subtree, so rewriting
        anything inside it makes the summary above a lie.
        """
        factories.make_manifest(self.root, essentials=["digest", "absorbed"])
        factories.make_digest(self.root, absorbed=True)
        self.answering_with()

        generating.section_gather_essentials(self.section)

        root_digest = EssentialDigest.objects.get(in_section=self.root, in_block=None)
        self.assertIsNone(root_digest.absorbed_at)
        self.assertNotIn("absorbed", self.completed(self.root)["essentials"])

    def test_the_outline_is_stored_through_its_own_model(self):
        self.answering_with()

        generating.section_gather_essentials(self.section)

        outline = EssentialOutline.objects.get(in_section=self.section, in_block=None)
        segments = outline.get_segments_obj().paragraph_segments
        self.assertEqual(len(segments), 1)
        self.assertEqual(segments[0].ranges, ["1-2"])
        self.assertEqual(segments[0].keywords, ["arrival", "harbour"])

    def test_an_outline_with_no_segments_is_still_a_written_outline(self):
        """
        An empty result is a completed result: a section the model found no
        divisions in must end up flagged, or it is re-asked for ever.
        """
        self.answering_with(answer={**ANSWER, "paragraph_segments": []})

        result, error = generating.section_gather_essentials(
            self.section, needs=["outline"]
        )

        self.assertIsNone(error)
        self.assertEqual(result["wrote"], ["outline"])
        self.assertIn("outline", self.completed()["essentials"])

    def test_a_second_run_updates_the_records_rather_than_adding_rows(self):
        self.answering_with()
        generating.section_gather_essentials(self.section)
        generating.section_gather_essentials(self.section, force=True)

        self.assertEqual(
            EssentialDigest.objects.filter(
                in_section=self.section, in_block=None
            ).count(),
            1,
        )
        self.assertEqual(
            EssentialOutline.objects.filter(
                in_section=self.section, in_block=None
            ).count(),
            1,
        )

    def test_the_prompt_numbers_paragraphs_from_one(self):
        """
        The numbering in the prompt is the outline's addressing scheme, so the
        ranges that come back only mean anything against it.
        """
        asked = self.answering_with()

        generating.section_gather_essentials(self.section)

        self.assertIn("Paragraph 1:", asked.prompt)
        self.assertIn("Paragraph 2:", asked.prompt)
        self.assertNotIn("Paragraph 0:", asked.prompt)

    def test_the_instruction_names_the_books_language(self):
        asked = self.answering_with()

        generating.section_gather_essentials(self.section)

        self.assertIn("English", asked.instruction)
        self.assertNotIn("BOOK CONTEXT", asked.instruction)


class FailureTests(EssentialsGeneratingTestCase):
    def test_a_refused_call_writes_no_flag_and_says_why(self):
        self.answering_with(raises=RuntimeError("the provider said no"))

        result, error = generating.section_gather_essentials(self.section)

        self.assertIsNone(result)
        self.assertIn("the provider said no", error)
        self.assertEqual(self.completed()["essentials"], [])
        self.assertFalse(EssentialDigest.objects.filter(in_section=self.section))

    def test_a_refused_call_is_recorded_in_the_manifest_log(self):
        """
        The flags stay as they were, so the log is the only place this attempt
        exists. Without it a section that fails every run looks untouched.
        """
        self.answering_with(raises=RuntimeError("the provider said no"))

        generating.section_gather_essentials(self.section)

        record = self.section.get_processing_manifest_record()
        entry = record.content_js["log"][-1]
        self.assertEqual(entry["notes"]["operation"], "gather-essentials")
        self.assertTrue(any("the provider said no" in e for e in entry["errors"]))

    def test_an_unreadable_answer_is_a_message_and_not_a_crash(self):
        self.answering_with(
            raises=answering.AnswerNotUnderstood("that was not JSON")
        )

        result, error = generating.section_gather_essentials(self.section)

        self.assertIsNone(result)
        self.assertIn("could not be read", error)
        self.assertEqual(self.completed()["essentials"], [])

    def test_the_slice_deadline_is_not_turned_into_a_message(self):
        """
        The alarm is the runner's, not the provider's. Reporting it as a
        retryable message is how a slice that always times out comes to repeat
        for ever, one truncated call per idle period -- which is what the first
        live run of the deadline did before `SliceTimeout` was moved off
        `Exception`. This test is the regression, and it must keep passing
        without this module naming the runner.
        """
        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))

        with self.assertRaises(SliceTimeout):
            generating.section_gather_essentials(self.section)

    def test_no_key_at_all_propagates(self):
        """
        Not a transient condition: a missing key will still be missing on the
        next tick, and the runner should say so rather than defer for ever.
        """
        self.answering_with(
            raises=answering.ProviderUnavailable("no key is configured")
        )

        with self.assertRaises(answering.ProviderUnavailable):
            generating.section_gather_essentials(self.section)

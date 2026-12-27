"""
The pyramid's two calls: writing a section, and absorbing one.

The planning half is tested in `test_pyramid.py`, and the down step is the
ordinary essentials call tested in `test_generating_essentials.py`. What is left
for here is the up step and the step runner, and both exist to keep one promise
each:

  * **absorb**: a parent whose child is missing a representation still gets a
    record, because a parent with no summary at all is worse for search and for
    the ascent than one built from most of its children -- but it does not get
    the flag, so a later run repairs it. A vacuous child is not a gap and must
    not hold the flag hostage for ever.
  * **`run_pyramid_step`**: it never raises. A step is dispatched inside a runner
    slice, and an exception escaping it would be swallowed by the phase's own
    blanket clause, leaving the same step to be offered again on every tick. The
    single exception is `BaseException`, which is re-raised: the slice deadline
    is not a failure of the step.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.runner.loop import SliceTimeout
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import EssentialDigest, SectionInfoRecord
from vault.tests import factories
from vault.tools import manifests
from vault.tools.essentials import ABSORBED
from vault.tools.generating import pyramid as generating
from vault.tools.pyramid import PyramidWalk, build_ascent_context, render_ascent_context

def nest(book, parent, count, *, with_text=False):
    """
    `count` subsections under `parent`, since `make_book` builds two levels and
    a pyramid needs three to be a pyramid at all.
    """
    made = []
    for index in range(1, count + 1):
        child = factories.make_section(
            book,
            path=f"{str(parent.path)}.{index}",
            path_full=f"{parent.path_full}.sec{index}",
            path_id=f"sec{index}",
            title=f"Section {index}",
            order_key=index,
        )
        if with_text:
            factories.make_content(
                child, path_id=f"{child.path_id}.p1", text="Some words of its own."
            )
        made.append(child)
    return made


ABSORBED_FIELDS = {
    "caption": "The whole of part two",
    "theme": "Arrival, silence, and what follows",
    "prose_summary": "Taken together the chapters establish the town.",
    "brief_summary": "The town is established.",
    "llm_summary": "STATE AFTER PART TWO: the town, the stranger, the unresolved debt.",
}


@WITH_KEY
class AbsorbTests(NoProviderCalls, TestCase):
    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=2)
        self.parent = self.book.sections.get(path_full="main.ch1")
        self.children = nest(self.book, self.parent, 2, with_text=True)

    def answering_with(self, fields=None, raises=None):
        asked = Asked(fields=fields or dict(ABSORBED_FIELDS))
        if raises is not None:

            def refuse(*args, **kwargs):
                asked.calls += 1
                raise raises

            patcher = mock.patch.object(answering, "answer_object", refuse)
        else:
            patcher = mock.patch.object(answering, "answer_object", asked.object_asked)
        patcher.start()
        self.addCleanup(patcher.stop)
        return asked

    def flags(self, section=None):
        return manifests.read_completed(SectionInfoRecord, section or self.parent)[
            "essentials"
        ]

    def as_children(self, vacuous=()):
        return [(child, child.path_full in vacuous) for child in self.children]

    def test_the_subtree_representation_is_written_as_one_set(self):
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        factories.make_digest(self.parent, own=True)
        self.answering_with()

        self.assertTrue(generating.section_absorb(self.parent, self.as_children()))

        digest = EssentialDigest.objects.get(in_section=self.parent, in_block=None)
        self.assertEqual(digest.caption, ABSORBED_FIELDS["caption"])
        self.assertEqual(digest.llm_summary, ABSORBED_FIELDS["llm_summary"])
        self.assertIsNotNone(digest.absorbed_at)
        self.assertIn(ABSORBED, self.flags())

    def test_the_own_fields_are_left_exactly_as_the_down_step_wrote_them(self):
        """What makes the up step re-runnable: the own text is never overwritten."""
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        factories.make_digest(self.parent, own=True)
        before = EssentialDigest.objects.get(in_section=self.parent, in_block=None)
        own_before = before.own_llm_summary
        self.answering_with()

        generating.section_absorb(self.parent, self.as_children())

        after = EssentialDigest.objects.get(in_section=self.parent, in_block=None)
        self.assertEqual(after.own_llm_summary, own_before)
        self.assertNotEqual(after.llm_summary, own_before)

    def test_a_missing_child_is_absorbed_around_but_not_flagged(self):
        factories.make_digest(self.children[0], absorbed=True)
        self.answering_with()

        self.assertTrue(generating.section_absorb(self.parent, self.as_children()))

        self.assertTrue(
            EssentialDigest.objects.filter(
                in_section=self.parent, in_block=None
            ).exists()
        )
        self.assertNotIn(ABSORBED, self.flags())
        record = self.parent.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertIn(
            "Absorbed without a representation for",
            record.content_js["log"][-1]["errors"][0],
        )

    def test_a_vacuous_child_is_not_a_gap(self):
        """
        It can never acquire a representation, so holding the parent's flag for
        it would mean the flag is never set at all.
        """
        factories.make_digest(self.children[0], absorbed=True)
        self.answering_with()

        generating.section_absorb(
            self.parent, self.as_children(vacuous={self.children[1].path_full})
        )

        self.assertIn(ABSORBED, self.flags())

    def test_nothing_to_absorb_writes_no_digest_and_says_so(self):
        asked = self.answering_with()

        self.assertFalse(generating.section_absorb(self.parent, self.as_children()))

        self.assertEqual(asked.calls, 0)
        self.assertFalse(
            EssentialDigest.objects.filter(
                in_section=self.parent, in_block=None
            ).exists()
        )
        record = self.parent.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertIn("no subsection representation", record.content_js["log"][-1]["errors"][0])

    def test_a_leaf_is_not_this_steps_business(self):
        asked = self.answering_with()
        self.assertFalse(generating.section_absorb(self.children[0], []))
        self.assertEqual(asked.calls, 0)

    def test_absorbing_invalidates_the_ancestors_above(self):
        """
        The section now says something different about its subtree, so what
        stands above it is out of date -- exactly as for a rewritten digest.
        """
        root = self.book.sections.get(path_full="main")
        factories.make_digest(root, absorbed=True)
        factories.make_manifest(root, essentials=["digest", ABSORBED])
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        self.answering_with()

        generating.section_absorb(self.parent, self.as_children())

        root_digest = EssentialDigest.objects.get(in_section=root, in_block=None)
        self.assertIsNone(root_digest.absorbed_at)
        self.assertNotIn(ABSORBED, self.flags(root))

    def test_the_children_are_what_the_prompt_is_made_of(self):
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        asked = self.answering_with()

        generating.section_absorb(self.parent, self.as_children())

        self.assertIn("Immediate subsections", asked.prompt)
        self.assertIn("own text", asked.prompt)
        self.assertIn("Synthesise; do not concatenate", asked.instruction)

    def test_a_refused_call_writes_nothing_and_flags_nothing(self):
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        self.answering_with(raises=RuntimeError("the provider said no"))

        self.assertFalse(generating.section_absorb(self.parent, self.as_children()))

        self.assertFalse(
            EssentialDigest.objects.filter(
                in_section=self.parent, in_block=None
            ).exists()
        )
        self.assertNotIn(ABSORBED, self.flags())

    def test_the_slice_deadline_is_not_turned_into_a_false_answer(self):
        for child in self.children:
            factories.make_digest(child, absorbed=True)
        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))

        with self.assertRaises(SliceTimeout):
            generating.section_absorb(self.parent, self.as_children())


class AscentContextTests(TestCase):
    """
    What a section is written knowing: its ancestors' own text and the parts of
    the book before it, broad to local.
    """

    def setUp(self):
        self.book = factories.make_book(sections=3)
        nest(self.book, self.book.sections.get(path_full="main.ch2"), 2, with_text=True)
        self.walk = PyramidWalk.for_root(self.book.sections.get(path_full="main"))
        self.target = self.walk.tree.node_for(
            self.book.sections.get(path_full="main.ch2.sec1")
        )

    def rendered(self):
        return render_ascent_context(
            build_ascent_context(self.walk.tree, self.target), self.book
        )

    def test_the_levels_run_broad_to_local_with_the_parent_last(self):
        """
        Two non-empty levels: the book's root above, the section's own parent
        below. The parent is the most local context there is and gets its own
        heading and the larger budget.
        """
        factories.make_digest(
            self.book.sections.get(path_full="main"), own=True, caption="The book"
        )
        factories.make_digest(
            self.book.sections.get(path_full="main.ch1"),
            absorbed=True,
            caption="Chapter one entire",
        )
        factories.make_digest(
            self.book.sections.get(path_full="main.ch2"), own=True, caption="Chapter two"
        )

        text = self.rendered()

        self.assertIn("BOOK CONTEXT", text)
        self.assertIn("LOCAL CONTEXT", text)
        self.assertIn(f'the book "{self.book.title}"', text)
        self.assertIn("preceding", text)
        self.assertLess(text.index("BOOK CONTEXT"), text.index("LOCAL CONTEXT"))

    def test_one_non_empty_level_needs_no_broad_heading(self):
        factories.make_digest(
            self.book.sections.get(path_full="main.ch2"), own=True, caption="Chapter two"
        )

        text = self.rendered()

        self.assertNotIn("BOOK CONTEXT", text)
        self.assertIn("LOCAL CONTEXT", text)

    def test_what_comes_after_the_section_is_not_in_it(self):
        after = self.book.sections.get(path_full="main.ch3")
        factories.make_digest(
            after, absorbed=True, caption="Chapter three", own="LATER TEXT ONLY"
        )

        self.assertNotIn("LATER TEXT ONLY", self.rendered())

    def test_an_ancestors_absorbed_text_is_not_offered_to_its_own_descendant(self):
        """
        It stands for a subtree containing this section, so handing it over
        would give the section a summary of its own text before it is written.
        """
        parent = self.book.sections.get(path_full="main.ch2")
        digest = factories.make_digest(parent, absorbed=True)
        EssentialDigest.objects.filter(pk=digest.pk).update(
            llm_summary="SUBTREE TEXT", own_llm_summary="OWN TEXT ONLY"
        )

        text = self.rendered()

        self.assertIn("OWN TEXT ONLY", text)
        self.assertNotIn("SUBTREE TEXT", text)

    def test_nothing_written_yet_renders_as_nothing(self):
        self.assertEqual(self.rendered(), "")

    def test_a_long_representation_is_cut_visibly(self):
        """A model told that something was cut will not treat the fragment as
        the whole of what that part of the book established."""
        before = self.book.sections.get(path_full="main.ch1")
        digest = factories.make_digest(before, absorbed=True)
        EssentialDigest.objects.filter(pk=digest.pk).update(llm_summary="x" * 9000)

        text = self.rendered()

        self.assertIn("[…truncated]", text)
        self.assertNotIn("x" * 9000, text)


@WITH_KEY
class StepRunnerTests(NoProviderCalls, TestCase):
    """
    `run_pyramid_step` never raises. Everything here is that one sentence.
    """

    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1)
        self.walk = PyramidWalk.for_root(self.book.sections.get(path_full="main"))

    def step_for(self, kind, path_full):
        node = self.walk.tree.node_for(self.book.sections.get(path_full=path_full))
        from vault.tools.pyramid import PyramidStep

        return PyramidStep(kind=kind, node=node)

    def test_an_exception_in_a_step_comes_back_as_false_and_is_recorded(self):
        step = self.step_for("down", "main.ch1")
        with mock.patch.object(
            generating, "section_gather_essentials", side_effect=RuntimeError("boom")
        ):
            with self.assertLogs(
                "vault.tools.generating.pyramid", level="WARNING"
            ):
                self.assertFalse(generating.run_pyramid_step(self.walk, step))

        record = step.node.section.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        self.assertIn("RuntimeError: boom", record.content_js["log"][-1]["errors"][0])

    def test_the_slice_deadline_passes_straight_through(self):
        """
        It is not a failure of the step: counting it as one would spend the
        step's three attempts on a clock that was never the step's fault.
        """
        step = self.step_for("down", "main.ch1")
        with mock.patch.object(
            generating,
            "section_gather_essentials",
            side_effect=SliceTimeout("slice exceeded its budget"),
        ):
            with self.assertRaises(SliceTimeout):
                generating.run_pyramid_step(self.walk, step)

    def test_a_down_step_is_the_essentials_call_with_the_ascent_behind_it(self):
        step = self.step_for("down", "main.ch1")
        with mock.patch.object(
            generating,
            "section_gather_essentials",
            return_value=({"wrote": ["digest"], "skipped": []}, None),
        ) as call:
            self.assertTrue(generating.run_pyramid_step(self.walk, step))

        _args, kwargs = call.call_args
        self.assertTrue(kwargs["require_own"])
        self.assertIn("ascent_text", kwargs)
        self.assertEqual(kwargs["needs"], ["digest", "outline"])

    def test_an_up_step_absorbs(self):
        step = self.step_for("up", "main")
        with mock.patch.object(
            generating, "section_absorb", return_value=True
        ) as call:
            self.assertTrue(generating.run_pyramid_step(self.walk, step))

        section, children = call.call_args[0]
        self.assertEqual(section, step.node.section)
        self.assertEqual([str(child.path_full) for child, _v in children], ["main.ch1"])

    def test_a_refusal_reported_as_a_message_is_not_a_written_step(self):
        step = self.step_for("down", "main.ch1")
        with mock.patch.object(
            generating,
            "section_gather_essentials",
            return_value=(None, "the provider said no"),
        ):
            with self.assertLogs("vault.tools.generating.pyramid", level="WARNING"):
                self.assertFalse(generating.run_pyramid_step(self.walk, step))

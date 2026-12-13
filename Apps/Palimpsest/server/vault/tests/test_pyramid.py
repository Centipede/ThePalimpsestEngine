"""
The essentials pyramid's planning half: what is owed, and in what order.

The report this produces is the whole reason the planning half is separable from
the generating half. Opening the maintenance panel polls it, and **every step it
reports as remaining is one language-model call** that a run would make -- so a
status endpoint that made calls of its own to work out the answer would be the
opposite of useful.

The walk is depth-first, down and then up: a section's own summary is written
from its own text on the way down, and rewritten to stand for its whole subtree
on the way up, which cannot happen until its children are done.
"""

from django.test import TestCase

from vault.tests import factories
from vault.tools.essentials import ABSORBED
from vault.tools.pyramid import PyramidWalk


class ReportTests(TestCase):
    def setUp(self):
        self.book = factories.make_book(sections=2)
        self.root = self.book.sections.get(path_full="main")

    def report(self, **kwargs):
        return PyramidWalk.for_root(self.root, **kwargs).report()

    def test_the_report_makes_no_model_call_and_names_what_it_asked_for(self):
        report = self.report()
        self.assertEqual(report["root"], "main")
        self.assertEqual(report["book"], self.book.machine_name)
        self.assertEqual(report["needs"], ["digest", "outline"])

    def test_a_fresh_book_owes_a_step_for_every_section(self):
        report = self.report()
        self.assertEqual(report["totals"]["sections"], 3)
        self.assertGreater(report["totals"]["steps_remaining"], 0)
        self.assertEqual(report["totals"]["own_done"], 0)

    def test_the_first_step_is_downward(self):
        """
        Down before up: a section's own summary comes from its own text, and
        there is nothing to absorb until the children below it are written.

        It is `down:main.ch1` rather than `down:main` because the root of this
        fixture is a part divider with no paragraphs of its own -- and **a
        section with no text is owed no downward step**. There is nothing to
        summarize; its description comes entirely from absorbing its children,
        on the way up.
        """
        self.assertEqual(self.report()["next_step"], "down:main.ch1")

    def test_a_textless_root_is_owed_an_upward_step_and_no_downward_one(self):
        steps = PyramidWalk.for_root(self.root).itinerary()
        kinds = {(step.kind, step.node.pf) for step in steps}
        self.assertNotIn(("down", "main"), kinds)
        self.assertIn(("up", "main"), kinds)
        self.assertIn(("down", "main.ch1"), kinds)

    def test_the_sections_come_back_in_reading_order_so_depth_indents(self):
        rows = self.report()["sections"]
        self.assertEqual([row["path_full"] for row in rows], ["main", "main.ch1", "main.ch2"])
        # The ltree depth, so the root of a book is 1 rather than 0. The panel
        # indents by the difference from the first row, which is what makes a
        # report rooted at a chapter indent the same way as one rooted at a book.
        depths = [row["depth"] for row in rows]
        self.assertEqual([d - depths[0] for d in depths], [0, 1, 1])

    def test_a_section_with_an_own_digest_is_counted_as_done(self):
        for section in self.book.sections.all():
            factories.make_digest(section, own=True)
        report = self.report()
        self.assertEqual(report["totals"]["own_done"], 3)

    def test_a_legacy_digest_is_reported_as_legacy_and_still_owed(self):
        """
        A digest written before the pyramid: it has prose, so the manifest says
        'digest' and is not wrong, but it was written with no subtree context.
        A run will rewrite it, and the report has to say so or the number of
        remaining steps is a lie.
        """
        chapter = self.book.sections.get(path_full="main.ch1")
        factories.make_digest(chapter)
        factories.make_manifest(chapter, essentials=["digest"])

        row = next(
            r for r in self.report()["sections"] if r["path_full"] == "main.ch1"
        )
        self.assertTrue(row["digest"])
        self.assertTrue(row["legacy"])
        self.assertFalse(row["own_done"])

    def test_a_leaf_is_owed_no_upward_step(self):
        """Nothing beneath it to absorb, so 'children' being 0 is the signal."""
        rows = {r["path_full"]: r for r in self.report()["sections"]}
        self.assertEqual(rows["main.ch1"]["children"], 0)
        self.assertEqual(rows["main"]["children"], 2)

    def test_a_finished_book_owes_nothing(self):
        for section in self.book.sections.all():
            factories.make_digest(section, absorbed=True)
            factories.make_outline(section)
            factories.make_manifest(
                section, essentials=["digest", "outline", ABSORBED]
            )

        report = self.report()
        self.assertEqual(report["totals"]["steps_remaining"], 0)
        self.assertIsNone(report["next_step"])

    def test_force_owes_everything_again(self):
        for section in self.book.sections.all():
            factories.make_digest(section, absorbed=True)
            factories.make_outline(section)
            factories.make_manifest(
                section, essentials=["digest", "outline", ABSORBED]
            )

        report = self.report(force=True)
        self.assertTrue(report["force"])
        self.assertGreater(report["totals"]["steps_remaining"], 0)

    def test_attempts_are_always_zero_from_the_report(self):
        """
        Live attempt counts belong to a running job's own status. The report is
        computed from the database, which does not record them -- so it says 0
        rather than guessing.
        """
        self.assertTrue(all(row["attempts"] == 0 for row in self.report()["sections"]))


class VacuousTests(TestCase):
    def test_a_section_with_no_text_and_no_children_is_vacuous(self):
        """
        It can never be absorbed -- there is nothing to absorb -- so it must
        never be a denominator either, or a book of part dividers reads as
        permanently unfinished.
        """
        book = factories.make_book(sections=1)
        root = book.sections.get(path_full="main")
        divider = factories.make_section(
            book,
            path=f"{str(root.path)}.9",
            path_full="main.divider",
            path_id="divider",
            title="Part the second",
            order_key=9,
        )

        report = PyramidWalk.for_root(root).report()
        row = next(r for r in report["sections"] if r["path_full"] == "main.divider")

        self.assertTrue(row["vacuous"])
        self.assertFalse(row["has_text"])
        self.assertEqual(divider.contents.count(), 0)
        self.assertGreaterEqual(report["totals"]["vacuous"], 1)

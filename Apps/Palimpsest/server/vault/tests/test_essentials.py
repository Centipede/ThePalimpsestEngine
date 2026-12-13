"""
Invalidating an absorbed ancestor.

The essentials pyramid builds each section's summary from its own text and then,
on the way back up, rewrites it to stand for the whole subtree beneath it --
`absorbed_at` records that it has. So **deleting a section's digest makes every
ancestor's absorbed summary a claim about text that is no longer there**, and the
only honest thing to do is stand those claims down.

This is twenty lines of pure database work that lived in a 334-line module full
of model calls, which is why it is here.
"""

from django.test import TestCase

from vault.models import SectionInfoRecord
from vault.tests import factories
from vault.tools import manifests
from vault.tools.essentials import (
    ABSORBED,
    has_own_representation,
    invalidate_absorbed_ancestors,
    section_label,
)


class InvalidationTests(TestCase):
    def setUp(self):
        self.book = factories.make_book(sections=2)
        self.root = self.book.sections.get(path_full="main")
        self.chapter = self.book.sections.get(path_full="main.ch1")

        factories.make_digest(self.root, absorbed=True)
        factories.make_manifest(self.root, essentials=["digest", ABSORBED])

    def root_completed(self):
        return manifests.read_completed(SectionInfoRecord, self.root)["essentials"]

    def test_the_ancestors_absorbed_flag_comes_down(self):
        self.assertIn(ABSORBED, self.root_completed())
        invalidate_absorbed_ancestors(self.chapter, operation="test")
        self.assertNotIn(ABSORBED, self.root_completed())

    def test_the_ancestors_own_digest_flag_survives(self):
        """
        Its own summary is still true -- only the claim to speak for the subtree
        is not. Clearing 'digest' too would make the pyramid rewrite work that
        was never invalidated.
        """
        invalidate_absorbed_ancestors(self.chapter, operation="test")
        self.assertIn("digest", self.root_completed())

    def test_the_section_itself_is_not_an_ancestor_of_itself(self):
        """
        A section's own absorbed flag is the caller's business, not this
        function's: remove_records clears it by listing it, and the pyramid
        clears it by rewriting.
        """
        factories.make_digest(self.chapter, absorbed=True)
        factories.make_manifest(self.chapter, essentials=["digest", ABSORBED])
        invalidate_absorbed_ancestors(self.chapter, operation="test")
        self.assertIn(
            ABSORBED,
            manifests.read_completed(SectionInfoRecord, self.chapter)["essentials"],
        )


class RepresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.book = factories.make_book(sections=1)
        cls.chapter = cls.book.sections.get(path_full="main.ch1")

    def test_a_section_with_no_digest_has_no_own_representation(self):
        self.assertFalse(has_own_representation(self.chapter))

    def test_a_legacy_digest_is_not_an_own_representation(self):
        """
        The distinction the pyramid turns on. A digest written before the
        pyramid existed has prose but no `own_*` copy, and its summary was
        written with no context beyond the section's own paragraphs -- so a run
        has to rewrite it, and the manifest's 'digest' flag cannot say so.
        """
        factories.make_digest(self.chapter)
        self.assertFalse(has_own_representation(self.chapter))

    def test_a_digest_from_the_downward_step_is_an_own_representation(self):
        factories.make_digest(self.chapter, own=True)
        self.assertTrue(has_own_representation(self.chapter))

    def test_the_label_is_the_authors_numbering_and_the_title(self):
        """'Chapter 1 Chapter 1' in the fixture; a real book reads '6.4.3 The impeachment'."""
        self.assertIn("Chapter 1", section_label(self.chapter))

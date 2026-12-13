"""
Locating a quote in the paragraph it was copied from.

The problem this solves: a language model asked for the exact words of a mention
returns something very close to them, having silently normalised a ligature,
dropped a comma, or mis-copied a word. An exact `str.find` then fails and the
reader gets no highlight at all -- so the match has to tolerate small edits
without tolerating so many that it highlights the wrong sentence.
"""

from django.test import SimpleTestCase

from vault.tools.quotes import locate_quote

PARAGRAPH = (
    "and then Mr Hyde arrived on the fourth morning, carrying nothing but a "
    "leather case and a letter of introduction."
)


class LocateQuoteTests(SimpleTestCase):
    def test_an_exact_quote_is_found(self):
        start, end = locate_quote("Mr Hyde arrived", PARAGRAPH)
        self.assertEqual(PARAGRAPH[start:end], "Mr Hyde arrived")

    def test_a_mis_copied_word_is_still_found(self):
        """'forth' for 'fourth' -- the copying error this exists for."""
        start, end = locate_quote(
            "Mr Hyde arrived on the forth morning", PARAGRAPH
        )
        self.assertIn("fourth morning", PARAGRAPH[start:end])

    def test_a_quote_that_is_not_there_is_not_invented(self):
        self.assertIsNone(
            locate_quote("Utterson closed the window", PARAGRAPH)
        )

    def test_an_empty_quote_locates_nothing(self):
        self.assertIsNone(locate_quote("", PARAGRAPH))

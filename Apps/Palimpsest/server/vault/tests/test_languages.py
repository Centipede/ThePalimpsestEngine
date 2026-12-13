"""
Language codes.

The reason this module exists at all, rather than a `langcodes` call: **this
project's data says `dk`**, which is not the ISO code for Danish (`da` is) but is
what is in the column. `langcodes` parses `dk` as the country Denmark and
returns no language, so a Danish book searched through it got the default English
stemmer and found almost nothing. A dictionary covering the library cannot make
that mistake.
"""

from django.test import SimpleTestCase

from vault.tools.languages import language_name, postgres_fts_config


class LanguageTests(SimpleTestCase):
    def test_dk_is_danish(self):
        self.assertEqual(language_name("dk"), "Danish")
        self.assertEqual(postgres_fts_config("dk"), "danish")

    def test_da_is_danish_too(self):
        """The correct ISO code, so a corrected row keeps working."""
        self.assertEqual(postgres_fts_config("da"), "danish")

    def test_en_is_english(self):
        self.assertEqual(postgres_fts_config("en"), "english")

    def test_an_unknown_code_is_returned_as_itself(self):
        """
        Not an error and not 'Unknown': the code is the best name there is for a
        language nobody has added yet, and it is what a reader would recognise.
        """
        self.assertEqual(language_name("zz"), "zz")

    def test_an_unknown_code_falls_back_to_simple(self):
        """
        'simple' rather than 'english': stemming unknown text with English rules
        would mangle it, while 'simple' just lowercases and splits.
        """
        self.assertEqual(postgres_fts_config("zz"), "simple")

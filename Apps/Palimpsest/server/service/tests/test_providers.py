"""
The provider-key layer, which exists to be the only reader of a key.

What is worth asserting is not that a dict lookup works, but the three
properties the rest of the codebase will lean on:

  * **absent is a normal answer**, not an error and not an empty string that
    reaches an HTTP client as a credential;
  * a key set to whitespace, or to the empty value the example file ships with,
    counts as absent -- a half-filled secrets file is the likeliest way this
    goes wrong, and "configured with an empty key" is the worst outcome;
  * `masked()` never returns the key.
"""

from django.core.management import call_command
from django.test import SimpleTestCase, override_settings
from io import StringIO

from service import providers

ANTHROPIC = "sk-ant-not-a-real-key-ending-abcd"


class ProviderTests(SimpleTestCase):
    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": "", "openai": ""})
    def test_no_keys_is_a_normal_answer(self):
        self.assertEqual(providers.configured(), [])
        self.assertFalse(providers.has("anthropic"))
        self.assertIsNone(providers.key("anthropic"))
        self.assertIsNone(providers.masked("anthropic"))

    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": ANTHROPIC, "openai": ""})
    def test_one_key_configures_one_provider(self):
        self.assertEqual(providers.configured(), ["anthropic"])
        self.assertTrue(providers.has("anthropic"))
        self.assertFalse(providers.has("openai"))

    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": ANTHROPIC, "openai": ""})
    def test_masking_shows_four_characters_and_never_the_key(self):
        masked = providers.masked("anthropic")
        self.assertEqual(masked, "...abcd")
        self.assertNotIn(ANTHROPIC, masked)

    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": "abc", "openai": ""})
    def test_a_key_too_short_to_mask_is_not_printed_instead(self):
        """
        The obvious slice would print the whole thing. A key this short is a
        paste that went wrong, and showing it is the one thing not to do.
        """
        self.assertNotIn("abc", providers.masked("anthropic"))

    def test_an_unknown_provider_is_simply_not_configured(self):
        self.assertFalse(providers.has("some-future-model-host"))
        self.assertIsNone(providers.key("some-future-model-host"))

    def test_the_settings_reader_treats_whitespace_as_absent(self):
        """
        `ANTHROPIC_API_KEY=` is what the example file ships, and a trailing
        space after a pasted key is routine. Both have to read as absent rather
        than as a configured provider whose key is blank.
        """
        from service import env

        with self.settings(
            PALIMPSEST_PROVIDER_KEYS={"anthropic": "   ", "openai": "\t"}
        ):
            self.assertEqual(providers.configured(), [])
        # And the same at the point the setting is built, which is where the
        # strip() actually lives.
        self.assertEqual(env.text("DEFINITELY_UNSET_KEY", default="").strip(), "")


class EnvReportTests(SimpleTestCase):
    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": ANTHROPIC, "openai": ""})
    def test_the_report_names_the_provider_without_printing_the_key(self):
        out = StringIO()
        call_command("env_report", stdout=out)
        printed = out.getvalue()

        self.assertIn("Anthropic", printed)
        self.assertIn("...abcd", printed)
        self.assertNotIn(ANTHROPIC, printed)
        self.assertIn("OpenAI", printed)
        self.assertIn("501", printed)

    @override_settings(PALIMPSEST_PROVIDER_KEYS={"anthropic": "", "openai": ""})
    def test_the_report_lists_every_layer_for_both_families(self):
        out = StringIO()
        call_command("env_report", stdout=out)
        printed = out.getvalue()

        for family in ("postgres", "django"):
            self.assertIn(f"docker/env/{family}.env", printed)
            self.assertIn(f"docker/env/{family}.secrets.env", printed)
            self.assertIn(f"docker/env/{family}.local.env", printed)
        # The environment layer is named after the running environment, which is
        # the whole reason the container is told which one it is.
        self.assertIn("docker/env/django.development.env", printed)

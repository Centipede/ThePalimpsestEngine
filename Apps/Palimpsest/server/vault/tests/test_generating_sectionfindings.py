"""
Section-level findings: two passes, three variants, and one honest flag.

What is worth testing here is not the writing but the bookkeeping around it. The
facet's manifest flag means **every enabled variant ran without error**, and the
whole phase turns on that sentence being true: a variant that found nothing is
done, a variant that failed is not, and a facet where one of three failed must
not look like a facet that had nothing to report.

The other half is the stored schemas. They were written for a library that
enforced neither `required` nor `additionalProperties`, and the provider's strict
mode enforces both, so they are normalised on the way out rather than rejected.
"""

from unittest import mock

from django.test import TestCase

from service import answering
from service.tests.provider import WITH_KEY, Asked, NoProviderCalls
from vault.models import FindingOccurrence, SectionInfoRecord
from vault.tests import factories
from vault.tools import manifests
from vault.tools.generating import sectionfindings as generating

PROSE = "The chapter turns on a single argument about free will."


class SchemaShapeTests(TestCase):
    """The pure half: what a stored facet schema becomes on the way to a call."""

    def test_a_bare_properties_map_is_read_as_one(self):
        self.assertEqual(
            generating.schema_properties({"name": {"type": "string"}}),
            {"name": {"type": "string"}},
        )

    def test_a_whole_json_schema_is_read_as_its_properties(self):
        self.assertEqual(
            generating.schema_properties(
                {"type": "object", "properties": {"name": {"type": "string"}}}
            ),
            {"name": {"type": "string"}},
        )

    def test_nothing_usable_reads_as_none(self):
        for schema in (None, {}, {"type": "string"}, "not a schema"):
            with self.subTest(schema=schema):
                self.assertIsNone(generating.schema_properties(schema))

    def test_every_key_becomes_required_and_nothing_else_allowed(self):
        """
        Strict structured output demands both, at every level. A schema written
        before strict mode would otherwise be refused by the provider rather
        than by us.
        """
        strict = generating.strict_object(
            {"name": {"type": "string"}, "year": {"type": "integer"}}
        )
        self.assertEqual(sorted(strict["required"]), ["name", "year"])
        self.assertFalse(strict["additionalProperties"])

    def test_a_nested_object_is_made_strict_too(self):
        strict = generating.strict_object(
            {
                "where": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                }
            }
        )
        inner = strict["properties"]["where"]
        self.assertEqual(inner["required"], ["city"])
        self.assertFalse(inner["additionalProperties"])

    def test_the_objects_inside_an_array_are_made_strict_too(self):
        strict = generating.strict_object(
            {
                "people": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}},
                    },
                }
            }
        )
        items = strict["properties"]["people"]["items"]
        self.assertEqual(items["required"], ["name"])
        self.assertFalse(items["additionalProperties"])

    def test_a_keyword_strict_mode_refuses_is_dropped(self):
        """
        `format`, `minItems` and their kind constrain values rather than shape.
        Strict mode refuses unknown keywords outright rather than ignoring them,
        and these schemas were written where everything was accepted.
        """
        strict = generating.strict_object(
            {
                "dates": {
                    "type": "array",
                    "items": {"type": "string", "format": "date"},
                    "minItems": 1,
                }
            }
        )
        dates = strict["properties"]["dates"]
        self.assertNotIn("minItems", dates)
        self.assertNotIn("format", dates["items"])
        self.assertEqual(dates["items"], {"type": "string"})

    def test_a_tuple_written_as_prefix_items_becomes_an_array_of_its_type(self):
        """
        The live failure, exactly: `interval_years` is `[start, end]` as
        `prefixItems`, which leaves no `items` at all -- and an array with no
        `items` is refused by the provider, not ignored. A homogeneous tuple
        says the same thing as an array of that type, minus the length.
        """
        strict = generating.strict_object(
            {
                "interval_years": {
                    "type": "array",
                    "items": {
                        "type": "array",
                        "minItems": 2,
                        "maxItems": 2,
                        "prefixItems": [{"type": "integer"}, {"type": "integer"}],
                    },
                }
            }
        )
        inner = strict["properties"]["interval_years"]["items"]
        self.assertEqual(inner, {"type": "array", "items": {"type": "integer"}})

    def test_a_mixed_tuple_becomes_text_and_says_so(self):
        with self.assertLogs(
            "vault.tools.generating.sectionfindings", level="WARNING"
        ) as logged:
            strict = generating.strict_object(
                {
                    "pair": {
                        "type": "array",
                        "prefixItems": [{"type": "integer"}, {"type": "string"}],
                    }
                }
            )

        self.assertEqual(strict["properties"]["pair"]["items"], {"type": "string"})
        self.assertIn("no usable item type", "\n".join(logged.output))

    def test_a_property_with_no_type_is_inferred_rather_than_refused(self):
        strict = generating.strict_object(
            {
                "where": {"properties": {"city": {"type": "string"}}},
                "years": {"items": {"type": "integer"}},
                "note": {"title": "Note"},
            }
        )
        self.assertEqual(strict["properties"]["where"]["type"], "object")
        self.assertEqual(strict["properties"]["years"]["type"], "array")
        self.assertEqual(strict["properties"]["note"]["type"], "string")

    def test_the_branches_of_an_any_of_are_made_strict_too(self):
        strict = generating.strict_object(
            {
                "either": {
                    "anyOf": [
                        {"type": "object", "properties": {"a": {"type": "string"}}},
                        {"type": "string"},
                    ]
                }
            }
        )
        first = strict["properties"]["either"]["anyOf"][0]
        self.assertEqual(first["required"], ["a"])
        self.assertFalse(first["additionalProperties"])

    def test_few_and_many_ask_for_a_list_and_one_does_not(self):
        properties = {"name": {"type": "string"}}
        for variant in ("few", "many"):
            with self.subTest(variant=variant):
                shape = generating.variant_schema(variant, properties)
                self.assertEqual(list(shape), ["findings"])
                self.assertEqual(shape["findings"]["type"], "array")
        self.assertEqual(
            list(generating.variant_schema("one", properties)), ["name"]
        )


@WITH_KEY
class SectionFindingsTestCase(NoProviderCalls, TestCase):
    def setUp(self):
        super().setUp()
        self.book = factories.make_book(sections=1, paragraphs_per_section=2)
        self.section = self.book.sections.get(path_full="main.ch1")
        self.facet = factories.make_facet(
            query_section_one={"en": "What is this section mainly about?"},
            query_section_few={"en": "Which people matter here?"},
            query_section_many={"en": "Name everyone mentioned."},
            schema_section_one={"name": {"type": "string"}},
            schema_section_few={"name": {"type": "string"}},
            schema_section_many={"name": {"type": "string"}},
        )
        self.application = factories.make_facet_application(
            self.facet,
            book=self.book,
            use_section_one=True,
            use_section_few=False,
            use_section_many=False,
            use_content_all=False,
        )

    def answering_with(self, answers=None, raises=None, fail_on=None):
        """
        `answers` maps a schema's first key to the answer for that call, so the
        prose pass and each variant can be answered differently. `fail_on` is a
        key whose call raises instead.
        """
        answers = answers or {}
        calls = []

        def answer(prompt, instruction, properties, model=None, name="answer"):
            key = next(iter(properties))
            calls.append((name, key))
            if raises is not None:
                raise raises
            if fail_on is not None and key == fail_on:
                raise RuntimeError("the provider said no")
            if key == "analysis":
                return {"analysis": answers.get("analysis", PROSE)}
            if key == "findings":
                return {"findings": answers.get("findings", [{"name": "Mr Hyde"}])}
            return answers.get("one", {"name": "Mr Hyde"})

        patcher = mock.patch.object(answering, "answer_object", answer)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def flags(self):
        return manifests.read_completed(SectionInfoRecord, self.section)["facets"]

    def log(self):
        record = self.section.inforecords.get(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        )
        return record.content_js["log"][-1]


class SelectionTests(SectionFindingsTestCase):
    def test_a_facet_with_a_section_variant_is_owed_work(self):
        owed = generating.section_facets_for(self.section, ["people"])
        self.assertEqual([facet.machine_name_plural for facet, _app in owed], ["people"])

    def test_a_facet_with_no_section_variant_enabled_is_not(self):
        """Which is every facet in the live library in December 2026."""
        self.application.use_section_one = False
        self.application.save(update_fields=["use_section_one"])

        self.assertEqual(generating.section_facets_for(self.section, ["people"]), [])

    def test_an_already_flagged_facet_is_not_asked_again(self):
        factories.make_manifest(self.section, facets=["people"])
        self.assertEqual(generating.section_facets_for(self.section, ["people"]), [])

    def test_force_asks_again_anyway(self):
        factories.make_manifest(self.section, facets=["people"])
        owed = generating.section_facets_for(self.section, ["people"], force=True)
        self.assertEqual(len(owed), 1)

    def test_a_variant_with_no_query_in_this_language_is_not_enabled(self):
        self.facet.query_section_one = {"da": "Hvad handler afsnittet om?"}
        self.facet.save(update_fields=["query_section_one"])

        self.assertEqual(
            generating.enabled_variants(self.facet, self.application, "en"), []
        )

    def test_a_facet_whose_application_is_disabled_is_not_owed_work(self):
        self.application.disable = True
        self.application.save(update_fields=["disable"])

        self.assertEqual(generating.section_facets_for(self.section, ["people"]), [])


class PassTests(SectionFindingsTestCase):
    def test_the_prose_pass_comes_first_and_the_structured_pass_reads_it(self):
        calls = self.answering_with()

        result, error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertIsNone(error)
        self.assertEqual([key for _name, key in calls], ["analysis", "name"])
        self.assertEqual(result["variants"], ["one"])
        occurrence = FindingOccurrence.objects.get()
        self.assertEqual(occurrence.scope, FindingOccurrence.Scope.SECTION)
        self.assertIsNone(occurrence.in_block_id)
        self.assertEqual(occurrence.subquery_tag, "section_one")
        self.assertEqual(occurrence.name, "Mr Hyde")
        self.assertEqual(self.flags(), ["people"])

    def test_each_enabled_variant_is_asked_and_tagged_separately(self):
        self.application.use_section_few = True
        self.application.use_section_many = True
        self.application.save(update_fields=["use_section_few", "use_section_many"])
        calls = self.answering_with(
            answers={"findings": [{"name": "Hyde"}, {"name": "Utterson"}]}
        )

        result, _error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertEqual(len(calls), 4)  # prose, then one/few/many
        self.assertEqual(result["variants"], ["one", "few", "many"])
        self.assertEqual(
            sorted(
                FindingOccurrence.objects.values_list("subquery_tag", flat=True)
            ),
            ["section_few", "section_few", "section_many", "section_many", "section_one"],
        )

    def test_a_variant_with_no_schema_stores_the_prose_itself(self):
        self.facet.schema_section_one = None
        self.facet.save(update_fields=["schema_section_one"])
        calls = self.answering_with()

        with self.assertLogs(
            "vault.tools.generating.sectionfindings", level="WARNING"
        ):
            result, _error = generating.section_find_facets(
                self.section, self.facet, self.application
            )

        self.assertEqual([key for _name, key in calls], ["analysis"])
        self.assertEqual(FindingOccurrence.objects.get().description, PROSE)
        self.assertTrue(result["settled"])

    def test_the_section_text_is_numbered_from_one(self):
        """The outline's addressing, so a quote can be traced back."""
        calls = self.answering_with()
        del calls
        text = generating.section_text(self.section)
        self.assertIn("Paragraph 1:", text)
        self.assertIn("Paragraph 2:", text)
        self.assertNotIn("Paragraph 0:", text)

    def test_the_queries_of_the_enabled_variants_are_what_is_asked(self):
        self.application.use_section_many = True
        self.application.save(update_fields=["use_section_many"])
        variants = generating.enabled_variants(self.facet, self.application, "en")

        prompt = generating.build_prose_prompt(self.section, variants)

        self.assertIn("One central finding: What is this section mainly about?", prompt)
        self.assertIn("Many tag-like findings: Name everyone mentioned.", prompt)
        self.assertNotIn("A few central findings", prompt)


class FlagTests(SectionFindingsTestCase):
    def test_a_variant_that_found_nothing_is_a_completed_variant(self):
        """A chapter may genuinely contain none of what was asked for."""
        self.application.use_section_one = False
        self.application.use_section_few = True
        self.application.save(update_fields=["use_section_one", "use_section_few"])
        self.answering_with(answers={"findings": []})

        result, error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertIsNone(error)
        self.assertEqual(result["created"], 0)
        self.assertTrue(result["settled"])
        self.assertEqual(self.flags(), ["people"])

    def test_one_failed_variant_leaves_the_facet_unflagged(self):
        """
        The sentence the flag stands for. Without this a half-failed facet looks
        exactly like one that had nothing to report, and nothing ever retries it.
        """
        self.application.use_section_few = True
        self.application.save(update_fields=["use_section_few"])
        self.answering_with(fail_on="findings")

        result, error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertIsNone(error)  # the facet ran; one variant of it did not
        self.assertEqual(result["variants"], ["one"])
        self.assertFalse(result["settled"])
        self.assertEqual(self.flags(), [])
        self.assertIn("Structured extraction failed", self.log()["errors"][0])
        # And what did work is kept.
        self.assertEqual(FindingOccurrence.objects.count(), 1)

    def test_a_failed_prose_pass_writes_nothing_and_flags_nothing(self):
        self.answering_with(fail_on="analysis")

        result, error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertIsNone(result)
        self.assertIn("Prose analysis", error)
        self.assertFalse(FindingOccurrence.objects.exists())
        self.assertEqual(self.flags(), [])

    def test_an_empty_prose_answer_is_a_failure_not_a_silence(self):
        self.answering_with(answers={"analysis": "   "})

        result, error = generating.section_find_facets(
            self.section, self.facet, self.application
        )

        self.assertIsNone(result)
        self.assertIn("No prose analysis", error)
        self.assertEqual(self.flags(), [])

    def test_the_slice_deadline_is_not_turned_into_a_message(self):
        from service.runner.loop import SliceTimeout

        self.answering_with(raises=SliceTimeout("slice exceeded its budget"))
        with self.assertRaises(SliceTimeout):
            generating.section_find_facets(
                self.section, self.facet, self.application
            )


class LeftoverTests(SectionFindingsTestCase):
    def test_leftover_section_level_findings_go_before_new_ones_land(self):
        """
        The facet is not flagged, so what is stored for it is the debris of a
        half-finished run -- and writing is a create(), so without this they
        accumulate on every attempt.
        """
        stale = generating.write_occurrence(
            self.section, self.facet, "one", extracted={"name": "Stale"}
        )
        self.answering_with()

        generating.section_find_facets(self.section, self.facet, self.application)

        self.assertFalse(FindingOccurrence.objects.filter(pk=stale.pk).exists())
        self.assertEqual(
            list(FindingOccurrence.objects.values_list("name", flat=True)), ["Mr Hyde"]
        )

    def test_a_block_level_finding_of_the_same_facet_survives(self):
        """
        An exact scope match, not "everything that is not section level": the
        two phases are different work and neither may clear the other's rows.
        """
        _context, occurrence = factories.make_finding(self.section, self.facet)
        self.answering_with()

        generating.section_find_facets(self.section, self.facet, self.application)

        self.assertTrue(FindingOccurrence.objects.filter(pk=occurrence.pk).exists())

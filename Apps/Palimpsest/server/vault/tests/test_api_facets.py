"""
The facet editor's "Populate using LLM" button.

The only endpoint in `vault` that asks a language model inside the request, and
the reason it may is that there is nothing to queue: the records it writes are
the facet's own fields and the person who pressed the button is watching them
appear.

What is actually worth testing is restraint. The button exists to be pressed
early and often, so it must be cheap to press twice and it must never overwrite
a prompt somebody has edited by hand -- which is the one failure that would make
a facet maintainer stop trusting it.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from service import answering
from service.tests.provider import WITH_KEY, NoProviderCalls
from vault.models import Book, FacetQuery
from vault.tests import factories
from vault.tools.generating import facetqueries

def book_in(book, language):
    """`make_book` fixes the language at creation, so set it afterwards."""
    book.language = language
    book.save(update_fields=["language"])
    return book


DRAFTED = {
    "query_block": "Nævn hver person i dette afsnit.",
    "query_section_one": "Den mest centrale person i kapitlet, udførligt.",
    "query_section_few": "De 3-5 vigtigste personer i kapitlet.",
    "query_section_many": "Alle personer nævnt i kapitlet, som nøgleord.",
}


@WITH_KEY
class PopulateTests(NoProviderCalls, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.curator = get_user_model().objects.create_user(
            username="curator", password="x", is_staff=True
        )

    def setUp(self):
        super().setUp()
        self.facet = factories.make_facet(
            prose_description="A person: anybody named in the text."
        )
        book_in(factories.make_book(machine_name="danish-book", sections=1), "dk")
        self.client = APIClient()
        self.client.force_authenticate(user=self.curator)
        self.url = reverse("facet-query-populate", kwargs={"pk": self.facet.pk})

    def answering_with(self, answer=None, raises=None):
        calls = []

        def answer_object(prompt, instruction, properties, model=None, name="answer"):
            calls.append({"prompt": prompt, "instruction": instruction, "asked": list(properties)})
            if raises is not None:
                raise raises
            return {
                field: (answer or DRAFTED).get(field, f"drafted {field}")
                for field in properties
            }

        patcher = mock.patch.object(answering, "answer_object", answer_object)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_it_drafts_all_four_for_every_language_the_library_holds(self):
        calls = self.answering_with()

        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(calls[0]["asked"]), sorted(facetqueries.QUERY_FIELDS))
        self.facet.refresh_from_db()
        self.assertEqual(self.facet.query_block["dk"], DRAFTED["query_block"])
        self.assertEqual(
            self.facet.query_section_many["dk"], DRAFTED["query_section_many"]
        )
        # And it answers with the facet, which is what the editor replaces.
        self.assertEqual(response.json()["id"], self.facet.pk)

    def test_the_prose_description_is_the_prompt(self):
        calls = self.answering_with()
        self.client.post(self.url, {}, format="json")
        self.assertEqual(calls[0]["prompt"], self.facet.prose_description)
        self.assertIn("Danish", calls[0]["instruction"])

    def test_a_hand_written_prompt_is_never_replaced(self):
        """
        The restraint that makes the button safe. The old server asked for all
        four whenever *any* was missing and wrote all four back, so one gap cost
        you an edited prompt.
        """
        self.facet.query_block = {"dk": "Min egen formulering."}
        self.facet.save(update_fields=["query_block"])
        calls = self.answering_with()

        self.client.post(self.url, {}, format="json")

        self.assertNotIn("query_block", calls[0]["asked"])
        self.facet.refresh_from_db()
        self.assertEqual(self.facet.query_block["dk"], "Min egen formulering.")
        self.assertEqual(
            self.facet.query_section_one["dk"], DRAFTED["query_section_one"]
        )

    def test_a_facet_with_nothing_missing_costs_no_call(self):
        for field in facetqueries.QUERY_FIELDS:
            setattr(self.facet, field, {"dk": "allerede skrevet"})
        self.facet.save()
        calls = self.answering_with()

        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [])

    def test_one_call_per_language(self):
        book_in(factories.make_book(machine_name="english-book", abbrev="EB", sections=1), "en")
        calls = self.answering_with()

        self.client.post(self.url, {}, format="json")

        self.assertEqual(len(calls), 2)
        said = " ".join(call["instruction"] for call in calls)
        self.assertIn("Danish", said)
        self.assertIn("English", said)

    def test_a_language_that_fails_leaves_the_others_written(self):
        book_in(factories.make_book(machine_name="english-book", abbrev="EB", sections=1), "en")
        calls = []

        def answer_object(prompt, instruction, properties, model=None, name="answer"):
            calls.append(instruction)
            if "English" in instruction:
                raise RuntimeError("the provider said no")
            return {field: DRAFTED[field] for field in properties}

        with mock.patch.object(answering, "answer_object", answer_object):
            with self.assertLogs(
                "vault.tools.generating.facetqueries", level="WARNING"
            ):
                response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.facet.refresh_from_db()
        self.assertEqual(self.facet.query_block["dk"], DRAFTED["query_block"])
        self.assertNotIn("en", self.facet.query_block)
        self.assertEqual(len(response.json()["populate_errors"]), 1)

    def test_every_language_failing_is_a_502_rather_than_an_unchanged_facet(self):
        self.answering_with(raises=RuntimeError("the provider said no"))

        with self.assertLogs("vault.tools.generating.facetqueries", level="WARNING"):
            response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 502)
        self.assertIn("No queries could be drafted", response.json()["error"])
        self.facet.refresh_from_db()
        self.assertFalse(self.facet.query_block)

    def test_no_prose_description_is_a_400(self):
        self.facet.prose_description = "   "
        self.facet.save(update_fields=["prose_description"])
        calls = self.answering_with()

        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("prose description", response.json()["error"])
        self.assertEqual(calls, [])

    def test_no_provider_is_a_503_not_a_bad_request(self):
        """Not this facet's fault, and not something the editor can fix."""
        self.answering_with(
            raises=answering.ProviderUnavailable("no key is configured")
        )

        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 503)

    def test_a_stranger_cannot_press_the_button(self):
        self.assertEqual(
            APIClient().post(self.url, {}, format="json").status_code, 401
        )

    def test_a_language_with_no_books_is_not_drafted_for(self):
        """
        The languages come from the library, not from a list somebody typed: a
        facet is drafted for the books that exist.
        """
        Book.objects.all().delete()
        calls = self.answering_with()

        response = self.client.post(self.url, {}, format="json")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(calls, [])

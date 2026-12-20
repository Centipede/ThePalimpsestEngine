"""
The library reporting the reader's own material.

`/book/<mn>/structure/?qas=1&conversations=1&studynotes=1` is the one request in
the Vue app that crosses the two apps: TableOfContents.vue asks for it on every
book open, and the three keys are what put a badge on a chapter.

These tests live on the study side on purpose. The endpoint is vault's, but the
fixtures and the expectations are about a reader's material, and keeping them
here leaves vault's own suite with no import of `study` -- the same one-way rule
the apps themselves follow.

What is checked, in order of how easily it breaks:

  * the null/list distinction, which is the old payload contract;
  * that only this reader's material is reported, and only the kinds that belong
    to a book (talk-with-book conversations, uncanned questions);
  * **the query count**, which is the property a payload diff cannot see. The
    numbers are exact and are asserted again against a bigger book, because a
    cost that grew from constant to one-per-section still satisfies "fewer than
    fifty".
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import Conversation
from study.tests import factories
from vault.tests import factories as library

#: Everything the table of contents asks for, study keys included. This is the
#: real request string from TableOfContents.vue.
FULL = {
    "tree_depth": "5",
    "qas": "1",
    "conversations": "1",
    "studynotes": "1",
    "ref_title": "1",
    "pageinfo": "1",
    "path_coded": "1",
    "pm": "1",
}


class StructureReferencesTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.other = get_user_model().objects.create_user(username="other", password="x")
        cls.book = library.make_book(sections=2)
        cls.chapter = cls.book.sections.get(path_full="main.ch1")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def url(self, book=None):
        return reverse(
            "book-structure", kwargs={"bookmn": (book or self.book).machine_name}
        )

    def sections(self, payload):
        """Every section of the first flow's tree, flattened."""
        found = []

        def walk(nodes):
            for node in nodes or []:
                found.append(node)
                walk(node.get("subsections"))

        walk([payload["flows"][0]["tree"]])
        return found

    def section(self, payload, path_full):
        return next(
            node for node in self.sections(payload) if node["path_full"] == path_full
        )


class TheKeysThemselves(StructureReferencesTestCase):
    def test_unasked_for_they_are_null_on_the_book_and_on_every_section(self):
        """
        Null, not absent and not []. The frontend reads null as "no badge", and
        a payload diff against the old server would show either change.
        """
        payload = self.client.get(self.url(), {"tree_depth": "5"}).json()

        for key in ("question_answers", "conversations", "studynotes"):
            with self.subTest(key=key):
                self.assertIsNone(payload["book"][key])
                for node in self.sections(payload):
                    self.assertIsNone(node[key])

    def test_asked_for_with_nothing_to_report_they_are_empty_lists(self):
        payload = self.client.get(self.url(), FULL).json()

        for key in ("question_answers", "conversations", "studynotes"):
            with self.subTest(key=key):
                self.assertEqual(payload["book"][key], [])
                self.assertEqual(self.section(payload, "main.ch1")[key], [])

    def test_a_note_is_reported_on_the_section_it_points_at(self):
        note = factories.make_note(self.user, title="On chapter one")
        factories.make_note_ref(note, section=self.chapter)

        payload = self.client.get(self.url(), FULL).json()

        self.assertEqual(len(self.section(payload, "main.ch1")["studynotes"]), 1)
        self.assertEqual(self.section(payload, "main.ch2")["studynotes"], [])

    def test_a_note_pointing_at_the_book_is_reported_on_the_book(self):
        note = factories.make_note(self.user)
        factories.make_note_ref(note, book=self.book)

        payload = self.client.get(self.url(), FULL).json()

        self.assertEqual(len(payload["book"]["studynotes"]), 1)

    def test_ref_title_carries_the_parent_title(self):
        """
        The badge shows the note's name, so the reference has to carry it. With
        ?ref_title=0 the key is present and null.
        """
        note = factories.make_note(self.user, title="On chapter one")
        factories.make_note_ref(note, section=self.chapter)

        with_title = self.client.get(self.url(), FULL).json()
        self.assertEqual(
            self.section(with_title, "main.ch1")["studynotes"][0]["title"],
            "On chapter one",
        )

        without = dict(FULL, ref_title="0")
        plain = self.client.get(self.url(), without).json()
        self.assertIsNone(self.section(plain, "main.ch1")["studynotes"][0]["title"])

    def test_another_readers_material_is_not_reported(self):
        theirs = factories.make_note(self.other, title="Theirs")
        factories.make_note_ref(theirs, section=self.chapter)

        payload = self.client.get(self.url(), FULL).json()

        self.assertEqual(self.section(payload, "main.ch1")["studynotes"], [])

    def test_a_question_is_reported_unless_it_is_canned(self):
        """
        Canned material is the library's own supplied questions. It is readable
        on its own endpoint and must not be counted as the reader's.
        """
        mine = factories.make_question_answer(self.user)
        factories.make_question_answer_ref(mine, section=self.chapter)
        canned = factories.make_question_answer(self.user, is_canned=True)
        factories.make_question_answer_ref(canned, section=self.chapter)

        payload = self.client.get(self.url(), FULL).json()

        reported = self.section(payload, "main.ch1")["question_answers"]
        self.assertEqual(len(reported), 1)

    def test_only_talk_with_book_conversations_are_reported(self):
        """A plain chat is not about a particular chapter."""
        about_book = factories.make_conversation(self.user)
        factories.make_conversation_ref(about_book, section=self.chapter)
        chat = factories.make_conversation(self.user, goal=Conversation.Goal.CHAT)
        factories.make_conversation_ref(chat, section=self.chapter)

        payload = self.client.get(self.url(), FULL).json()

        self.assertEqual(len(self.section(payload, "main.ch1")["conversations"]), 1)

    def test_an_unauthenticated_caller_gets_nothing_rather_than_everything(self):
        """
        The endpoint needs a token, so this cannot be reached in practice. It is
        asserted anyway because the alternative failure -- a null user matching
        rows whose owner is also null -- would serve one reader's notes to
        another.
        """
        note = factories.make_note(self.user)
        factories.make_note_ref(note, section=self.chapter)
        self.assertEqual(APIClient().get(self.url(), FULL).status_code, 401)


class TheCostOfTheKeys(StructureReferencesTestCase):
    """
    The query counts, exact on purpose.

    The table of contents without the study keys is 13 queries, asserted in
    vault/tests/test_api_structure.py. These are the same request with the three
    keys added: three prefetches for the book and three for the sections.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        note = factories.make_note(cls.user)
        factories.make_note_ref(note, section=cls.chapter)
        qa = factories.make_question_answer(cls.user)
        factories.make_question_answer_ref(qa, section=cls.chapter)
        conversation = factories.make_conversation(cls.user)
        factories.make_conversation_ref(conversation, section=cls.chapter)

    def test_the_full_toc_with_study_keys_costs_a_bounded_number_of_queries(self):
        with self.assertNumQueries(19):
            self.assertEqual(self.client.get(self.url(), FULL).status_code, 200)

    def test_a_bigger_book_costs_the_same(self):
        """
        The one that matters. Serializing these keys without the view's
        prefetches is one query per section per kind, and a two-chapter fixture
        would not show it.
        """
        big = library.make_book(machine_name="big-book", abbrev="BB", sections=6)
        chapter = big.sections.get(path_full="main.ch3")
        note = factories.make_note(self.user)
        factories.make_note_ref(note, section=chapter)

        with self.assertNumQueries(19):
            self.assertEqual(self.client.get(self.url(big), FULL).status_code, 200)

    def test_more_of_the_readers_own_material_costs_the_same(self):
        note = factories.make_note(self.user, title="Another")
        for section in self.book.sections.all():
            factories.make_note_ref(note, section=section)

        with self.assertNumQueries(19):
            self.assertEqual(self.client.get(self.url(), FULL).status_code, 200)

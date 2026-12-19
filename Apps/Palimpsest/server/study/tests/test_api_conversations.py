"""
Conversations, their turns and their references.

Half of this surface needs a language model and answers 501. What is tested here
is the half that does not: reading a conversation back whole, renaming it,
editing a turn's caption, pinning a reference.
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import Conversation, ConversationTurn
from study.tests import factories
from vault.tests import factories as library


class ConversationTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.other = get_user_model().objects.create_user(username="other", password="x")
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


class ConversationReadTests(ConversationTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conversation = factories.make_conversation(cls.user)
        cls.turn = factories.make_turn(cls.conversation)
        factories.make_conversation_ref(cls.conversation, section=cls.section)

    def detail_url(self, conversation=None):
        return reverse(
            "conversation-detail",
            kwargs={"pk": (conversation or self.conversation).pk},
        )

    def test_a_conversation_comes_with_its_turns_and_references(self):
        """
        SectionDetailView.vue reads both from the one response; it does not
        fetch turns separately.
        """
        payload = self.client.get(self.detail_url()).json()
        self.assertEqual(len(payload["turns"]), 1)
        self.assertEqual(len(payload["references"]), 1)

    def test_an_empty_query_is_absent_rather_than_empty(self):
        """
        The frontend tests for the key's presence to decide whether there is a
        corpus to re-open. A stored {} must not arrive as a present-but-empty
        graph. See study/serializers/queries.py.
        """
        payload = self.client.get(self.detail_url()).json()
        self.assertNotIn("query_latest", payload)
        self.assertNotIn("query", payload["turns"][0])

    def test_a_real_query_is_served(self):
        self.conversation.query_latest = {"op_kind": "picking"}
        self.conversation.save(update_fields=["query_latest"])
        payload = self.client.get(self.detail_url()).json()
        self.assertEqual(payload["query_latest"], {"op_kind": "picking"})

    def test_another_readers_conversation_is_a_404(self):
        theirs = factories.make_conversation(self.other)
        self.assertEqual(self.client.get(self.detail_url(theirs)).status_code, 404)

    def test_the_title_can_be_renamed(self):
        """WorkspaceHeader.vue's saveTitle."""
        response = self.client.patch(
            self.detail_url(), {"title": "Renamed"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.title, "Renamed")

    def test_renaming_leaves_the_turns_and_references_alone(self):
        self.client.patch(self.detail_url(), {"title": "Renamed"}, format="json")
        self.assertEqual(self.conversation.turns.count(), 1)
        self.assertEqual(self.conversation.references.count(), 1)

    def test_turns_cannot_be_written_through_the_conversation(self):
        """
        An answer is a record of what was said. Nesting turns writably would let
        a client post an answer the system never produced.
        """
        self.client.patch(
            self.detail_url(),
            {"turns": [{"question": "Forged", "answer": "Forged"}]},
            format="json",
        )
        self.assertEqual(self.conversation.turns.count(), 1)
        self.assertFalse(ConversationTurn.objects.filter(question="Forged").exists())


class ConversationTurnTests(ConversationTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conversation = factories.make_conversation(cls.user)
        cls.turn = factories.make_turn(cls.conversation)

    def test_a_caption_can_be_patched(self):
        """
        WorkspaceFoldableSection.vue PATCHes question_note or answer_note when a
        reader edits the caption of a folded turn. With the summarizing
        endpoints at 501, this is the whole feature that remains.
        """
        response = self.client.patch(
            reverse("conversationturn-detail", kwargs={"pk": self.turn.pk}),
            {"answer_note": "No one could say."},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.turn.refresh_from_db()
        self.assertEqual(self.turn.answer_note, "No one could say.")

    def test_another_readers_turn_is_a_404(self):
        theirs = factories.make_turn(factories.make_conversation(self.other))
        url = reverse("conversationturn-detail", kwargs={"pk": theirs.pk})
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_a_turn_cannot_be_added_to_another_readers_conversation(self):
        """
        The queryset filter does not cover this: a create names a conversation
        that was never fetched through it.
        """
        theirs = factories.make_conversation(self.other)
        response = self.client.post(
            reverse("conversationturn-list"),
            {"of_conversation": theirs.pk, "question": "q", "answer": "a"},
            format="json",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(theirs.turns.count(), 0)

    def test_the_turns_come_back_in_order(self):
        later = factories.make_turn(self.conversation, question="Second")
        payload = self.client.get(
            reverse("conversation-detail", kwargs={"pk": self.conversation.pk})
        ).json()
        self.assertEqual(
            [turn["id"] for turn in payload["turns"]], [self.turn.pk, later.pk]
        )


class ConversationReferenceTests(ConversationTestCase):
    def test_a_reference_can_be_pinned_by_its_own_id(self):
        """
        WorkspaceHeader.vue's togglePin reaches conversation-ref directly: it
        holds the reference id but not always its parent's.
        """
        conversation = factories.make_conversation(self.user)
        ref = factories.make_conversation_ref(conversation, section=self.section)

        response = self.client.patch(
            reverse("conversationref-detail", kwargs={"pk": ref.pk}),
            {"is_pinned": True},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        ref.refresh_from_db()
        self.assertTrue(ref.is_pinned)

    def test_another_readers_reference_is_a_404(self):
        theirs = factories.make_conversation_ref(
            factories.make_conversation(self.other), section=self.section
        )
        url = reverse("conversationref-detail", kwargs={"pk": theirs.pk})
        self.assertEqual(self.client.patch(url, {}, format="json").status_code, 404)


class ConversationOwnershipTests(ConversationTestCase):
    def test_a_new_conversation_belongs_to_its_maker(self):
        response = self.client.post(
            reverse("conversation-list"),
            {"title": "Fresh", "context_full": "Material"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(Conversation.objects.get(title="Fresh").owned_by, self.user)

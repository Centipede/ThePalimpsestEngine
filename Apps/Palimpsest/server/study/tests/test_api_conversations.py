"""
Conversations, their turns and their references.

Two halves. The plain one -- reading a conversation back whole, renaming it,
editing a turn's caption, pinning a reference -- and the four operations that
call a language model: continuing a conversation, condensing its context, and
writing the two captions for a turn.

For the second half the provider is stubbed and the key is a setting rather than
the machine's; see study/tests/provider.py for why both matter. Nothing here
talks to a network.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import Conversation, ConversationTurn
from study.tests import factories
from study.tests.provider import Asked, NoProviderCalls, WITH_KEY
from vault.tests import factories as library

#: Where the views reach the provider from. Patching it here rather than in
#: `study.tools.answering` keeps a stub to the endpoint under test.
ANSWERING = "study.views.conversations.answering"
SUMMARIES = "study.tools.summaries.answering"


class ConversationTestCase(NoProviderCalls, APITestCase):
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


@WITH_KEY
class AddingATurnTests(ConversationTestCase):
    """
    POST conversation/<id>/turns/ -- continuing a conversation.

    The whole of it is replayed to the model: its material, then every turn in
    order, then the new question.
    """

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conversation = factories.make_conversation(
            cls.user, system_prompt="You are a scholarly assistant.", model="gpt-4o"
        )
        cls.first = factories.make_turn(
            cls.conversation, question="Why quiet?", answer="No one could say."
        )

    def setUp(self):
        super().setUp()
        self.asked = Asked(answer="Because the fleet had sailed.")

    def add(self, conversation=None, **body):
        payload = {"question": "And the fleet?", "system_prompt": None, "model": None}
        payload.update(body)
        with mock.patch(f"{ANSWERING}.answer_dialogue", self.asked.dialogue_asked):
            return self.client.post(
                reverse(
                    "conversation-turn-create",
                    kwargs={"conversation_id": (conversation or self.conversation).pk},
                ),
                payload,
                format="json",
            )

    def test_the_turn_comes_back_as_it_was_saved(self):
        response = self.add()
        self.assertEqual(response.status_code, 201)
        payload = response.json()
        self.assertEqual(payload["question"], "And the fleet?")
        self.assertEqual(payload["answer"], "Because the fleet had sailed.")
        self.assertEqual(payload["of_conversation"], self.conversation.pk)
        self.assertEqual(
            ConversationTurn.objects.get(pk=payload["id"]).answer, self.asked.answer
        )

    def test_the_conversation_so_far_is_replayed_to_the_model(self):
        self.add()
        self.assertEqual(
            self.asked.exchanges, [(self.first.question, self.first.answer)]
        )
        self.assertEqual(self.asked.question, "And the fleet?")
        self.assertIn("You are a scholarly assistant.", self.asked.prompt)
        self.assertIn(self.conversation.context_full, self.asked.prompt)

    def test_a_dense_context_is_preferred_to_the_full_one(self):
        """Dense first: that is what condensing it was for."""
        self.conversation.context_dense = "Harbour, fleet, silence."
        self.conversation.save(update_fields=["context_dense"])
        self.add()
        self.assertIn("Harbour, fleet, silence.", self.asked.prompt)
        self.assertNotIn(self.conversation.context_full, self.asked.prompt)

    def test_the_conversations_model_answers_when_the_turn_names_none(self):
        self.add()
        self.assertEqual(self.asked.model, "gpt-4o")

    def test_an_override_applies_to_this_turn_and_is_stored_as_an_override(self):
        """
        What is stored is the override, not the effective value: a null there
        means "the conversation's own", which is what lets a conversation's
        prompt change later without rewriting the history of every turn that
        inherited it.
        """
        response = self.add(model="gpt-5.6-luna", system_prompt="Be terse.")
        self.assertEqual(self.asked.model, "gpt-5.6-luna")
        self.assertIn("Be terse.", self.asked.prompt)

        turn = ConversationTurn.objects.get(pk=response.json()["id"])
        self.assertEqual(turn.model, "gpt-5.6-luna")
        self.assertEqual(turn.system_prompt, "Be terse.")
        self.assertIsNone(self.first.model)

    def test_the_graph_is_carried_forward_rather_than_re_evaluated(self):
        self.conversation.query_latest = {"op_kind": "picking", "steps": []}
        self.conversation.save(update_fields=["query_latest"])
        response = self.add()
        self.assertEqual(
            ConversationTurn.objects.get(pk=response.json()["id"]).query,
            self.conversation.query_latest,
        )

    def test_the_history_is_what_was_sent(self):
        self.add()
        self.conversation.refresh_from_db()
        history = self.conversation.conversation_history
        self.assertEqual(history["latest_response"], self.asked.answer)
        self.assertEqual(history["input"][-1]["content"], "And the fleet?")
        self.assertEqual(history["input"][0]["role"], "system")

    def test_a_question_is_required(self):
        self.assertEqual(self.add(question="   ").status_code, 400)
        self.assertEqual(self.conversation.turns.count(), 1)

    def test_a_conversation_that_is_not_a_talk_with_a_book_is_refused(self):
        chat = factories.make_conversation(self.user, goal=Conversation.Goal.CHAT)
        self.assertEqual(self.add(conversation=chat).status_code, 400)

    def test_another_readers_conversation_is_a_404(self):
        theirs = factories.make_conversation(self.other)
        self.assertEqual(self.add(conversation=theirs).status_code, 404)
        self.assertEqual(theirs.turns.count(), 0)


@WITH_KEY
class CondenseContextTests(ConversationTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conversation = factories.make_conversation(cls.user)

    def setUp(self):
        super().setUp()
        self.asked = Asked(answer="Harbour; fleet; silence.")

    def condense(self, conversation=None):
        with mock.patch(f"{SUMMARIES}.answer_question", self.asked.question_asked):
            return self.client.post(
                reverse(
                    "conversation-condense-context",
                    kwargs={"pk": (conversation or self.conversation).pk},
                ),
                {},
                format="json",
            )

    def test_the_dense_rewrite_is_returned_and_stored(self):
        response = self.condense()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["context_dense"], self.asked.answer)
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.context_dense, self.asked.answer)

    def test_the_full_context_is_never_touched(self):
        """
        A second condensation is made from the full material again. Condensing a
        condensation would lose a little more each time.
        """
        before = self.conversation.context_full
        self.condense()
        self.conversation.refresh_from_db()
        self.assertEqual(self.conversation.context_full, before)
        self.assertEqual(self.asked.question, before)

    def test_a_conversation_with_nothing_to_condense_says_so(self):
        empty = factories.make_conversation(self.user, context_full="")
        self.assertEqual(self.condense(conversation=empty).status_code, 400)
        self.assertEqual(self.asked.calls, 0)

    def test_another_readers_conversation_is_a_404(self):
        theirs = factories.make_conversation(self.other)
        self.assertEqual(self.condense(conversation=theirs).status_code, 404)


@WITH_KEY
class SummarizeTurnTests(ConversationTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.conversation = factories.make_conversation(cls.user)
        cls.earlier = factories.make_turn(
            cls.conversation,
            question="Why quiet?",
            answer="No one could say.",
            question_summary="Why was the harbour quiet?",
        )
        cls.turn = factories.make_turn(
            cls.conversation, question="And the fleet?", answer="It had sailed."
        )

    def setUp(self):
        super().setUp()
        self.asked = Asked(
            fields={
                "question_note": "fleet -> where?",
                "question_summary": "Where had the fleet gone?",
                "answer_note": "sailed.",
                "answer_summary": "The fleet had sailed before the quiet.",
            }
        )

    def summarise(self, which="user", turn=None, **body):
        with mock.patch(f"{SUMMARIES}.answer_fields", self.asked.fields_asked):
            return self.client.post(
                reverse(
                    f"conversationturn-summarize-{which}-text",
                    kwargs={"pk": (turn or self.turn).pk},
                ),
                body,
                format="json",
            )

    def test_the_user_caption_is_returned_and_stored(self):
        response = self.summarise("user")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "question_note": "fleet -> where?",
                "question_summary": "Where had the fleet gone?",
            },
        )
        self.turn.refresh_from_db()
        self.assertEqual(self.turn.question_note, "fleet -> where?")
        self.assertEqual(self.turn.question_summary, "Where had the fleet gone?")
        # The answer side is not touched by the question side.
        self.assertIsNone(self.turn.answer_note)

    def test_the_assistant_caption_is_returned_and_stored(self):
        response = self.summarise("assistant")
        self.assertEqual(
            response.json(),
            {
                "answer_note": "sailed.",
                "answer_summary": "The fleet had sailed before the quiet.",
            },
        )
        self.turn.refresh_from_db()
        self.assertEqual(self.turn.answer_note, "sailed.")
        self.assertIsNone(self.turn.question_note)

    def test_the_turn_is_summarised_against_what_came_before_it(self):
        self.summarise("user")
        # The earlier turn is represented by its summary where it has one.
        self.assertIn("Why was the harbour quiet?", self.asked.prompt)
        self.assertIn("No one could say.", self.asked.prompt)
        self.assertIn("And the fleet?", self.asked.prompt)
        self.assertIn(self.conversation.context_full, self.asked.prompt)

    def test_summarising_an_answer_includes_the_question_it_answered(self):
        self.summarise("assistant")
        self.assertIn("User: And the fleet?", self.asked.prompt)
        self.assertIn("It had sailed.", self.asked.prompt)

    def test_a_turn_is_never_summarised_against_a_later_one(self):
        self.summarise("user", turn=self.earlier)
        self.assertNotIn("And the fleet?", self.asked.prompt)

    def test_the_readers_own_note_is_used_as_a_hint(self):
        self.turn.question_note = "ask about the fleet"
        self.turn.save(update_fields=["question_note"])
        self.summarise("user")
        self.assertIn("ask about the fleet", self.asked.prompt)

    def test_a_hint_in_the_request_overrides_the_stored_note(self):
        self.turn.question_note = "the stored one"
        self.turn.save(update_fields=["question_note"])
        self.summarise("user", note="the sent one")
        self.assertIn("the sent one", self.asked.prompt)
        self.assertNotIn("the stored one", self.asked.prompt)

    def test_a_caption_too_long_for_the_column_is_cut_to_fit(self):
        """
        `question_note` is 200 characters. A model asked for a one-liner usually
        obeys, and the response carries what was saved rather than what was said
        -- a reply 240 characters long would differ from the stored turn from
        the moment it arrived.
        """
        self.asked.fields["question_note"] = "x" * 240
        response = self.summarise("user")
        self.turn.refresh_from_db()
        self.assertEqual(len(self.turn.question_note), 200)
        self.assertEqual(response.json()["question_note"], "x" * 200)

    def test_an_answer_in_the_wrong_shape_saves_nothing(self):
        """
        502, not 500: the request was fine and this backend is fine. A
        half-written caption would be worse than none -- the reader could not
        tell by eye which field was the model's and which was their own.
        """
        from study.tools import answering as answering_module

        def refuse(*args, **kwargs):
            raise answering_module.AnswerNotUnderstood("not JSON: 'sorry!'")

        with mock.patch(f"{SUMMARIES}.answer_fields", refuse):
            response = self.client.post(
                reverse("conversationturn-summarize-user-text",
                        kwargs={"pk": self.turn.pk}),
                {},
                format="json",
            )
        self.assertEqual(response.status_code, 502)
        self.turn.refresh_from_db()
        self.assertIsNone(self.turn.question_note)
        self.assertIsNone(self.turn.question_summary)

    def test_another_readers_turn_is_a_404(self):
        theirs = factories.make_turn(factories.make_conversation(self.other))
        self.assertEqual(self.summarise("user", turn=theirs).status_code, 404)

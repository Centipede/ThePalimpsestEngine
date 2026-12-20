"""
Asking the corpus, and starting a conversation with it.

The two endpoints where the graph methodology lands: the request body is an
operator graph the reading UI composed, and what these tests assert is what
happens to it -- that an incomplete graph is **completed rather than rejected**,
that what was evaluated is what gets **stored on the row**, that the material a
model saw is traceable back to the **books it came from**, and that a backend
with no provider key still answers the way it did before any of this existed.

The provider is stubbed throughout. Nothing here talks to a network, and the one
place that would is `study.tools.answering.answer_question`, which is patched
with something that records what it was asked.
"""

from unittest import mock

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import Conversation, QuestionAnswer, StudyNote
from vault.tests import factories as library


ANSWERING = "study.views.corpus.answering"


class Asked:
    """What the stubbed provider was handed, and what it answered."""

    def __init__(self, answer="The harbour is **quiet**."):
        self.answer = answer
        self.prompt = None
        self.question = None
        self.model = None
        self.calls = 0

    def __call__(self, prompt, question, model=None):
        self.prompt = prompt
        self.question = question
        self.model = model
        self.calls += 1
        return self.answer


class CorpusTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")
        for section in cls.book.sections.exclude(path_full="main"):
            library.make_search_block(section)

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)
        self.asked = Asked()

    def picking_graph(self):
        """
        What the reading UI sends: a union of branches, one of which is a
        picking operator and nothing else. Deliberately incomplete -- it names
        material and does not say how to reach it.
        """
        return {
            "op_kind": "union",
            "operators": [
                {
                    "op_kind": "sequence",
                    "group_name": "Chapters",
                    "group_purpose": "picking",
                    "operators": [
                        {
                            "op_kind": "picking",
                            "steps": [
                                {
                                    "strategy": "include",
                                    "expansion": "descendants",
                                    "properties": "contents",
                                    "selection": [
                                        {
                                            "obj_kind": "book",
                                            "id": self.book.pk,
                                            "abbrev": self.book.abbrev,
                                            "machine_name": self.book.machine_name,
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            ],
        }

    def ask(self, url_name="ask-corpus", **overrides):
        body = {
            "question": "What is the harbour like?",
            "system_prompt": "You are a scholarly assistant.",
            "model": "gpt-5.6-luna",
            "graph": self.picking_graph(),
        }
        body.update(overrides)
        with mock.patch(f"{ANSWERING}.answer_question", self.asked), mock.patch(
            f"{ANSWERING}.available", return_value=True
        ):
            return self.client.post(reverse(url_name), body, format="json")


class AskTests(CorpusTestCase):
    def test_a_picking_only_graph_is_answered_rather_than_refused(self):
        response = self.ask()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["answer"], self.asked.answer)
        self.assertEqual(self.asked.calls, 1)

    def test_the_material_reaches_the_model_with_its_stamp(self):
        self.ask()
        self.assertIn("You are a scholarly assistant.", self.asked.prompt)
        self.assertIn(self.book.title, self.asked.prompt)
        self.assertIn("main.ch1", self.asked.prompt)
        self.assertEqual(self.asked.question, "What is the harbour like?")

    def test_the_model_the_reader_chose_is_the_model_that_is_asked(self):
        self.ask(model="gpt-5.6-luna")
        self.assertEqual(self.asked.model, "gpt-5.6-luna")

    def test_the_answer_is_kept_with_the_graph_that_was_evaluated(self):
        qa_id = self.ask().json()["qa_id"]
        qa = QuestionAnswer.objects.get(pk=qa_id)

        self.assertEqual(qa.owned_by, self.user)
        self.assertEqual(qa.answer, self.asked.answer)
        self.assertEqual(qa.question, "What is the harbour like?")

        # **The completed graph, not the one that arrived.** What was asked of
        # the library is what should be re-readable later.
        branch = qa.query["operators"][0]
        self.assertEqual(
            [op["op_kind"] for op in branch["operators"]],
            ["picking", "conversion", "conversion", "representation"],
        )

    def test_the_exchange_is_filed_under_general_studies(self):
        qa_id = self.ask().json()["qa_id"]
        note = StudyNote.objects.get(owned_by=self.user, title="General Studies")
        self.assertEqual(QuestionAnswer.objects.get(pk=qa_id).of_studynote, note)

    def test_the_books_the_material_came_from_are_linked(self):
        qa_id = self.ask().json()["qa_id"]
        references = QuestionAnswer.objects.get(pk=qa_id).references.all()
        self.assertEqual([r.in_book_id for r in references], [self.book.pk])
        # The machine name is written beside the key: it is the durable half.
        self.assertEqual(references[0].in_book_mn, self.book.machine_name)

    def test_the_hits_are_the_material_the_answer_was_given(self):
        hits = self.ask().json()["hits"]
        self.assertEqual(len(hits), self.book.sections.exclude(path_full="main").count())
        self.assertEqual(hits[0]["book_id"], self.book.pk)
        self.assertTrue(hits[0]["sb_id"])

    def test_the_answer_is_rendered_as_well_as_stored(self):
        payload = self.ask().json()
        self.assertIn("<strong>quiet</strong>", payload["answer_html"])

    def test_corpus_is_accepted_as_a_spelling_of_graph(self):
        """
        `/search/corpus/` named this `corpus` and the Vue app is in production
        use. One graph, two spellings on the wire, and no third one.
        """
        response = self.ask(graph=None, corpus=self.picking_graph())
        self.assertEqual(response.status_code, 200)

    def test_a_question_with_no_graph_is_a_bad_request(self):
        self.assertEqual(self.ask(graph=None).status_code, 400)

    def test_a_graph_with_no_question_is_a_bad_request(self):
        self.assertEqual(self.ask(question="  ").status_code, 400)

    def test_a_malformed_graph_says_what_was_wrong(self):
        response = self.ask(graph={"op_kind": "telepathy"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("telepathy", str(response.json()))

    def test_an_unmigrated_operator_refuses_rather_than_answering_emptily(self):
        """
        Fuzzy search validates and cannot run here. 501 with the reason -- never
        an answer composed from no material, which would read as "the library
        has nothing to say about this".
        """
        response = self.ask(
            graph={
                "op_kind": "search_fuzzy_search",
                "query": "harbour",
                "input_types": ["section"],
                "output_type": "searchblock",
            }
        )
        self.assertEqual(response.status_code, 501)
        self.assertIn("Fuzzy search", response.json()["detail"])
        self.assertEqual(self.asked.calls, 0)


class ConverseTests(CorpusTestCase):
    def test_a_conversation_is_started_with_its_first_turn(self):
        response = self.ask(url_name="converse-corpus")
        self.assertEqual(response.status_code, 200)

        conversation = Conversation.objects.get(
            pk=response.json()["conversation_id"]
        )
        self.assertEqual(conversation.owned_by, self.user)
        self.assertEqual(conversation.goal, Conversation.Goal.TALK_WITH_BOOK)
        self.assertEqual(conversation.model, "gpt-5.6-luna")

        turn = conversation.turns.get()
        self.assertEqual(turn.question, "What is the harbour like?")
        self.assertEqual(turn.answer, self.asked.answer)

    def test_the_material_is_kept_as_the_conversations_context(self):
        """
        `context_full` is NOT NULL in production for a reason: a conversation
        without the material it was started from cannot be continued.
        """
        conversation = Conversation.objects.get(
            pk=self.ask(url_name="converse-corpus").json()["conversation_id"]
        )
        self.assertIn(self.book.title, conversation.context_full)
        self.assertIn("main.ch1", conversation.context_full)
        self.assertEqual(conversation.context_dense, None)

    def test_the_graph_is_kept_on_the_conversation_and_on_the_turn(self):
        conversation = Conversation.objects.get(
            pk=self.ask(url_name="converse-corpus").json()["conversation_id"]
        )
        self.assertEqual(conversation.query_latest["op_kind"], "union")
        self.assertEqual(conversation.turns.get().query, conversation.query_latest)

    def test_the_books_the_material_came_from_are_linked(self):
        conversation = Conversation.objects.get(
            pk=self.ask(url_name="converse-corpus").json()["conversation_id"]
        )
        self.assertEqual(
            [r.in_book_id for r in conversation.references.all()], [self.book.pk]
        )


class WithoutAKeyTests(CorpusTestCase):
    """
    **A checkout with no provider key behaves exactly as it did before.**

    The check comes before the body is judged: with no key nothing can be
    answered whatever the request said, and a reader whose button cannot work
    should learn that rather than be told their graph was malformed.
    """

    def post(self, url_name, body=None):
        with mock.patch(f"{ANSWERING}.available", return_value=False):
            return self.client.post(reverse(url_name), body or {}, format="json")

    def test_asking_says_it_needs_a_language_model(self):
        response = self.post("ask-corpus")
        self.assertEqual(response.status_code, 501)
        self.assertIn("language model", response.json()["detail"])

    def test_conversing_says_it_needs_a_language_model(self):
        response = self.post("converse-corpus")
        self.assertEqual(response.status_code, 501)
        self.assertIn("language model", response.json()["detail"])

    def test_nothing_is_written_when_nothing_can_be_answered(self):
        self.post("ask-corpus", {"question": "Why?", "graph": self.picking_graph()})
        self.assertFalse(QuestionAnswer.objects.exists())
        self.assertFalse(Conversation.objects.exists())

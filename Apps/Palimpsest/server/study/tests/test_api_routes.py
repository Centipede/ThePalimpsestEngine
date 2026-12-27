"""
The routing itself: what answers, and what says why it cannot.

Six study endpoints need a language model, and **all six are real views now**:
asking the corpus, starting a conversation from it, continuing one, condensing
its context, and the two caption writers. None is a 501 placeholder.

They are still tested here, because a test suite runs with no provider key and
that is exactly the state these tests describe: each answers 501 with its own
reason, because a button that says "needs a model" has been answered while one
that says "not migrated" has not, and the difference is the whole user experience
of a feature that is absent. What the views do *with* a key is in
test_api_corpus.py and test_api_conversations.py, with the provider stubbed.
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.tests import factories
from service.tests.provider import NoProviderCalls, WITHOUT_KEY


class RoutesTestCase(NoProviderCalls, APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


@WITHOUT_KEY
class NotMigratedTests(RoutesTestCase):
    """
    **The no-key state, set here rather than inherited from the machine.** Each
    of these endpoints is a working view; what is asserted is the one branch of
    it that runs when this container was given no provider key.
    """

    def assert_needs_a_model(self, response):
        self.assertEqual(response.status_code, 501)
        payload = response.json()
        self.assertIn("error", payload)
        self.assertIn("language model", payload["detail"])

    def test_asking_the_corpus_says_what_it_needs(self):
        self.assert_needs_a_model(
            self.client.post(reverse("ask-corpus"), {}, format="json")
        )

    def test_starting_a_conversation_says_what_it_needs(self):
        self.assert_needs_a_model(
            self.client.post(reverse("converse-corpus"), {}, format="json")
        )

    def test_adding_a_turn_says_what_it_needs(self):
        conversation = factories.make_conversation(self.user)
        self.assert_needs_a_model(
            self.client.post(
                reverse(
                    "conversation-turn-create",
                    kwargs={"conversation_id": conversation.pk},
                ),
                {"question": "Why?"},
                format="json",
            )
        )

    def test_condensing_says_what_it_needs(self):
        conversation = factories.make_conversation(self.user)
        self.assert_needs_a_model(
            self.client.post(
                reverse(
                    "conversation-condense-context", kwargs={"pk": conversation.pk}
                ),
                {},
                format="json",
            )
        )

    def test_both_summarizers_say_what_they_need(self):
        turn = factories.make_turn(factories.make_conversation(self.user))
        for name in (
            "conversationturn-summarize-user-text",
            "conversationturn-summarize-assistant-text",
        ):
            with self.subTest(route=name):
                self.assert_needs_a_model(
                    self.client.post(
                        reverse(name, kwargs={"pk": turn.pk}), {}, format="json"
                    )
                )

    def test_an_action_route_does_not_shadow_the_conversation_detail(self):
        """
        The ordering rule in study/urls.py. It used to be ours to keep, with the
        501 routes written before the router; `condense_context` is a viewset
        action now and the router orders it, so this asserts the router does
        what the hand-written list did.
        """
        conversation = factories.make_conversation(self.user)
        response = self.client.get(
            reverse("conversation-detail", kwargs={"pk": conversation.pk})
        )
        self.assertEqual(response.status_code, 200)

    def test_an_unported_study_path_answers_501_naming_itself(self):
        """
        Pen annotations are not migrated. The catch-all makes that legible in
        DevTools rather than indistinguishable from a routing mistake.
        """
        response = self.client.get(
            "/api/study/book/test-book/page/1/pen-annotation/"
        )
        self.assertEqual(response.status_code, 501)
        self.assertIn("not migrated", response.json()["error"])


class TrailingSlashTests(RoutesTestCase):
    def test_the_palette_answers_the_unslashed_path_the_app_sends(self):
        """
        stores/annotations.ts asks for `annotation/purpose` with **no trailing
        slash**, and the router's pattern has one. Django's APPEND_SLASH
        redirects, `fetch` follows it, and the old server behaved identically --
        so this is contract rather than an accident, and it is worth a test
        because turning APPEND_SLASH off would break one screen and nothing
        else.
        """
        response = self.client.get("/api/study/annotation/purpose", follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.redirect_chain[0][1], 301)

    def test_the_redirect_keeps_the_query_string(self):
        """
        Dropping it would turn a filtered list into the whole list, which looks
        like a working endpoint and a broken filter.
        """
        response = self.client.get("/api/study/study-notes?in_book_mn=a-book")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "/api/study/study-notes/?in_book_mn=a-book")

    def test_a_post_to_an_unslashed_path_is_refused_rather_than_redirected(self):
        """
        A 301 is replayed as a GET, so the body is lost and the write silently
        does nothing. Refusing and naming the slash is the useful answer.
        """
        self.client.force_authenticate(user=self.user)
        response = self.client.post(
            "/api/study/study-notes", {"title": "Lost"}, format="json"
        )
        self.assertEqual(response.status_code, 501)
        self.assertIn("trailing slash", response.json()["detail"])

    def test_a_path_that_does_not_exist_either_way_still_answers_501(self):
        response = self.client.get("/api/study/no-such-thing")
        self.assertEqual(response.status_code, 501)
        self.assertEqual(response.json()["error"], "not migrated: /api/study/no-such-thing")


class BackendHeaderTests(RoutesTestCase):
    def test_every_study_answer_names_the_backend(self):
        """Same flip proof as the library side."""
        response = self.client.get(reverse("studynote-list"))
        self.assertEqual(response["X-Palimpsest-Backend"], "vault")

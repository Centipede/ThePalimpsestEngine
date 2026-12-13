"""
The library endpoints: authors, topics, books.

What these assert is the **payload contract**, not the code. The Vue app is in
daily production use against the old server and was not changed to accommodate
this backend, so a key that moves or disappears is a frontend bug. Each test
below names the thing in the frontend that reads what it is checking.
"""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from vault.tests import factories


class LibraryAPITestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(
            username="reader", password="x"
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


class AuthenticationTests(LibraryAPITestCase):
    def test_an_anonymous_request_is_refused(self):
        anonymous = APIClient()
        self.assertEqual(anonymous.get(reverse("book-list")).status_code, 401)

    def test_every_answer_names_which_backend_gave_it(self):
        """
        `X-Palimpsest-Backend: vault` is the flip proof: with the proxy pointed
        at either server, this header is how anyone can tell which one answered.
        """
        response = self.client.get(reverse("book-list"))
        self.assertEqual(response["X-Palimpsest-Backend"], "vault")


class BookListTests(LibraryAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.topic = factories.make_topic()
        cls.facet = factories.make_facet()
        cls.book = factories.make_book(topics=[cls.topic], sections=2)
        factories.make_facet_application(cls.facet, topic=cls.topic)

    def test_the_list_is_a_bare_array(self):
        """
        stores/library.ts assigns `res.json()` straight to `this.books`, so an
        envelope would break Study Home outright.
        """
        response = self.client.get(reverse("book-list"))
        self.assertIsInstance(response.json(), list)

    def test_page_ranges_are_rendered_as_ranges(self):
        payload = self.client.get(reverse("book-list")).json()[0]
        self.assertEqual(payload["page_ranges"], "1-4")

    def test_a_topic_level_facet_cascades_down_to_the_book(self):
        """
        The real cascade, which replaced the constant [] that stood in while
        facets were not migrated. utils/bookFacets.ts reads this key.
        """
        payload = self.client.get(reverse("book-list")).json()[0]
        cascaded = payload["facet_applications_cascaded"]
        self.assertEqual(len(cascaded), 1)
        self.assertEqual(cascaded[0]["topic"], self.topic.pk)

    def test_the_study_reference_keys_are_null_when_not_requested(self):
        """
        See vault/compat.py: null means "not requested", which is what the
        frontend's optional typing expects.
        """
        payload = self.client.get(reverse("book-list")).json()[0]
        for key in ("question_answers", "conversations", "studynotes"):
            with self.subTest(key=key):
                self.assertIsNone(payload[key])

    def test_the_page_range_aggregation_does_not_cost_a_query_per_book(self):
        """
        The property, not the number. Study Home renders the whole library, so
        one scan per book is the difference between a page and a wait.
        """
        factories.make_book(machine_name="second", abbrev="SB", sections=2)
        factories.make_book(machine_name="third", abbrev="TB", sections=2)

        with self.assertNumQueries(6):
            response = self.client.get(reverse("book-list"))
        self.assertEqual(len(response.json()), 3)

    def test_a_book_is_addressed_by_machine_name(self):
        url = reverse("book-detail", kwargs={"bookmn": self.book.machine_name})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["machine_name"], self.book.machine_name)


class TopicTreeTests(LibraryAPITestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.history = factories.make_topic(path="history", name="History")
        cls.modern = factories.make_topic(path="history.modern", name="Modern")

    def test_the_flat_list_has_every_topic(self):
        response = self.client.get(reverse("topic-list"))
        self.assertEqual(len(response.json()), 2)

    def test_the_tree_returns_only_the_roots(self):
        """
        The failure this guards is silent: the library store recurses into
        `children` itself, so returning every node fills `flattenedTopics` with
        one copy per ancestor and the page looks almost right.
        """
        response = self.client.get(reverse("topic-list"), {"tree": "1"})
        payload = response.json()
        self.assertEqual(len(payload), 1)
        self.assertEqual(payload[0]["name"], "History")
        self.assertEqual(payload[0]["children"][0]["name"], "Modern")
        self.assertEqual(payload[0]["children"][0]["parent"], self.history.pk)

    def test_the_whole_tree_costs_one_query(self):
        with self.assertNumQueries(2):
            self.client.get(reverse("topic-list"), {"tree": "1"})

    def test_a_topic_cannot_be_deleted_through_the_api(self):
        """
        405, because deleting a topic orphans its subtree and the books filed
        under it. No screen asks for it.
        """
        url = reverse("topic-detail", kwargs={"pk": self.history.pk})
        self.assertEqual(self.client.delete(url).status_code, 405)

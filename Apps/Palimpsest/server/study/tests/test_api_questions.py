"""Questions and answers, their references, and the palette."""

from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient, APITestCase

from study.models import QuestionAnswer
from study.tests import factories
from vault.tests import factories as library


class QuestionTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")
        cls.other = get_user_model().objects.create_user(username="other", password="x")
        cls.book = library.make_book(sections=2)
        cls.section = cls.book.sections.get(path_full="main.ch1")

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)


class QuestionAnswerTests(QuestionTestCase):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.qa = factories.make_question_answer(cls.user)
        factories.make_question_answer_ref(cls.qa, section=cls.section)

    def detail_url(self, qa=None):
        return reverse("questionanswer-detail", kwargs={"pk": (qa or self.qa).pk})

    def test_an_exchange_comes_with_its_references(self):
        payload = self.client.get(self.detail_url()).json()
        self.assertEqual(len(payload["references"]), 1)
        self.assertEqual(payload["references"][0]["in_section_pf"], "main.ch1")

    def test_an_empty_query_is_absent(self):
        self.assertNotIn("query", self.client.get(self.detail_url()).json())

    def test_another_readers_exchange_is_a_404(self):
        theirs = factories.make_question_answer(self.other)
        self.assertEqual(self.client.get(self.detail_url(theirs)).status_code, 404)

    def test_the_title_can_be_renamed(self):
        response = self.client.patch(
            self.detail_url(), {"title": "Renamed"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.qa.refresh_from_db()
        self.assertEqual(self.qa.title, "Renamed")

    def test_a_new_exchange_belongs_to_its_maker(self):
        response = self.client.post(
            reverse("questionanswer-list"), {"title": "Fresh"}, format="json"
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(QuestionAnswer.objects.get(title="Fresh").owned_by, self.user)

    def test_canned_material_is_still_served_on_its_own_endpoint(self):
        """
        is_canned filters what the LIBRARY reports against a book, not what the
        study endpoints serve. A reader can still open a canned exchange.
        """
        canned = factories.make_question_answer(
            self.user, title="Supplied", is_canned=True
        )
        self.assertEqual(self.client.get(self.detail_url(canned)).status_code, 200)


class QuestionAnswerReferenceTests(QuestionTestCase):
    def test_a_reference_can_be_pinned_by_its_own_id(self):
        qa = factories.make_question_answer(self.user)
        ref = factories.make_question_answer_ref(qa, section=self.section)

        response = self.client.patch(
            reverse("questionanswerref-detail", kwargs={"pk": ref.pk}),
            {"is_pinned": True},
            format="json",
        )

        self.assertEqual(response.status_code, 200)
        ref.refresh_from_db()
        self.assertTrue(ref.is_pinned)

    def test_another_readers_reference_is_a_404(self):
        theirs = factories.make_question_answer_ref(
            factories.make_question_answer(self.other), section=self.section
        )
        url = reverse("questionanswerref-detail", kwargs={"pk": theirs.pk})
        self.assertEqual(self.client.patch(url, {}, format="json").status_code, 404)


class AnnotationPurposeTests(QuestionTestCase):
    def test_the_palette_is_a_bare_array_in_order(self):
        """
        stores/annotations.ts fetches this once and assigns it straight to its
        list, so the envelope and the order are both contract.
        """
        factories.make_annotation_purpose(name="Second", order_key=2)
        factories.make_annotation_purpose(name="First", order_key=1)

        payload = self.client.get(reverse("annotationpurpose-list")).json()

        self.assertIsInstance(payload, list)
        self.assertEqual([pen["name"] for pen in payload], ["First", "Second"])

    def test_a_pen_carries_its_colour(self):
        factories.make_annotation_purpose(name="Important", color="#FFDD00")
        pen = self.client.get(reverse("annotationpurpose-list")).json()[0]
        self.assertEqual(pen["color"], "#FFDD00")

    def test_the_palette_is_not_scoped_to_a_reader(self):
        """
        The one study resource with no owner: the palette is the household's.
        A pen another account made is still in the list.
        """
        factories.make_annotation_purpose(name="Theirs")
        self.assertEqual(len(self.client.get(reverse("annotationpurpose-list")).json()), 1)

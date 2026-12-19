"""
Smoke tests for the study admin: every registered changelist and add form
renders.

`manage.py check` validates the declarations -- that every name in
`list_display`, `list_filter` and `raw_id_fields` exists and is usable. What it
cannot see is a page that raises while rendering, and the study models invite
that in one specific way: every pointer into the library is nullable, and a
reference with all four empty is an ordinary row -- that is what a reference
looks like after its book was deleted, which is the whole point of the design.

So the fixtures here include an orphaned reference, which is the case that
actually breaks.
"""

from django.contrib import admin
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from study.models import Conversation, ConversationTurn, StudyNote
from study.tests import factories
from vault.tests import factories as library


class AdminPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.staff = get_user_model().objects.create_superuser(
            username="admintest", email="", password="not-a-real-password"
        )
        reader = get_user_model().objects.create_user(username="reader", password="x")

        book = library.make_book(sections=2)
        section = book.sections.get(path_id="ch1")

        note = factories.make_note(reader)
        factories.make_note_ref(note, section=section)
        # The awkward row: a reference pointing nowhere, as one does once its
        # book has gone. See the module docstring.
        factories.make_note_ref(note)

        conversation = factories.make_conversation(reader)
        factories.make_turn(conversation)
        factories.make_conversation_ref(conversation)

        qa = factories.make_question_answer(reader, of_studynote=note)
        factories.make_question_answer_ref(qa, section=section)

        factories.make_annotation_purpose()

    def setUp(self):
        self.client.force_login(self.staff)

    def study_models(self):
        return [
            model
            for model in admin.site._registry
            if model._meta.app_label == "study"
        ]

    def test_every_registered_changelist_answers_200(self):
        for model in self.study_models():
            url = reverse(f"admin:study_{model._meta.model_name}_changelist")
            with self.subTest(model=model.__name__):
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_every_registered_add_form_answers_200(self):
        """
        Where a bad `raw_id_fields` shows up: the widgets are only built here.
        """
        for model in self.study_models():
            url = reverse(f"admin:study_{model._meta.model_name}_add")
            with self.subTest(model=model.__name__):
                self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_a_notes_change_page_renders_with_an_orphaned_reference(self):
        note = StudyNote.objects.get()
        response = self.client.get(
            reverse("admin:study_studynote_change", args=[note.pk])
        )
        self.assertEqual(response.status_code, 200)

    def test_a_conversations_turns_are_shown_but_not_editable(self):
        """
        The transcript is a record of what was said; the admin must not make it
        a draft. The captions are editable where a reader edits them.
        """
        conversation = Conversation.objects.get()
        response = self.client.get(
            reverse("admin:study_conversation_change", args=[conversation.pk])
        )
        self.assertEqual(response.status_code, 200)

        inline = next(
            formset
            for formset in response.context["inline_admin_formsets"]
            if formset.formset.model is ConversationTurn
        )
        self.assertFalse(inline.has_add_permission)
        self.assertEqual(set(inline.opts.readonly_fields), set(inline.opts.fields))

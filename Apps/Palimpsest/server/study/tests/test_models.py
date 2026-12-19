"""
What the models say about the database, asserted rather than documented.

Two properties here are decisions, not implementation details, and both are the
kind that a later edit would undo without anyone noticing:

  * **the legacy table names**, which are the hinge the whole shared-database
    phase turns on -- rename one and this app stops describing production;
  * **the seven models that are deliberately absent**, which would otherwise be
    re-added by someone reading the old app's models.py and assuming an
    oversight.
"""

from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase

from study.models import (
    AnnotationPurpose,
    Conversation,
    ConversationTurn,
    QuestionAnswer,
    StudyNote,
    StudyNoteRef,
)
from study.tests import factories
from vault.tests import factories as library


class TableNameTests(TestCase):
    def test_every_table_is_still_the_old_apps(self):
        """
        See study/models/__init__.py. The rename to study_* is one
        AlterModelTable per model, written when the old Django is switched off --
        and this test is what will fail then, on purpose, so the rename is a
        decision rather than a drift.
        """
        for model in apps.get_app_config("study").get_models():
            with self.subTest(model=model.__name__):
                self.assertTrue(
                    model._meta.db_table.startswith("teststudy_"),
                    f"{model.__name__} is on {model._meta.db_table}",
                )

    def test_the_app_describes_exactly_eight_models(self):
        self.assertEqual(
            sorted(m.__name__ for m in apps.get_app_config("study").get_models()),
            [
                "AnnotationPurpose",
                "Conversation",
                "ConversationRef",
                "ConversationTurn",
                "QuestionAnswer",
                "QuestionAnswerRef",
                "StudyNote",
                "StudyNoteRef",
            ],
        )

    def test_the_seven_absent_models_are_absent(self):
        """
        Each was left out for its own reason, listed in study/models/__init__.py.
        Their production tables keep every row; nothing here reads them.
        """
        for name in (
            "PenAnnotation",
            "NoteSearchHitSimple",
            "QAQuiz",
            "QAQuizMultipleChoiceTest",
            "BackgroundQueryAgent",
            "BQAAttachedAgent",
            "BackgroundQueryJob",
        ):
            with self.subTest(model=name):
                with self.assertRaises(LookupError):
                    apps.get_model("study", name)

    def test_no_table_for_an_absent_model_was_created(self):
        """
        The migration describes eight tables. A fresh database must hold eight,
        not fifteen -- otherwise phase C would restore a dump into a schema that
        disagrees with it.
        """
        with connection.cursor() as cursor:
            cursor.execute(
                """
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = current_schema()
                  AND table_name LIKE 'teststudy_%%'
                """
            )
            tables = sorted(row[0] for row in cursor.fetchall())

        self.assertEqual(
            tables,
            [
                "teststudy_annotationpurpose",
                "teststudy_conversation",
                "teststudy_conversationref",
                "teststudy_conversationturn",
                "teststudy_questionanswer",
                "teststudy_questionanswerref",
                "teststudy_studynote",
                "teststudy_studynoteref",
            ],
        )


class DeletionTests(TestCase):
    """
    Deleting from the library must not delete the reader's writing.

    This is the rule the whole reference design exists for: a restructure
    empties a foreign key, and the text coordinate is what a reconciler
    re-resolves from. A CASCADE anywhere in here would make that impossible, and
    it is a one-word edit.
    """

    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")

    def test_deleting_a_book_leaves_the_note_and_its_coordinate(self):
        book = library.make_book(sections=2)
        section = book.sections.get(path_full="main.ch1")
        note = factories.make_note(self.user)
        ref = factories.make_note_ref(note, section=section)

        book.delete()

        ref.refresh_from_db()
        self.assertIsNone(ref.in_book_id)
        self.assertIsNone(ref.in_section_id)
        # The half that survives, and the half a reconciler works from.
        self.assertEqual(ref.in_book_mn, "test-book")
        self.assertEqual(ref.in_section_pf, "main.ch1")
        self.assertTrue(StudyNote.objects.filter(pk=note.pk).exists())

    def test_deleting_a_book_leaves_conversations_and_questions(self):
        book = library.make_book(sections=2)
        section = book.sections.get(path_full="main.ch1")

        conversation = factories.make_conversation(self.user)
        conversation_ref = factories.make_conversation_ref(
            conversation, section=section
        )
        qa = factories.make_question_answer(self.user)
        qa_ref = factories.make_question_answer_ref(qa, section=section)

        book.delete()

        conversation_ref.refresh_from_db()
        qa_ref.refresh_from_db()
        self.assertIsNone(conversation_ref.in_section_id)
        self.assertIsNone(qa_ref.in_section_id)
        self.assertEqual(conversation_ref.in_section_pf, "main.ch1")
        self.assertEqual(qa_ref.in_section_pf, "main.ch1")
        self.assertTrue(Conversation.objects.filter(pk=conversation.pk).exists())
        self.assertTrue(QuestionAnswer.objects.filter(pk=qa.pk).exists())

    def test_deleting_a_note_does_take_its_references(self):
        """The other direction is a cascade, and should be: a reference to
        nothing is not a record of anything."""
        book = library.make_book(sections=2)
        note = factories.make_note(self.user)
        ref = factories.make_note_ref(note, section=book.sections.get(path_id="ch1"))

        note.delete()

        self.assertFalse(StudyNoteRef.objects.filter(pk=ref.pk).exists())

    def test_deleting_a_conversation_takes_its_turns(self):
        conversation = factories.make_conversation(self.user)
        turn = factories.make_turn(conversation)
        conversation.delete()
        self.assertFalse(ConversationTurn.objects.filter(pk=turn.pk).exists())

    def test_deleting_a_note_leaves_the_questions_filed_under_it(self):
        """
        SET_NULL, not CASCADE: an exchange filed under a note stands on its own
        references once the note is gone.
        """
        note = factories.make_note(self.user)
        qa = factories.make_question_answer(self.user, of_studynote=note)

        note.delete()

        qa.refresh_from_db()
        self.assertIsNone(qa.of_studynote_id)


class OrderingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = get_user_model().objects.create_user(username="reader", password="x")

    def test_references_come_out_in_their_own_order(self):
        note = factories.make_note(self.user)
        second = factories.make_note_ref(note, order_key=2)
        first = factories.make_note_ref(note, order_key=1)
        self.assertEqual(
            list(note.references.values_list("pk", flat=True)), [first.pk, second.pk]
        )

    def test_turns_come_out_chronologically(self):
        conversation = factories.make_conversation(self.user)
        first = factories.make_turn(conversation, question="First")
        second = factories.make_turn(conversation, question="Second")
        self.assertEqual(
            list(conversation.turns.values_list("pk", flat=True)),
            [first.pk, second.pk],
        )

    def test_the_palette_comes_out_in_toolbar_order(self):
        second = factories.make_annotation_purpose(name="Second", order_key=2)
        first = factories.make_annotation_purpose(name="First", order_key=1)
        self.assertEqual(
            list(AnnotationPurpose.objects.values_list("pk", flat=True)),
            [first.pk, second.pk],
        )

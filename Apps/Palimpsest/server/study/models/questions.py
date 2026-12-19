"""
Questions and answers: a single exchange, kept.

A QuestionAnswer is the one-shot counterpart to a Conversation -- one question,
one answer, and the references that say what it was asked about. `is_canned`
marks material the library supplied rather than the reader wrote; the reading
screens filter it out, so it is part of the query contract rather than a label.
"""

from django.conf import settings
from django.db import models

from study.models.notes import StudyNote
from study.models.references import LibraryReference


class QuestionAnswer(models.Model):
    """
    One question and its answer, owned by one reader.

    `of_studynote` is how an exchange is filed under a note; it is nullable and
    SET_NULL, so deleting the note leaves the exchange standing on its own
    references.
    """

    of_studynote = models.ForeignKey(
        StudyNote,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions_answers",
    )
    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_questions_answers",
    )

    is_canned = models.BooleanField(default=False)

    title = models.CharField(max_length=250)

    query = models.JSONField(
        blank=True,
        default=dict,
        help_text=(
            "Some OperatorNode that describes what the user did in the UI to "
            "find material"
        ),
    )

    question = models.TextField(null=True, blank=True)
    question_note = models.TextField(null=True, blank=True)
    answer = models.TextField(null=True, blank=True)
    answer_note = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "teststudy_questionanswer"

    def __str__(self):
        return f"QA{self.id} {self.title}"


class QuestionAnswerRef(LibraryReference):
    """Where a question and answer points. See study/models/references.py."""

    of_questionanswer = models.ForeignKey(
        QuestionAnswer, on_delete=models.CASCADE, related_name="references"
    )

    in_book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions_answers",
    )
    on_page = models.ForeignKey(
        "vault.Page",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions_answers",
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions_answers",
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="questions_answers",
    )

    class Meta(LibraryReference.Meta):
        db_table = "teststudy_questionanswerref"

    def __str__(self):
        return f"QA ref {self.id} -> {self.in_book_mn}/{self.in_section_pf}"

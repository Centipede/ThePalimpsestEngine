"""
Study notes: the reader's own writing, and where in the library it points.

A note is deliberately thin -- a title and a markdown body. Everything about
*where* it belongs lives in its references, so one note can be attached to
several places in several books without being copied.
"""

from django.conf import settings
from django.db import models

from study.models.references import LibraryReference


class StudyNote(models.Model):
    """
    One note, owned by one reader.

    `owned_by` is nullable and SET_NULL rather than CASCADE, as in production:
    deleting an account empties the column instead of destroying the writing.
    Every viewset filters on it, so an ownerless note is invisible to the API --
    which is the intended outcome, not a hole.
    """

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_studynotes",
    )
    title = models.CharField(max_length=255)
    content_md = models.TextField(null=True, blank=True)

    class Meta:
        db_table = "teststudy_studynote"

    def __str__(self):
        return f"{self.title} by {self.owned_by}"


class StudyNoteRef(LibraryReference):
    """Where a note points. See study/models/references.py for the shared half."""

    of_studynote = models.ForeignKey(
        StudyNote, on_delete=models.CASCADE, related_name="references"
    )

    in_book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="studynotes",
    )
    on_page = models.ForeignKey(
        "vault.Page",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="studynotes",
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="studynotes",
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="studynotes",
    )

    class Meta(LibraryReference.Meta):
        db_table = "teststudy_studynoteref"

    def __str__(self):
        return f"Note ref {self.id} -> {self.in_book_mn}/{self.in_section_pf}"

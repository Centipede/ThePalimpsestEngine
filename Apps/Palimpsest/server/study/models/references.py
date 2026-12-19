"""
The soft coordinate: how a study row says where in the library it points.

Three models -- StudyNoteRef, ConversationRef, QuestionAnswerRef -- are the same
five-part pointer with a different owner each, so the common part is declared
once here.

**The text coordinate is the durable half and the foreign keys are a cache of
it.** Every library reference is nullable and SET_NULL, so deleting a book, a
page, a section or a block never destroys the reader's note about it: the row
survives with its foreign key emptied and `in_book_mn` / `in_section_pf` /
`in_block_pi` intact. Those three are what a reconciler re-resolves from after a
restructure, and they are the reason the old server could repair its own links.
See Documentation/Planning/FutureArchitectureDossier.md section 0.

Which is also why nothing here is a cascade: a reference whose section was
reparented is recoverable, and a reference that was deleted is not.

The foreign keys themselves stay on the concrete models. Their `related_name`s
are the reverse accessors `vault` reads -- `book.studynotes`,
`section.conversations`, `book.questions_answers` -- and those names are part of
the API contract, not derivable from the class name, so each model spells its
own out.
"""

from django.db import models


class LibraryReference(models.Model):
    """The parts every study reference has, whatever it belongs to."""

    is_pinned = models.BooleanField(
        default=False,
        help_text=(
            "Pinned to the book/section/content. User must actively pin a "
            "result to show it on top."
        ),
    )
    order_key = models.IntegerField(default=0)

    # Unbounded varchar in production, both of the last two: PostgreSQL allows a
    # CharField with no max_length, and these were created that way. Do not add
    # a length -- it would be a real column change on a live table.
    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_block_pi = models.CharField(
        null=True, blank=True, help_text="Content block path id"
    )

    class Meta:
        abstract = True
        # The frontend renders references in this order and does not sort them.
        ordering = ["order_key", "id"]

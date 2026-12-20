"""
The highlighter palette.

`AnnotationPurpose` is the only annotation model carried over. The annotations
themselves -- `PenAnnotation`, which anchored a highlight to a range of hOCR word
ids -- are not here: word ids do not survive a re-OCR, so the anchor is
unmaintainable by construction, and the replacement will key on the quoted text
instead (`vault/tools/curation.py` already locates a fragment in a paragraph,
allowing for small edits). The production table keeps every row; nothing in this
backend reads it.

The palette stays because the Vue app fetches it on its own, as the pen set a
reader draws with, and it is useful to whatever replaces the drawing.
"""

from django.db import models


class AnnotationPurpose(models.Model):
    """One pen: a name, a colour, and what kind of mark it makes."""

    class Purposes(models.TextChoices):
        USER_HIGHLIGHT = "UH", "User Highlight (personal interest)"
        TEXT_STRUCTURE = "TS", "Structure (like captions)"

    class ToolTypes(models.TextChoices):
        HIGHLIGHT_CONSTANT_SIZE = "HCS", "Highlighter Pen - Constant Width"
        HIGHLIGHT_VARYING_SIZE = "HVS", "Highlighter Pen - Varying Width"

    order_key = models.IntegerField(default=0)
    purpose = models.CharField(
        max_length=3, choices=Purposes.choices, default=Purposes.USER_HIGHLIGHT
    )
    tooltype = models.CharField(
        max_length=3,
        choices=ToolTypes.choices,
        default=ToolTypes.HIGHLIGHT_CONSTANT_SIZE,
    )
    name = models.CharField(max_length=20)

    # Production uses django-colorfield here. The column it creates is a plain
    # varchar(25) with this default, and the only thing the package adds is an
    # admin widget -- so the column is reproduced exactly and the dependency is
    # not carried over. requirements.in stays short on purpose.
    color = models.CharField(max_length=25, default="#FFFFFF")

    class Meta:
        db_table = "teststudy_annotationpurpose"
        # The pens appear in the toolbar in this order.
        ordering = ["order_key"]

    def __str__(self):
        return f"Annotation: {self.name} ({self.tooltype})"

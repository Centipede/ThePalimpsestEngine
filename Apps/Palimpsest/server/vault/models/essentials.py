"""
Essentials: the digest and the outline a section or block has been given.

A digest is five prose fields; an outline groups a section's paragraphs into
logical spans. `EssentialApplication` is the switch that decides which books get
them at all.

These superseded the `summary` info records, which is why nothing serializes
`SectionInfoRecord.Kind.SUMMARY` any more.
"""

from django.conf import settings
from django.db import models
from pydantic import BaseModel


class EssentialDigest(models.Model):
    """
    The digest of a section or a content block.

    For a **section** the five prose fields are the *final* values: once
    `absorbed_at` is set they describe the section together with everything
    beneath it, which is what a later chapter's context reads and what search
    will index. The `own_*` fields keep what the section's own text alone
    established, so the absorb can be re-run without losing it.

    The five prose fields are always written as a complete set. A row must never
    hold a mix of absorbed and own-text values -- a caption describing a whole
    subtree above a theme describing only the chapter's introduction is worse
    than either. `absorbed_at` says which of the two a reader is looking at.

    A section with no text of its own has no `own_*` values at all; a leaf has
    `own_*` equal to the five main fields. For a **block** digest the `own_*`
    fields and `absorbed_at` stay unset: blocks have no subtree to absorb.

    On a section that has text, `own_llm_summary IS NULL` marks a digest made
    before the pyramid existed -- which is what lets a re-run find it without
    being forced.
    """

    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="essentialdigests",
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="essentialdigests",
    )
    in_block_pi = models.CharField(
        null=True, blank=True, help_text="Content block path id"
    )

    caption = models.CharField(max_length=500)
    theme = models.CharField(max_length=500)
    prose_summary = models.TextField(null=True, blank=True)
    brief_summary = models.TextField(null=True, blank=True)
    llm_summary = models.TextField(null=True, blank=True)

    own_caption = models.CharField(max_length=500, null=True, blank=True)
    own_theme = models.CharField(max_length=500, null=True, blank=True)
    own_prose_summary = models.TextField(null=True, blank=True)
    own_brief_summary = models.TextField(null=True, blank=True)
    own_llm_summary = models.TextField(null=True, blank=True)

    absorbed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the five prose fields were last made to stand for this "
        "section and its whole subtree. NULL means they describe the section alone.",
    )

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_essentialdigests",
    )
    # Production carries a redundant `default=timezone.now` beside auto_now_add,
    # left over from adding the column to existing rows. auto_now_add wins and
    # the column is identical either way, so only the live behaviour is kept.
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "testbooks_essentialdigest"

    def __str__(self):
        return self.caption or f"digest {self.pk}"


class EssentialOutline(models.Model):
    """A section's paragraphs grouped into logical spans."""

    class ParagraphSegment(BaseModel):
        """
        ranges: paragraphs and paragraph intervals, e.g. ['10', '12', '14-17']
        caption: a short description of the span
        description: a full description of the span
        keywords: short phrases that epitomise the span
        """

        ranges: list[str]
        caption: str
        description: str
        keywords: list[str]

    class ParagraphSegments(BaseModel):
        paragraph_segments: list["EssentialOutline.ParagraphSegment"]

    in_book_mn = models.CharField(
        max_length=200, null=True, blank=True, help_text="Book machine name"
    )
    in_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="essentialoutlines",
    )
    in_section_pf = models.CharField(
        null=True, blank=True, help_text="Section full path"
    )
    in_block = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="essentialoutlines",
    )
    in_block_pi = models.CharField(
        null=True, blank=True, help_text="Content block path id"
    )

    segments = models.JSONField(
        null=True, blank=True, help_text="Pydantic model: ParagraphSegments"
    )

    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_essentialoutlines",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "testbooks_essentialoutline"

    def __str__(self):
        return f"outline of {self.in_section_pf or self.in_block_pi}"

    def get_segments_obj(self):
        if self.segments is None:
            return None
        return self.ParagraphSegments.model_validate(self.segments)


class EssentialApplication(models.Model):
    """
    Whether a book's sections get digests and outlines at all.

    One application covers every use in the book. An application can name a set
    of topics instead of a book, in which case it is only suggestive for books on
    those topics -- and book applications are kept separate from topic ones.
    """

    book = models.ForeignKey(
        "vault.Book",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="essentialapplications",
    )
    with_topics = models.ManyToManyField(
        "vault.Topic",
        blank=True,
        db_table="testbooks_essentialapplication_with_topics",
        related_name="essentialapplications",
        help_text="Associating topics with applications of specific essentials.",
    )

    use_section_digest = models.BooleanField(
        default=False,
        help_text="Should digests be generated for the sections in the book?",
    )
    use_section_outline = models.BooleanField(
        default=False,
        help_text="Should outlines be generated for the sections in the book?",
    )

    class Meta:
        db_table = "testbooks_essentialapplication"

    def __str__(self):
        return f"essentials for {self.book_id or 'topics'}"

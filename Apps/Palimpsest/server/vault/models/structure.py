"""
The logical structure: flows, sections, content blocks and segments.

This is the half of the book that follows the argument rather than the paper.
A section is a node in an ltree tree; a content block is a paragraph, image or
table inside one; a segment is an overlay that groups paragraphs when the
paragraphs themselves are the wrong size to study.

`LSSection` carries **two** ltree columns, and they do not even look alike in
production -- which is worth seeing before touching either:

    of_book  path      path_full          path_id
    4        1         main               main
    4        1.1       main.del1          del1
    4        1.1.0     main.del1.kap1     kap1

  * `path` comes from TreeModel and is a **numeric positional index**, unique
    across the whole table rather than per book: the root label is the book's
    own position, and each label below it is a child's position among its
    siblings. It is what `parent()`, `children()`, `ancestors()` and
    `descendants()` query against, and it is meaningless to a reader.
  * `path_full` is the section's addressable identity in the author's own words,
    and is what the API routes on -- `/book/<mn>/section/<path_full>/`.
  * `path_id` is just this section's own last label of `path_full`.

Two consequences. A fixture or an ingest that writes `path = 'main'` collides
with the next book, because that column is globally unique. And the coded path
walks `path`, not `path_full`, dropping the first ancestor -- the flow root is
not part of anybody's chapter numbering. `full_path_coded()` below does that,
and `tools/paths.py` has to agree with it exactly.

Confusing the two columns does not raise. It produces plausible, wrong answers.
"""

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVectorField
from django.db import models
from django.db.models.functions import Collate
from django_ltree.fields import PathField
from django_ltree.models import TreeModel

from vault.models import defaults
from vault.models.pages import NATURAL


class LSFlow(models.Model):
    """
    A parallel track through a book: the main text, and things beside it.

    **Needed, and not wanted.** It comes over because `/book/<mn>/structure/`
    answers `{book, flows: [...]}` and the Vue app looks for the flow named
    `main` in five files. What should replace it already exists one model down:
    `LSSection.section_type` and `organization_type` can say "this node is a
    flow" and "this node's children are all flows", which is both what
    AetherGraph implements and what `Documentation/Planning/AetherGraph.md`
    specifies -- either/or, no mixing.

    `properties` holds the book's level vocabulary (`flow_section_structure`,
    `section_default_names`), which on dissolution belongs on `Book`: it is
    book-wide, not flow-specific.
    """

    of_book = models.ForeignKey(
        "vault.Book", on_delete=models.CASCADE, related_name="flows"
    )
    name = models.CharField(max_length=50)
    properties = models.JSONField(default=dict)
    root_section = models.ForeignKey(
        "vault.LSSection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="root_section",
    )

    class Meta:
        db_table = "testbooks_lsflow"

    def __str__(self):
        return f"{self.of_book_id} / {self.name}"


class LSSection(TreeModel):
    """
    A division of a book: a part, a chapter, a section, a subsection.

    Partitioning headings belong to the section they open, not to the one above.
    """

    class SectionType(models.TextChoices):
        FLOW = "flow", "Flow (Parallel)"
        SECTION = "section", "Section (Sequential)"

    class LevelType(models.TextChoices):
        PART = "part", "Part (H1)"
        CHAPTER = "chapter", "Chapter (H1)"
        SECTION = "section", "Section (H2)"
        SUBSECTION = "subsection", "Subsection (H3)"
        SUBSUBSECTION = "subsubsection", "Subsubsection (H4)"
        SUBSUBSUBSECTION = "subsubsubsection", "Subsubsubsection (H5)"
        SUBSUBSUBSUBSECTION = "subsubsubsubsection", "Subsubsubsubsection (H6)"

    order_key = models.IntegerField(default=0)
    path_id = models.CharField(
        max_length=50,
        db_collation=NATURAL,
        help_text="Examples: 1.epigraph / 3.foreword / 2.toc / ch2 / 5.1.3",
    )
    # The addressable identity. See the module docstring on path vs path_full.
    path_full = PathField(
        default="", blank=True, help_text="Examples: 3.foreword / 4.part1.ch1"
    )
    of_book = models.ForeignKey(
        "vault.Book", on_delete=models.CASCADE, related_name="sections"
    )

    title_html = models.TextField(
        help_text="Deprecated. Mostly of interest for insight into the original hOCR."
    )
    title_text = models.TextField(
        default="", blank=True, help_text="Deprecated. Same as html, but cleaned."
    )

    # Present in production and unused by the old API: these two are what
    # dissolves LSFlow when the time comes.
    section_type = models.CharField(
        max_length=50,
        choices=SectionType.choices,
        null=True,
        blank=True,
        help_text="Is this instance a flow or a section",
    )
    organization_type = models.CharField(
        max_length=50,
        choices=SectionType.choices,
        null=True,
        blank=True,
        help_text="Will all children be flow or section?",
    )
    level_type = models.CharField(
        max_length=50,
        choices=LevelType.choices,
        null=True,
        blank=True,
        help_text="part, chapter, section, subsection, subsubsection",
    )

    # Unlimited varchar in production, so no max_length here either.
    number_code = models.CharField(
        default="",
        blank=True,
        help_text="Generic section/chapter name, e.g. Chapter 1, Section 1.2 etc.",
    )
    pure_title = models.CharField(
        default="",
        blank=True,
        help_text="The purely human name part of the title, e.g. My Day at The Beach.",
    )

    content_hints = models.JSONField(
        default=defaults.content_hint, null=True, blank=True
    )

    # Caches, maintained by the ingest: the first and last content block with
    # something in them, so an empty leading block does not decide a section's
    # first page.
    first_real_content = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="first_in_section",
        help_text="These are cached values. Trying to skip empty content blocks.",
    )
    last_real_content = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="last_in_section",
        help_text="These are cached values. Trying to skip empty content blocks.",
    )

    class Meta:
        db_table = "testbooks_lssection"
        # Overrides TreeModel's ordering by `path`. Both columns are this
        # table's own, so there is no join to pay for -- which is the only
        # reason a Meta.ordering is acceptable here.
        ordering = ["order_key", "path_full"]

    def __str__(self):
        return str(self.path_full)

    def full_path_coded(self):
        """
        The author's own numbering, dotted: '4.1.3'.

        One ltree query per call, because ancestors() is a query. A view
        rendering many sections resolves the whole page at once through
        vault.tools.paths.coded_path_map() instead, and that function has to
        agree with this one exactly -- see its docstring for the subtlety.
        """
        ancestors = self.ancestors()[1:]
        return ".".join(s.number_code if s.number_code else s.path_id for s in ancestors)

    def contents_ordered(self):
        return self.contents.order_by("order_key", "path_id")

    def subsections_ordered(self):
        return self.children().order_by("order_key", Collate("path_id", NATURAL))

    def get_processing_manifest_record(self):
        """
        The section's processing manifest, or None.

        The only info-record kind this backend reads for a section. The `summary`
        and `named_entities` kinds still exist in the live table and are still
        deleted by the maintenance endpoint, but `EssentialDigest` and the
        findings models superseded them and nothing serializes them.
        """
        from vault.models.inforecords import SectionInfoRecord

        return self.inforecords.filter(
            kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST
        ).first()

    def first_page(self):
        if self.first_real_content and self.first_real_content.first_real_block:
            return self.first_real_content.first_real_block.on_page()
        return None

    def last_page(self):
        if self.last_real_content and self.last_real_content.last_real_block:
            return self.last_real_content.last_real_block.on_page()
        return None


class LSContent(models.Model):
    """A content block: one paragraph, image or table, inside one section."""

    class ContentType(models.TextChoices):
        PARAGRAPH = "p", "Paragraph (P)"
        IMAGE = "img", "Image (IMG)"
        TABLE = "tbl", "Table (TABLE)"

    order_key = models.IntegerField(default=0)
    path_id = models.CharField(
        max_length=50,
        db_collation=NATURAL,
        help_text="Examples: 34.p / 87.img / 4.tbl",
    )
    in_section = models.ForeignKey(
        LSSection, on_delete=models.CASCADE, related_name="contents"
    )

    content_type = models.CharField(
        max_length=50,
        choices=ContentType.choices,
        default=ContentType.PARAGRAPH,
        help_text="Type of content (paragraph, image, table)",
    )
    content_text = models.TextField(help_text="Raw, search-friendly text")
    content_json = models.JSONField(
        default=dict, help_text="E.g. {words:[], lines:[ words: [] ]}"
    )
    search_pg_fts = SearchVectorField(
        null=True, blank=True, help_text="Postgresql Full Text Search"
    )

    first_real_block = models.ForeignKey(
        "vault.TSBlockElement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="first_in_content",
        help_text="These are cached values. Trying to skip empty blocks.",
    )
    last_real_block = models.ForeignKey(
        "vault.TSBlockElement",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="last_in_content",
        help_text="These are cached values. Trying to skip empty blocks.",
    )

    class Meta:
        db_table = "testbooks_lscontent"
        indexes = [
            # Named explicitly, with production's name. Django derives an index
            # name from db_table and the fields, not from the app label, so this
            # app would generate the same string anyway -- but spelling it out
            # means a phase-C restore cannot surprise anyone, and makes the
            # agreement checkable by reading rather than by hashing.
            GinIndex(fields=["search_pg_fts"], name="testbooks_l_search__7d6653_gin")
        ]

    def __str__(self):
        return self.path_id

    def first_block(self):
        return self.first_real_block

    def last_block(self):
        return self.last_real_block

    def first_page(self):
        block = self.first_block()
        return block.on_page() if block else None

    def last_page(self):
        block = self.last_block()
        return block.on_page() if block else None

    def get_processing_manifest_record(self):
        from vault.models.inforecords import ContentInfoRecord

        return self.inforecords.filter(
            kind=ContentInfoRecord.Kind.PROCESSING_MANIFEST
        ).first()

    def get_shared_root_segment(self):
        """
        The segment layer nobody owns -- the book's own segmentation.

        `owned_by=None` is the distinction. A user's own layer over the same
        section is a different row, and after the library/study split it will be
        a different table on a different server; see
        Documentation/Planning/FutureArchitectureDossier.md section 1.2.
        """
        return self.in_section.segments.filter(is_root=True, owned_by=None).first()


class LSSegment(TreeModel):
    """
    A grouping of paragraphs within a section, for when paragraphs are the wrong
    unit: too short to study one at a time, or too long to study whole.

    `coverage_spec` is what actually identifies the span; the tree is how spans
    nest. A segment may cover part of a paragraph rather than all of it, which
    is what `is_fractional` records.
    """

    order_key = models.IntegerField(default=0)
    path_id = models.CharField(
        max_length=50, db_collation=NATURAL, help_text="seg7.4.2"
    )
    in_section = models.ForeignKey(
        LSSection, on_delete=models.CASCADE, related_name="segments"
    )

    coverage_spec = models.JSONField(
        default=defaults.segment_coverage,
        help_text="Within a section, the spec identifies the segment.",
    )
    is_root = models.BooleanField(
        default=False, help_text="Root segments are the top-level segment in a section."
    )
    is_leaf = models.BooleanField(
        default=False, help_text="Leaf segments are the bottom-level segment in a section."
    )
    is_fractional = models.BooleanField(
        default=False,
        help_text="Fractional segments uses part of a paragraph, not the whole of it.",
    )
    is_contiguous = models.BooleanField(
        default=True,
        help_text="Non-contiguous segments are allowed. Say, paragraph 3-5,9,22",
    )
    covers_content = models.ManyToManyField(
        LSContent,
        related_name="in_segments",
        db_table="testbooks_lssegment_covers_content",
        help_text="Not all blocks are necessarily fully covered.",
    )

    # A string, not get_user_model(): resolving the user model while fields are
    # being declared is an app-loading-order problem waiting to happen. Code
    # uses get_user_model(); fields use this.
    owned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="my_segments",
    )
    is_archived = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    modified_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "testbooks_lssegment"
        ordering = ("path",)

    def __str__(self):
        return self.path_id

    def get_processing_manifest_record(self):
        from vault.models.inforecords import SegmentInfoRecord

        return self.inforecords.filter(
            kind=SegmentInfoRecord.Kind.PROCESSING_MANIFEST
        ).first()

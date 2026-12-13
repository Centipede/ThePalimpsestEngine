"""
Pages and the typeset structure: what the scan looked like.

This is the half of the book that follows the paper -- a page, the content areas
on it, the typographic blocks in each area, and the lines in each block. The
logical structure in `structure.py` is the other half, and the two meet at
`TSBlockElement.in_ls_content`.

Nothing here is served to the frontend on its own. It is here because
`pageinfo` is, and `pageinfo` resolves through this chain:

    LSContent.first_real_block -> TSBlockElement.in_ts_carea
                               -> TSContentArea.of_page -> Page

Every structure and section call the Vue app makes asks for `pageinfo`, so these
four models are not optional even though no endpoint addresses them.
"""

from django.contrib.postgres.fields import ArrayField
from django.db import models
from django_ltree.fields import PathField

from vault.models import defaults

# A custom ICU collation, created by migration 0002 and by the old app's 0024.
# It sorts digit runs numerically, so p9 comes before p10 and a2 before a10 --
# which is the whole reason these identifier columns are not plain varchar.
NATURAL = "en-natural"


class Page(models.Model):
    """
    One page of a publication.

    A page is its own model because publications do not start at an obvious
    offset and are not always continuous: front matter in roman numerals,
    inserts, plates, gaps.

    **Three columns for one concept, and the API already named the third.**
    `page_number` is an integer and is what everything currently reads, though
    its own help text calls it obsolete. `path_id` is the intended future (`p45`,
    `s1.iv`, `s6.p87`) and already carries the natural collation, so natural sort
    is solved. `ppageno` is the printed page name as a string. AetherGraph has
    settled the vocabulary -- a `name` and an `index` -- and adopting it is the
    cheap first move once this system owns the data; see
    Documentation/Planning/FutureArchitectureDossier.md section 3.

    **This model cannot insert a row into the production table.** Two production
    columns are omitted: `link_sr_plate`, an FK into the retired
    `testscanningroom` app, which is nullable and therefore harmless -- and
    `ocr_rawimage`, a FilePathField rooted at the old stack's OCR data
    directory, which is **NOT NULL with no default**. So an insert from here
    fails with a null-violation on a column this model has never heard of.
    That is accepted: pages arrive from ingest, which is not in this backend.
    It is written down because the error would otherwise be a mystery.
    """

    of_book = models.ForeignKey(
        "vault.Book", on_delete=models.CASCADE, related_name="pages"
    )
    path_id = models.CharField(
        max_length=10,
        null=True,
        blank=True,
        db_collation=NATURAL,
        help_text="p45 / s1.iv / s6.p87 = page 45 / page IV in first foreword / "
        "section 6, page 87",
    )

    page_number = models.IntegerField(help_text="Roadmap: Obsolete!")
    ppageno = models.CharField(max_length=10, default="-")
    lpageno = models.IntegerField(default=-1)
    content_hints = models.JSONField(
        default=defaults.content_hint, null=True, blank=True
    )

    class Meta:
        db_table = "testbooks_page"

    def __str__(self):
        return f"p.{self.page_number}"


class TSNamedLayout(models.Model):
    """A reusable page geometry: p-odd.column1, p-even.column2, p-odd.wide."""

    of_book = models.ForeignKey(
        "vault.Book", on_delete=models.CASCADE, related_name="named_layouts"
    )
    name = models.CharField(
        max_length=10, help_text="p-odd.column1, p-even.column2, p-odd.wide"
    )
    layout_info = models.JSONField(default=dict)

    class Meta:
        db_table = "testbooks_tsnamedlayout"

    def __str__(self):
        return self.name


class TSContentArea(models.Model):
    """A region of a page that text flows through. `a2` is the third on a page."""

    path_id = models.CharField(
        max_length=10, db_collation=NATURAL, help_text="a2 = third area on a page"
    )
    hocr_id = models.CharField(
        max_length=100, db_collation=NATURAL, null=True, blank=True
    )
    of_page = models.ForeignKey(
        Page, on_delete=models.CASCADE, related_name="content_areas"
    )

    using_layout = models.ForeignKey(
        TSNamedLayout,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="used_by_careas",
    )
    # An FK to LSFlow, which is itself on the way out. When flows become
    # sections this becomes a pointer at the flow-section instead -- and that is
    # also the moment the ingest can stop discarding non-main areas.
    containing_flow = models.ForeignKey(
        "vault.LSFlow",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="used_in_careas",
    )

    class Meta:
        db_table = "testbooks_tscontentarea"

    def __str__(self):
        return self.path_id

    def blocks_ordered(self):
        return self.blocks.order_by("path_id")


class TSBlockElement(models.Model):
    """
    A typographic block inside a content area: a paragraph, an image, a table.

    The join between paper and logic. `in_ts_carea` says where on the page it
    sits; `in_ls_content` says which logical content block it belongs to, and is
    how a section's text gets back to a page number.
    """

    class HOCRType(models.TextChoices):
        PART = "part", "Part (H1)"
        CHAPTER = "h1", "Chapter (H1)"
        SECTION = "h2", "Section (H2)"
        SUBSECTION = "h3", "Subsection (H3)"
        SUBSUBSECTION = "h4", "Subsubsection (H4)"
        PARAGRAPH = "p", "Paragraph (P)"
        IMAGE = "img", "Image (IMG)"
        TABLE = "tbl", "Table (TABLE)"

    path_id = models.CharField(
        max_length=10,
        db_collation=NATURAL,
        help_text="Example: 56.p.0 / 57.tbl.0 = snippet 0 in logical paragraph 56 / "
        "first table in logical paragraph 57",
    )
    # An ltree column, but this is not a TreeModel: the path encodes the logical
    # position the block was assigned, which is read, never walked.
    path_full = PathField(
        null=True, blank=True, help_text="Examples: main.part1.ch2.p27.a00.par0005"
    )
    hocr_id = models.CharField(
        max_length=100, db_collation=NATURAL, null=True, blank=True
    )
    in_ts_carea = models.ForeignKey(
        TSContentArea, on_delete=models.CASCADE, related_name="blocks"
    )
    in_ls_content = models.ForeignKey(
        "vault.LSContent",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="blocks",
    )

    hocr_level = models.CharField(max_length=50, choices=HOCRType.choices)

    class Meta:
        db_table = "testbooks_tsblockelement"

    def __str__(self):
        return str(self.path_full)

    def on_page(self):
        """The page this block is printed on. One hop, and the reason Page is here."""
        return self.in_ts_carea.of_page


class TSImage(models.Model):
    """An image region within a block, as left/right/top/bottom pixels."""

    of_block = models.ForeignKey(
        TSBlockElement, on_delete=models.CASCADE, related_name="images"
    )
    area_l_r_t_b = ArrayField(models.IntegerField(), size=4, null=True, blank=True)

    class Meta:
        db_table = "testbooks_tsimage"

    def __str__(self):
        return "Image"


class TSLine(models.Model):
    """
    One typeset line, with its metrics in millimetres.

    **Needed, and not wanted.** No endpoint reads it: a content block's words and
    lines are already in `LSContent.content_json`, and the only code that ever
    touched this table is the hOCR ingest, which AetherGraph replaces. But the
    rows exist in production in enormous numbers -- one per line of every book --
    and the FK from `of_block` is real, so the table has to be described here or
    `vault_schema_check` would report a model-shaped hole in the schema.

    What it should be: a single JSON column on `TSBlockElement` holding the
    block's twenty-odd lines. That is a phase-C change, like every other schema
    improvement -- see Documentation/Planning/FutureArchitectureDossier.md.
    """

    path_id = models.CharField(max_length=10, db_collation=NATURAL)
    hocr_id = models.CharField(
        max_length=100, db_collation=NATURAL, null=True, blank=True
    )
    of_block = models.ForeignKey(
        TSBlockElement, on_delete=models.CASCADE, related_name="lines"
    )

    line_height_em = models.FloatField(
        default=16.0, help_text="OBSOLETE! Do not use."
    )

    line_fontsize_mm = models.FloatField(default=5.0)
    line_ascent_mm = models.FloatField(default=2.0)
    line_descent_mm = models.FloatField(default=2.0)
    line_advance_mm = models.FloatField(default=1.0)

    position_in_area = models.FloatField(
        default=0.0,
        help_text="0-1 for 0-100% vertical or horizontal baseline position "
        "(depending on major flow axis)",
    )

    content_text = models.TextField(help_text="Raw, search-friendly text")
    content_html = models.TextField(help_text="Pre-cleaned html")

    # A string, not an FK, and not a path either. Kept as production has it.
    in_ls_content = models.CharField(max_length=20, help_text="Example: ch2.34.p")

    class Meta:
        db_table = "testbooks_tsline"

    def __str__(self):
        return f"{self.of_block_id}/{self.path_id}"

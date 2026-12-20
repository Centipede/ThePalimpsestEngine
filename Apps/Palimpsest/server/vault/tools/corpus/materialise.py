"""
Turning search blocks into material a language model can read.

A graph's result is rows, and a model cannot be handed rows. What it can be
handed is a **stamped snippet**: the block's text, preceded by enough of where it
came from that the answer can cite it -- book, author, pages, section path,
section title -- and carrying the id of the row it was made from.

**This is deliberately the small version.** The graph methodology's sections 3.4
to 3.6 describe materialisation as a data kind of its own, with encode and decode
operators around it, so that a chain like `querysets -> encode -> model ->
decode -> querysets` can let a model *choose* a chapter rather than only read
one. That design is coming, and when it does the stamping has to survive a round
trip through a service that may return its input reordered, rewritten or partly
dropped. Nothing here attempts that:

  * there is no `DataKind` member for snippets, and the third name stays
    unclaimed until the real one needs it;
  * `conversion` and `representation` are untouched -- **they must not grow to
    cover this**, because a bag of composed JSON is not another spelling of the
    same rows;
  * there is no decode operator, and the only provenance is `searchblock_id`,
    which is what the two endpoints need to build their hits and to link the
    books an answer drew on.

So this is a function the endpoints call, not an operator in the graph. When the
real thing is designed it replaces this module rather than extending it.
"""

from dataclasses import dataclass, field
from typing import List, Optional

from django.db.models import prefetch_related_objects

# How a search block's text separates the paragraphs it was built from. The
# blocks are written with this marker by the old server's builder, and nothing
# in this backend writes search blocks yet -- so it is read here and never
# produced.
PARAGRAPH_MARKER = "\n$$$$\n"


@dataclass
class Snippet:
    """
    One search block, as material plus the stamp that says where it is from.

    `searchblock_id` is the whole of the provenance for now. `rank` and
    `highlighted` are present when the block came out of a search and absent
    when it came out of a picking branch, which is why both have defaults: a
    reader who picked three chapters ranked nothing.
    """

    searchblock_id: int
    text: str
    paragraphs: List[str] = field(default_factory=list)
    book_id: Optional[int] = None
    book_title: str = ""
    author_name: str = ""
    section_path: str = ""
    section_title: str = ""
    page_from: int = 0
    page_to: int = 0
    highlighted: str = ""
    rank: float = 0.0

    def as_prompt_text(self):
        """
        The snippet as one block of text for a model's context.

        The stamp is first and the material second, on the old server's pattern:
        a model that is told the book, the author, the pages and the section
        before it is told the words can say where an answer came from, and one
        that is handed bare paragraphs cannot.
        """
        stamp = (
            f"Book: {self.book_title}, Author: {self.author_name}, "
            f"Pages: {self.page_from}-{self.page_to}, "
            f"Section Code: {self.section_path}, Section Title: {self.section_title}"
        )
        return f"{stamp} ... \n" + "\n".join(self.paragraphs)

    def as_hit(self):
        """
        The snippet in the shape the Vue app's `CorpusHit` declares.

        `page_name` is a string because the frontend types it as one; it is the
        first page the block is printed on.
        """
        return {
            "book_id": self.book_id,
            "page_name": str(self.page_from),
            "sb_id": self.searchblock_id,
            "sb_text": self.text,
            "sb_text_highlighted": self.highlighted,
            "rank": self.rank,
        }


def _section_of(block):
    """The section a block belongs to, by either of the two routes it has."""
    if block.of_section_id:
        return block.of_section
    if block.of_section_info_id:
        return block.of_section_info.of_section
    return None


def _page_number(content):
    """The printed page a content record starts or ends on, or 0."""
    if content is None:
        return 0
    block = content.first_real_block
    if block is None:
        return 0
    page = block.on_page()
    return page.page_number if page else 0


def materialise_searchblocks(searchblocks):
    """
    Snippets for every block that can say where it is from.

    A block with no section is dropped: it cannot be stamped, and an unstamped
    snippet is one an answer cannot cite. A block on a page that is not body text
    -- a table of contents, an index -- is dropped too, which is the same filter
    the search operators apply, repeated here because a picking branch never
    passed through a search.

    The evaluated blocks are prefetched in one pass. The old server walked each
    block's section, book, author and pages one row at a time, which is four
    queries per hit and the reason a large corpus took seconds to prepare.
    """
    blocks = list(searchblocks)
    if not blocks:
        return []

    prefetch_related_objects(
        blocks,
        "of_section__of_book__by_author",
        "of_section_info__of_section__of_book__by_author",
        "first_included__first_real_block__in_ts_carea__of_page",
        "last_included__last_real_block__in_ts_carea__of_page",
    )

    snippets = []
    for block in blocks:
        section = _section_of(block)
        if section is None:
            continue

        page_from = _page_number(block.first_included)
        last = block.last_included
        page_to = page_from
        if last is not None and last.last_real_block is not None:
            page = last.last_real_block.on_page()
            page_to = page.page_number if page else page_from

        if block.first_included is not None:
            first_page_block = block.first_included.first_real_block
            page = first_page_block.on_page() if first_page_block else None
            if page is not None and page.content_hints.get("category", "text") != "text":
                # Not body text: a table of contents or an index, which answers
                # questions about the book's shape and not about its argument.
                continue

        text = block.text or ""
        highlighted = getattr(block, "highlighted", "") or ""
        paragraphs = (highlighted or text).split(PARAGRAPH_MARKER)

        book = section.of_book
        snippets.append(
            Snippet(
                searchblock_id=block.id,
                text=text,
                paragraphs=paragraphs,
                book_id=book.id if book else None,
                book_title=book.title if book else "",
                author_name=(
                    book.by_author.full_name if book and book.by_author_id else ""
                ),
                section_path=str(section.path_full),
                section_title=section.title_text or "",
                page_from=page_from,
                page_to=page_to,
                # `<p>` per paragraph, as the reading UI expects a hit's
                # highlighted text to arrive.
                highlighted="".join(f"<p>{part}</p>" for part in paragraphs),
                rank=float(getattr(block, "rank", 0.0) or 0.0),
            )
        )
    return snippets


def books_of(snippets):
    """The distinct book ids a set of snippets drew on, for linking references."""
    return sorted({s.book_id for s in snippets if s.book_id is not None})


def as_context(snippets):
    """Every snippet as one block of text, in the order they were ranked."""
    return "\n\n".join(snippet.as_prompt_text() for snippet in snippets)

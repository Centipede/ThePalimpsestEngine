"""
Builders for a small, coherent book.

These replace `import_old_library`, which was deleted: there is no whole-book
dump on the old side to seed from -- the old `export_books` command covers books,
pages and hOCR, and never touched the logical structure -- so a JSON seeder could
never have filled the tables this app now has. Real seeding is its own piece of
work, with the owner's own collection, and it is not this.

What these are for instead: a database with something in it. Endpoint tests use
them directly, and `manage.py make_dummy_library` runs the same functions against
the own-mode database so the Vue app can be pointed at something that renders.

**`make_book()` builds the whole chain, and the chain is the point.** The content
blocks are wired through TSBlockElement -> TSContentArea -> Page, because
`pageinfo` resolves that way and a fixture that skips it produces a section with
no page numbers -- which is precisely the bug such a fixture is meant to catch.

Everything takes keyword overrides and nothing reads global state, so a test that
needs two books with the same shape gets two, and a test that needs one odd field
changes one field.
"""

from vault.models import (
    Author,
    Book,
    ContentInfoRecord,
    EssentialApplication,
    EssentialDigest,
    EssentialOutline,
    FacetApplication,
    FacetQuery,
    FindingCandidate,
    FindingContext,
    FindingOccurrence,
    FoundIdentity,
    LSContent,
    LSFlow,
    LSSection,
    LSSegment,
    Page,
    SearchBlock,
    SectionInfoRecord,
    TSBlockElement,
    TSContentArea,
    TSNamedLayout,
)

# Four paragraphs of placeholder prose. Long enough that a summary is plausible
# and a quote can be located inside one, short enough to read in a test failure.
PARAGRAPHS = [
    "The harbour had been quiet for three days, and the mastheads stood "
    "motionless against a sky the colour of wet slate.",
    "Mr Hyde arrived on the fourth morning, carrying nothing but a leather case "
    "and a letter he did not offer to show anyone.",
    "What the townspeople remembered afterwards was not the arrival but the "
    "silence that followed it, which lasted until the tide turned.",
    "By the end of that week the harbour was busy again, and no one could say "
    "precisely when the change had happened.",
]


# The three catalogue builders use get_or_create on the column that is unique,
# so asking twice for the same author, topic or facet gives the same row. That is
# what the catalogue means -- and it is what lets make_library() build two books
# by one author without the caller threading it through. make_book() is
# deliberately NOT idempotent: a book is usually the thing under test, and
# silently handing back an existing one would hide the bug.


def make_author(abbrev="TEST", full_name="Testwriter, A."):
    author, _ = Author.objects.get_or_create(
        abbrev=abbrev, defaults={"full_name": full_name}
    )
    return author


def make_topic(path="history", name="History", **kwargs):
    from vault.models import Topic

    topic, _ = Topic.objects.get_or_create(
        path=path, defaults={"name": name, **kwargs}
    )
    return topic


def make_facet(
    singular="person",
    plural="people",
    name="Person",
    symbol="\N{BUST IN SILHOUETTE}",
    **kwargs,
):
    facet, _ = FacetQuery.objects.get_or_create(
        machine_name_singular=singular,
        defaults={
            "machine_name_plural": plural,
            "name": name,
            "symbol": symbol,
            **kwargs,
        },
    )
    return facet


def make_facet_application(facet, book=None, topic=None, **kwargs):
    """
    An application of a facet, at the book level by default.

    `use_section_few` and `use_content_all` on, because those are the two the
    reader actually draws chips from.
    """
    options = {"use_section_few": True, "use_content_all": True}
    options.update(kwargs)
    return FacetApplication.objects.create(
        facet=facet, book=book, topic=topic, **options
    )


def make_book(
    *,
    machine_name="test-book",
    title="A Quiet Harbour",
    abbrev="QH",
    author=None,
    topics=(),
    sections=2,
    paragraphs_per_section=2,
    tree_index=None,
    **kwargs,
):
    """
    A whole small book: author, flow, nested sections, pages, blocks, segments.

    Returns the Book. Everything else is reachable from it, which is what a test
    wants -- `book.sections.all()`, `book.flows.first()`, and so on.

    The section tree is one root with `sections` children, so both the
    roots-only case and the nested case are covered by one fixture. Page numbers
    run from 1 and every content block gets exactly one block on one page, which
    keeps `first_page()`/`last_page()` predictable.

    `tree_index` is this book's label in the globally unique `path` column, and
    defaults to the next free one. It has to be book-scoped: production numbers
    roots 0, 1, 2 ... across the whole table, and a fixture that writes
    `path='main'` works for exactly one book and then collides. See the module
    docstring of vault/models/structure.py for what the two ltree columns hold.
    """
    author = author or make_author()
    book = Book.objects.create(
        machine_name=machine_name,
        title=title,
        abbrev=abbrev,
        language="en",
        by_author=author,
        **kwargs,
    )
    book.by_authors.add(author)
    for topic in topics:
        book.topics.add(topic)

    if tree_index is None:
        # The next free root label. Counting root sections rather than books,
        # because it is the section table the label has to be unique in.
        tree_index = LSSection.objects.filter(path_full="main").count()

    layout = TSNamedLayout.objects.create(
        of_book=book, name="p-odd.col1", layout_info={"columns": 1}
    )
    flow = LSFlow.objects.create(
        of_book=book,
        name="main",
        properties={"flow_section_structure": ["chapter", "section"]},
    )

    root = make_section(
        book,
        path=str(tree_index),
        path_full="main",
        path_id="main",
        title="Main",
        level_type=LSSection.LevelType.PART,
        order_key=0,
    )
    flow.root_section = root
    flow.save(update_fields=["root_section"])

    page_number = 0
    for index in range(1, sections + 1):
        section = make_section(
            book,
            path=f"{tree_index}.{index - 1}",
            path_full=f"main.ch{index}",
            path_id=f"ch{index}",
            title=f"Chapter {index}",
            number_code=f"Chapter {index}",
            level_type=LSSection.LevelType.CHAPTER,
            order_key=index,
        )
        contents = []
        for position in range(paragraphs_per_section):
            page_number += 1
            page = make_page(book, page_number, layout=layout, flow=flow)
            content = make_content(
                section,
                path_id=f"{position}.p",
                text=PARAGRAPHS[(page_number - 1) % len(PARAGRAPHS)],
                order_key=position,
                page=page,
            )
            contents.append(content)

        # The caches the ingest maintains. A fixture that leaves them unset
        # gives a section with no first page, which reads as a data bug.
        section.first_real_content = contents[0]
        section.last_real_content = contents[-1]
        section.save(update_fields=["first_real_content", "last_real_content"])

        make_root_segment(section, contents)
        make_manifest(section)

    return book


def make_section(book, *, path, path_full, path_id, title, **kwargs):
    return LSSection.objects.create(
        of_book=book,
        path=path,
        path_full=path_full,
        path_id=path_id,
        title_html=f"<h1>{title}</h1>",
        title_text=title,
        pure_title=title,
        **kwargs,
    )


def make_page(book, page_number, *, layout=None, flow=None):
    """A page, with the one content area every block hangs off."""
    page = Page.objects.create(
        of_book=book,
        page_number=page_number,
        path_id=f"p{page_number}",
        ppageno=str(page_number),
        lpageno=page_number,
    )
    TSContentArea.objects.create(
        of_page=page,
        path_id="a0",
        hocr_id=f"carea_{page_number}_0",
        using_layout=layout,
        containing_flow=flow,
    )
    return page


def make_content(section, *, path_id, text, order_key=0, page=None):
    """
    A content block, and -- if a page is given -- the block that puts it on that
    page. Setting `first_real_block` is what makes `first_page()` answer.
    """
    content = LSContent.objects.create(
        in_section=section,
        path_id=path_id,
        order_key=order_key,
        content_type=LSContent.ContentType.PARAGRAPH,
        content_text=text,
        content_json={"lines": [{"words": text.split()}]},
    )
    if page is not None:
        area = page.content_areas.first()
        block = TSBlockElement.objects.create(
            in_ts_carea=area,
            in_ls_content=content,
            path_id=f"{order_key}.p.0",
            path_full=f"{section.path_full}.{order_key}",
            hocr_level=TSBlockElement.HOCRType.PARAGRAPH,
        )
        content.first_real_block = block
        content.last_real_block = block
        content.save(update_fields=["first_real_block", "last_real_block"])
    return content


def make_root_segment(section, contents):
    """
    The section's own root segment: `owned_by=None`, covering every block.

    `owned_by` is what separates the book's own segmentation from a reader's, and
    `get_shared_root_segment()` looks for exactly this row.
    """
    segment = LSSegment.objects.create(
        in_section=section,
        # An ltree label may hold only word characters, so the section's
        # dotted path becomes underscores rather than nesting segments under it.
        path=str(section.path).replace(".", "_") + "_seg0",
        path_id="seg0",
        is_root=True,
        is_leaf=True,
        coverage_spec={
            "paragraph_first": 0,
            "paragraph_last": max(len(contents) - 1, 0),
            "character_first": None,
            "character_last": None,
        },
    )
    segment.covers_content.set(contents)
    return segment


def make_manifest(section, *, facets=(), facet_contexts=(), essentials=()):
    """
    A section's processing manifest.

    Empty `completed` lists by default, which is the honest state for a fixture:
    nothing has been generated. Pass names in to say work is done -- that is the
    whole convention, and a test for invalidation sets them and then checks they
    are gone.

    **Idempotent, by `update_or_create`.** A section has exactly one processing
    manifest; every reader finds it with `.first()`. `make_book` already gives
    each chapter an empty one, so a plain `create` here would make a second and
    the test would then be reading the empty one -- a fixture bug that looks
    exactly like the invalidation failing.
    """
    manifest = SectionInfoRecord.ProcessingManifest()
    manifest.completed.facets = list(facets)
    manifest.completed.facet_contexts = list(facet_contexts)
    manifest.completed.essentials = list(essentials)
    record, _ = SectionInfoRecord.objects.update_or_create(
        of_section=section,
        kind=SectionInfoRecord.Kind.PROCESSING_MANIFEST,
        defaults={
            "of_section_pf": str(section.path_full),
            "in_book_mn": section.of_book.machine_name,
            "content_js": manifest.model_dump(mode="json"),
        },
    )
    return record


def make_content_manifest(content_block, *, facets=(), essentials=()):
    """
    A content block's processing manifest.

    The block-level twin of `make_manifest`. A block's manifest has no
    `facet_contexts`: clustering is a section-level result, so the model's own
    PMCompleted does not carry the field.
    """
    manifest = ContentInfoRecord.ProcessingManifest()
    manifest.completed.facets = list(facets)
    manifest.completed.essentials = list(essentials)
    return ContentInfoRecord.objects.create(
        of_content=content_block,
        of_content_pi=content_block.path_id,
        in_section_pf=str(content_block.in_section.path_full),
        in_book_mn=content_block.in_section.of_book.machine_name,
        kind=ContentInfoRecord.Kind.PROCESSING_MANIFEST,
        content_js=manifest.model_dump(mode="json"),
    )


def make_digest(section, *, caption="A quiet harbour", absorbed=False, own=None, **kwargs):
    """
    A section digest, in one of the three states a real one can be in.

    Plain: a **legacy** digest, written before the pyramid existed. No `own_*`
    values, which is precisely what `has_own_representation` reads to find the
    old ones -- the manifest cannot tell you, since it says 'digest' and is not
    wrong.

    `own=True`: the pyramid's downward step has run. The five prose fields and
    their `own_*` copies agree, and `absorbed_at` is unset: this describes the
    section alone.

    `absorbed=True`: the upward step has run too. Implies `own`, because an
    absorbed digest without an own-text copy to fall back to cannot be undone.
    """
    from django.utils import timezone

    fields = {
        "caption": caption,
        "theme": "Arrival and silence",
        "prose_summary": "A stranger arrives and the town goes quiet.",
        "brief_summary": "A stranger arrives.",
        "llm_summary": "Arrival; silence; the tide turns.",
    }
    fields.update(kwargs)
    if absorbed:
        fields["absorbed_at"] = timezone.now()
    if absorbed or own:
        for key in ("caption", "theme", "prose_summary", "brief_summary", "llm_summary"):
            fields.setdefault(f"own_{key}", fields[key])
    return EssentialDigest.objects.create(
        in_section=section,
        in_section_pf=str(section.path_full),
        in_book_mn=section.of_book.machine_name,
        **fields,
    )


def make_outline(section, **kwargs):
    segments = kwargs.pop(
        "segments",
        {
            "paragraph_segments": [
                {
                    "ranges": ["0-1"],
                    "caption": "The arrival",
                    "description": "The stranger reaches the harbour.",
                    "keywords": ["arrival", "harbour"],
                }
            ]
        },
    )
    return EssentialOutline.objects.create(
        in_section=section,
        in_section_pf=str(section.path_full),
        in_book_mn=section.of_book.machine_name,
        segments=segments,
        **kwargs,
    )


def make_essential_application(book, **kwargs):
    options = {"use_section_digest": True, "use_section_outline": True}
    options.update(kwargs)
    return EssentialApplication.objects.create(book=book, **options)


def make_identity(
    *, name="Edward Hyde", qid="Q123456", facet=None, dossier=False, **kwargs
):
    if dossier:
        from django.utils import timezone

        kwargs.setdefault("llm_wikipedia", f"{name}, in brief.")
        kwargs.setdefault("llm_corpus", f"{name}, as this corpus has him.")
        kwargs.setdefault("dossier_built_at", timezone.now())
    return FoundIdentity.objects.create(
        name=name, wikidata_qid=qid, of_facet=facet, **kwargs
    )


def make_finding(section, facet, *, name="Mr Hyde", identity=None, content=None):
    """
    A context with one occurrence in it: the unit the reader draws as a chip.

    Returns (context, occurrence). The occurrence's scope follows from whether a
    content block was given, which is the rule `derive_finding_scope` encodes.
    """
    context = FindingContext.objects.create(
        of_facet=facet,
        of_identity=identity,
        in_section=section,
        in_section_pf=str(section.path_full),
        in_book_mn=section.of_book.machine_name,
        name_probably=name,
    )
    content = content or section.contents.first()
    occurrence = FindingOccurrence.objects.create(
        of_context=context,
        of_facet=facet,
        scope=(
            FindingOccurrence.Scope.CONTENT
            if content is not None
            else FindingOccurrence.Scope.SECTION
        ),
        in_book=section.of_book,
        in_book_mn=section.of_book.machine_name,
        in_section=section,
        in_section_pf=str(section.path_full),
        in_block=content,
        in_block_pi=content.path_id if content is not None else None,
        on_page=content.first_page() if content is not None else None,
        name=name,
        description="Named on arrival.",
        quote="Mr Hyde arrived on the fourth morning",
    )
    return context, occurrence


def make_candidate(identity, context, *, probability=None, **kwargs):
    """
    A proposal that `context` is `identity`.

    With no probability it stays at the triage stage, which is where most
    candidates sit and what the ordering's nulls_last exists for.
    """
    if probability is not None:
        kwargs.setdefault("stage", FindingCandidate.Stage.COMPARED)
        kwargs.setdefault("probability", probability)
        kwargs.setdefault("reasoning", "The dates and the harbour agree.")
    return FindingCandidate.objects.create(
        of_identity=identity,
        of_context=context,
        of_facet=context.of_facet,
        in_book_mn=context.in_book_mn,
        in_section_pf=context.in_section_pf,
        **kwargs,
    )


def make_search_block(section, *, text=None, order_key=0):
    """
    One retrievable span over a section's content.

    `search_pg_fts` is left NULL: the column is filled by the ingest's own
    SearchVector update, and a test that cares about full-text search should set
    it explicitly so it is obvious that is what is being tested.
    """
    contents = list(section.contents.order_by("order_key"))
    text = text or "\n\n".join(c.content_text for c in contents)
    return SearchBlock.objects.create(
        of_section=section,
        order_key=order_key,
        num_tokens=len(text.split()),
        text=text,
        language=section.of_book.language,
        first_included=contents[0] if contents else None,
        last_included=contents[-1] if contents else None,
        used_contents=[c.id for c in contents],
    )


def make_library(*, books=2):
    """
    A whole small library, for `make_dummy_library` and for any test that wants
    more than one book: a topic tree, two books, one facet applied to each, one
    identity shared between them, and a candidate awaiting review.

    Returns a dict, because a tuple of nine things is unreadable at the call site.
    """
    history = make_topic(path="history", name="History")
    maritime = make_topic(path="history.maritime", name="Maritime History")

    facet = make_facet()
    identity = make_identity(facet=facet, dossier=True)

    for index in range(books):
        book = make_book(
            machine_name=f"quiet-harbour-{index + 1}",
            title=f"A Quiet Harbour, volume {index + 1}",
            abbrev=f"QH{index + 1}",
            topics=[maritime],
        )
        make_facet_application(facet, book=book)
        make_essential_application(book)

        for position, section in enumerate(book.sections.exclude(path_full="main")):
            make_digest(section, caption=f"Chapter {position + 1}", absorbed=True)
            make_outline(section)
            make_search_block(section)
            # The first book's findings are identified; the second's are not,
            # so the candidate work area has something to review.
            context, _ = make_finding(
                section, facet, identity=identity if index == 0 else None
            )
            if index != 0:
                make_candidate(identity, context, probability=0.82)

    return {
        "topics": [history, maritime],
        "facet": facet,
        "identity": identity,
        "books": list(Book.objects.order_by("machine_name")),
    }

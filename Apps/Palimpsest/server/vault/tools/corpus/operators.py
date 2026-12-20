"""
Evaluating a corpus query node.

Every operator is a function from a `DataNode` to a `DataNode`. `evaluate`
dispatches on `op_kind`; the rest is one function per kind.

**Two operators refuse rather than return nothing.** `search_fuzzy_search` wants
textdistance and `search_semantic_vector` wants an embedding model, and neither
is in this backend. Returning an empty result would read as "the corpus contains
no match", which is a lie about the library; `NotMigrated` says what actually
happened and the view turns it into a 501.

The study object kinds pass through. Their id lists survive every union,
intersection and picking step untouched -- which is what the picking operator
already did -- but `representation` cannot turn them into querysets, because
those models live on the study side. The lists arriving and leaving unchanged is
the honest behaviour: a corpus naming a conversation is not corrupted by passing
through here, it simply finds nothing in the library.
"""

import logging

from django.db.models import Q, QuerySet

from vault.models import (
    Author,
    Book,
    ContentInfoRecord,
    FoundIdentity,
    LSContent,
    LSSection,
    LSSegment,
    SearchBlock,
    SectionInfoRecord,
    SegmentInfoRecord,
)
from vault.tools.corpus.search import search_content_in_sections, search_searchblocks
from vault.tools.corpus.types import (
    ConversionOperator,
    EntityListsData,
    ENTITY_LIST_FIELDS,
    OperatorNodeAdapter,
    QUERYSET_FIELDS,
    QuerysetsData,
    RepresentationOperator,
    SequenceOperator,
)

logger = logging.getLogger(__name__)

# The object kinds that belong to the study side. Their ids travel; they never
# resolve to rows here. See the module docstring.
STUDY_KINDS = ("qa", "conversation", "conversation_turn", "article")


class NotMigrated(NotImplementedError):
    """
    An operator that is valid, understood, and not available in this backend.

    Distinct from NotImplementedError so a view can answer 501 with the reason
    rather than guessing at a 500.
    """


def parse(data):
    """Validate a corpus from JSON. The only door into this package."""
    return OperatorNodeAdapter.validate_python(data)


def evaluate(node, input_data=None):
    """Evaluate one operator node against its input."""
    handler = HANDLERS.get(node.op_kind)
    if handler is None:
        raise NotMigrated(
            f"The {node.op_kind!r} operator is not available in this backend."
        )
    result = handler(node, input_data)
    if logger.isEnabledFor(logging.DEBUG):
        logger.debug("corpus %s -> %s", node.op_kind, _describe(result))
    return result


def _describe(data):
    """A one-line count of what came out, for a debug log. Never in the hot path."""
    if data is None:
        return "nothing"
    if isinstance(data, EntityListsData):
        parts = [
            f"{name.removesuffix('_ids')}={len(getattr(data, name))}"
            for name in ENTITY_LIST_FIELDS
            if getattr(data, name)
        ]
    else:
        parts = [
            name.removesuffix("_qs")
            for name in QUERYSET_FIELDS
            if getattr(data, name) is not None
        ]
    return ", ".join(parts) or "empty"


# ---------------------------------------------------------------------------
# Higher-order operators
# ---------------------------------------------------------------------------


def eval_sequence(op, input_data=None):
    current = input_data
    for node in op.operators:
        current = evaluate(node, current)
    return current


def eval_union(op, input_data=None):
    return _combine(op, input_data, mode="union")


def eval_intersection(op, input_data=None):
    return _combine(op, input_data, mode="intersection")


def _combine(op, input_data, mode):
    results = [evaluate(child, input_data) for child in op.operators]
    if not results:
        return EntityListsData(data_kind="entitylists")
    if any(isinstance(r, QuerysetsData) for r in results):
        return merge_querysets(results, mode)
    return merge_entity_lists(results, mode)


def merge_entity_lists(nodes, mode):
    if not nodes:
        return EntityListsData(data_kind="entitylists")

    merged = {"data_kind": "entitylists"}
    for name in ENTITY_LIST_FIELDS:
        sets = [set(getattr(node, name)) for node in nodes]
        if mode == "union":
            combined = set().union(*sets)
        else:
            combined = sets[0].intersection(*sets[1:]) if sets else set()
        # Sorted, so a response is reproducible rather than at the mercy of
        # set iteration order.
        merged[name] = sorted(combined)
    return EntityListsData(**merged)


def merge_querysets(nodes, mode):
    """
    Merge into one QuerysetsData, converting any id lists on the way in.

    Querysets combine with | and & and stay lazy. Anything already materialised
    into a list -- which a sliced search result is -- is merged by id instead,
    because Django refuses to combine a sliced queryset.
    """
    converted = []
    for node in nodes:
        if isinstance(node, EntityListsData):
            converted.append(
                eval_representation(
                    RepresentationOperator(
                        op_kind="representation", representation="querysets"
                    ),
                    node,
                )
            )
        else:
            converted.append(node)

    merged = {"data_kind": "querysets"}
    for name in QUERYSET_FIELDS:
        values = [
            getattr(node, name)
            for node in converted
            if getattr(node, name) is not None
        ]
        if not values:
            merged[name] = None
        elif all(isinstance(v, QuerySet) for v in values):
            combined = values[0]
            for value in values[1:]:
                combined = combined | value if mode == "union" else combined & value
            merged[name] = combined.distinct()
        else:
            merged[name] = _merge_materialised(values, mode)
    return QuerysetsData(**merged)


def _merge_materialised(values, mode):
    if mode == "union":
        out, seen = [], set()
        for value in values:
            for item in list(value):
                if item.id not in seen:
                    out.append(item)
                    seen.add(item.id)
        return out

    common = None
    for value in values:
        ids = {item.id for item in list(value)}
        common = ids if common is None else (common & ids)
    if not common:
        return []
    return [item for item in list(values[0]) if item.id in common]


# ---------------------------------------------------------------------------
# Conversion: resolving authors and books down to sections
# ---------------------------------------------------------------------------

CONVERTIBLE_INPUTS = {"author", "book", "section"}


def eval_conversion(op, input_data=None):
    if not input_data:
        return EntityListsData(data_kind="entitylists")
    if not isinstance(input_data, EntityListsData):
        # **The engine completes the graph here.** Conversion works on ids, and
        # what arrived is querysets; the missing step is a representation
        # operator, and inserting it is the documented behaviour (see the graph
        # methodology, section 7) rather than refusing and telling the caller to
        # add one. `merge_querysets` already inserts the mirror-image step, and
        # the two now agree.
        input_data = eval_representation(
            RepresentationOperator(
                op_kind="representation", representation="entitylists"
            ),
            input_data,
        )

    for kind in op.input_types:
        if kind not in CONVERTIBLE_INPUTS:
            raise NotMigrated(f"Conversion from {kind!r} is not supported.")

    section_ids = set()

    if "author" in op.input_types and input_data.author_ids:
        section_ids.update(
            _sections_under(
                LSSection.objects.filter(
                    of_book__by_author_id__in=input_data.author_ids
                ),
                op.conversion,
                "author",
            )
        )

    if "book" in op.input_types and input_data.book_ids:
        section_ids.update(
            _sections_under(
                LSSection.objects.filter(of_book_id__in=input_data.book_ids),
                op.conversion,
                "book",
            )
        )

    if "section" in op.input_types and input_data.section_ids:
        section_ids.update(_sections_from_sections(input_data.section_ids, op.conversion))

    if op.output_type == "section":
        return EntityListsData(data_kind="entitylists", section_ids=sorted(section_ids))

    if op.output_type == "searchblock":
        searchblock_ids = set()
        if section_ids:
            # Both routes a search block can reach a section by: directly, and
            # through a section-level info record.
            searchblock_ids.update(
                SearchBlock.objects.filter(
                    of_section_id__in=section_ids
                ).values_list("id", flat=True)
            )
            searchblock_ids.update(
                SearchBlock.objects.filter(
                    of_section_info__of_section_id__in=section_ids
                ).values_list("id", flat=True)
            )
        return EntityListsData(
            data_kind="entitylists", searchblock_ids=sorted(searchblock_ids)
        )

    raise NotMigrated(f"Conversion to {op.output_type!r} is not implemented.")


def _sections_under(queryset, conversion, from_kind):
    """
    An author's or a book's sections.

    `children` means the top-level sections only, which is `path_full` at depth
    1 -- a book's flow roots. `descendants` means every section in the book.
    """
    if conversion == "children":
        return queryset.filter(path_full__depth=1).values_list("id", flat=True)
    if conversion == "descendants":
        return queryset.values_list("id", flat=True)
    raise NotMigrated(
        f"Conversion {from_kind!r} -> ... with {conversion!r} is not supported."
    )


def _sections_from_sections(section_ids, conversion):
    if conversion == "self":
        return set(section_ids)

    if conversion not in ("children", "descendants"):
        raise NotMigrated(
            f"Conversion 'section' -> ... with {conversion!r} is not supported."
        )

    # One query for the named sections, then one per section for the subtree:
    # children() and descendants() are each a path-prefix query, and there is no
    # bulk form in django_ltree. A corpus names a handful of sections by hand,
    # so this is bounded by what a person clicked.
    found = set()
    for section in LSSection.objects.filter(id__in=section_ids):
        if conversion == "children":
            found.update(section.children().values_list("id", flat=True))
        else:
            # Descendants plus self: a corpus naming a chapter means the chapter
            # and everything in it.
            found.add(section.id)
            found.update(section.descendants().values_list("id", flat=True))
    return found


# ---------------------------------------------------------------------------
# Representation: ids <-> querysets
# ---------------------------------------------------------------------------

# Which model answers for each entity-list field. The four study kinds are
# absent on purpose -- their ids pass through and never become rows.
MODELS_BY_FIELD = {
    "author_ids": Author,
    "book_ids": Book,
    "section_ids": LSSection,
    "segment_ids": LSSegment,
    "content_ids": LSContent,
    "section_inforecord_ids": SectionInfoRecord,
    "segment_inforecord_ids": SegmentInfoRecord,
    "content_inforecord_ids": ContentInfoRecord,
    "entity_ids": FoundIdentity,
    "searchblock_ids": SearchBlock,
}


def eval_representation(op, input_data=None):
    if not input_data:
        if op.representation == "entitylists":
            return EntityListsData(data_kind="entitylists")
        return QuerysetsData(data_kind="querysets")

    if input_data.data_kind == op.representation:
        return input_data

    if op.representation == "querysets":
        if not isinstance(input_data, EntityListsData):
            raise ValueError("Entity lists are needed to convert to querysets")

        built = {"data_kind": "querysets"}
        for name in ENTITY_LIST_FIELDS:
            ids = getattr(input_data, name)
            model = MODELS_BY_FIELD.get(name)
            field = name.removesuffix("_ids") + "_qs"
            if model is None or not ids:
                # None, not an empty queryset: "no scope of this kind" and "a
                # scope of this kind that is empty" are different answers, and
                # the search operators branch on which they got.
                built[field] = None
            else:
                built[field] = model.objects.filter(id__in=ids)
        return QuerysetsData(**built)

    if not isinstance(input_data, QuerysetsData):
        raise ValueError("Querysets are needed to convert to entity lists")

    built = {"data_kind": "entitylists"}
    for name in ENTITY_LIST_FIELDS:
        value = getattr(input_data, name.removesuffix("_ids") + "_qs")
        built[name] = _ids_of(value)
    return EntityListsData(**built)


def _ids_of(queryset_or_list):
    if queryset_or_list is None:
        return []
    if isinstance(queryset_or_list, list):
        return [obj.id for obj in queryset_or_list]
    return list(queryset_or_list.values_list("id", flat=True))


# ---------------------------------------------------------------------------
# Picking: what the reader selected
# ---------------------------------------------------------------------------


def eval_picking(op, input_data=None):
    """
    Resolve the reader's selection into ids, step by step.

    Each step either includes or excludes what it resolves, so a corpus can say
    "this author, but not that book". `expansion` says how far down to reach
    from each picked object, and `properties` says what to collect from the
    sections that result.
    """
    collected = {
        name: set(getattr(input_data, name))
        if isinstance(input_data, EntityListsData)
        else set()
        for name in ENTITY_LIST_FIELDS
    }

    for step in op.steps:
        picked = _resolve_step_selection(step)
        picked.update(_resolve_step_properties(step, picked["section_ids"]))

        for name, ids in picked.items():
            if step.strategy == "include":
                collected[name].update(ids)
            else:
                collected[name].difference_update(ids)

    return EntityListsData(
        data_kind="entitylists",
        **{name: sorted(ids) for name, ids in collected.items()},
    )


def _resolve_step_selection(step):
    """Authors, books and sections named by one step, expanded as it asks."""
    author_ids, book_ids, section_ids = set(), set(), set()

    for obj in step.selection:
        if obj.obj_kind == "author":
            author_ids.add(obj.id)
            if step.expansion in ("children", "descendants"):
                books = Book.objects.filter(by_author_id=obj.id)
                book_ids.update(books.values_list("id", flat=True))
                if step.expansion == "descendants":
                    section_ids.update(
                        LSSection.objects.filter(of_book__in=books).values_list(
                            "id", flat=True
                        )
                    )

        elif obj.obj_kind == "book":
            book_ids.add(obj.id)
            if step.expansion == "children":
                section_ids.update(
                    LSSection.objects.filter(
                        of_book_id=obj.id, path_full__depth=1
                    ).values_list("id", flat=True)
                )
            elif step.expansion == "descendants":
                section_ids.update(
                    LSSection.objects.filter(of_book_id=obj.id).values_list(
                        "id", flat=True
                    )
                )

        elif obj.obj_kind == "section":
            section_ids.add(obj.id)
            if step.expansion in ("children", "descendants"):
                section = LSSection.objects.filter(id=obj.id).first()
                if section is not None:
                    reach = (
                        section.children()
                        if step.expansion == "children"
                        else section.descendants()
                    )
                    section_ids.update(reach.values_list("id", flat=True))

    return {"author_ids": author_ids, "book_ids": book_ids, "section_ids": section_ids}


def _resolve_step_properties(step, section_ids):
    """What to collect from the sections a step resolved to."""
    segment_ids, content_ids = set(), set()
    section_records, segment_records, content_records = set(), set(), set()

    if step.properties == "contents":
        content_ids.update(
            LSContent.objects.filter(in_section_id__in=section_ids).values_list(
                "id", flat=True
            )
        )
        segment_ids.update(
            LSSegment.objects.filter(in_section_id__in=section_ids).values_list(
                "id", flat=True
            )
        )
    elif step.properties in ("section_summaries_v1", "section_entities_v1"):
        kind = (
            SectionInfoRecord.Kind.SUMMARY
            if step.properties == "section_summaries_v1"
            else SectionInfoRecord.Kind.NAMED_ENTITIES
        )
        section_records.update(
            SectionInfoRecord.objects.filter(
                of_section_id__in=section_ids, kind=kind
            ).values_list("id", flat=True)
        )
    elif step.properties in ("contents_summaries_v1", "contents_entities_v1"):
        kind = (
            ContentInfoRecord.Kind.SUMMARY
            if step.properties == "contents_summaries_v1"
            else ContentInfoRecord.Kind.NAMED_ENTITIES
        )
        # Content records are reached by the denormalized section path, not by
        # an FK: that is how the column is written, and going through path_full
        # is what the old code did.
        paths = LSSection.objects.filter(id__in=section_ids).values_list(
            "path_full", flat=True
        )
        content_records.update(
            ContentInfoRecord.objects.filter(
                in_section_pf__in=paths, kind=kind
            ).values_list("id", flat=True)
        )

    return {
        "segment_ids": segment_ids,
        "content_ids": content_ids,
        "section_inforecord_ids": section_records,
        "segment_inforecord_ids": segment_records,
        "content_inforecord_ids": content_records,
    }


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def eval_search_postgres_fts(op, input_data=None):
    if not isinstance(input_data, QuerysetsData):
        raise ValueError("Postgres full-text search needs querysets as its scope")

    if op.output_type == "content":
        if input_data.section_qs is None:
            # Content output is scoped by sections and nothing else.
            return QuerysetsData(data_kind="querysets")
        return QuerysetsData(
            data_kind="querysets",
            content_qs=search_content_in_sections(
                query=op.query,
                num_results=op.num_results,
                search_type=op.fts_style,
                section_queryset=input_data.section_qs,
            ),
        )

    if op.output_type == "searchblock":
        scope, found = Q(), False

        if "author" in op.input_types and input_data.author_qs is not None:
            scope |= Q(of_section__of_book__by_author__in=input_data.author_qs)
            scope |= Q(
                of_section_info__of_section__of_book__by_author__in=input_data.author_qs
            )
            found = True
        if "book" in op.input_types and input_data.book_qs is not None:
            scope |= Q(of_section__of_book__in=input_data.book_qs)
            scope |= Q(of_section_info__of_section__of_book__in=input_data.book_qs)
            found = True
        if "section" in op.input_types and input_data.section_qs is not None:
            scope |= Q(of_section__in=input_data.section_qs)
            scope |= Q(of_section_info__of_section__in=input_data.section_qs)
            found = True
        if "content" in op.input_types and input_data.content_qs is not None:
            content_ids = list(input_data.content_qs.values_list("id", flat=True))
            if content_ids:
                scope |= Q(used_contents__overlap=content_ids)
                found = True
        if "segment" in op.input_types and input_data.segment_qs is not None:
            covered = list(
                LSContent.objects.filter(in_segments__in=input_data.segment_qs)
                .values_list("id", flat=True)
                .distinct()
            )
            if covered:
                scope |= Q(used_contents__overlap=covered)
                found = True
        if (
            "section_inforecord" in op.input_types
            and input_data.section_inforecord_qs is not None
        ):
            scope |= Q(of_section_info__in=input_data.section_inforecord_qs)
            found = True
        if (
            "content_inforecord" in op.input_types
            and input_data.content_inforecord_qs is not None
        ):
            scope |= Q(of_content_info__in=input_data.content_inforecord_qs)
            found = True

        # 'qa' is deliberately absent: SearchBlock.of_qa is a production column
        # this backend's model does not carry, so a study-scoped block search
        # cannot be answered here. See vault/compat.py.

        if not found:
            return QuerysetsData(data_kind="querysets")

        return QuerysetsData(
            data_kind="querysets",
            searchblock_qs=search_searchblocks(
                query=op.query,
                num_results=op.num_results,
                search_type=op.fts_style,
                searchblock_queryset=SearchBlock.objects.filter(scope),
            ),
        )

    # Any other output type is simply not searched for, as before.
    return QuerysetsData(data_kind="querysets")


def eval_search_fuzzy(op, input_data=None):
    raise NotMigrated(
        "Fuzzy search is not available in this backend: it needs the "
        "textdistance scoring that lives with the old server. Use "
        "search_postgres_fts instead."
    )


def eval_search_semantic(op, input_data=None):
    raise NotMigrated(
        "Semantic vector search is not available in this backend: it needs an "
        "embedding model, which is not loaded here. The embeddings themselves "
        "are in the database and the index is built, so this is the only "
        "missing piece."
    )


HANDLERS = {
    "sequence": eval_sequence,
    "union": eval_union,
    "intersection": eval_intersection,
    "picking": eval_picking,
    "conversion": eval_conversion,
    "representation": eval_representation,
    "search_postgres_fts": eval_search_postgres_fts,
    "search_fuzzy_search": eval_search_fuzzy,
    "search_semantic_vector": eval_search_semantic,
}


# ---------------------------------------------------------------------------
# Completing a graph
# ---------------------------------------------------------------------------


def searchblock_chain():
    """
    The steps that take picked objects down to search blocks, as querysets.

    Sections first -- a picked author means every section of every book they
    wrote -- then the blocks derived from those sections, then querysets,
    because that is the representation anything downstream of a corpus wants.
    """
    return [
        ConversionOperator(
            op_kind="conversion",
            conversion="descendants",
            input_types=["author", "book", "section"],
            output_type="section",
        ),
        ConversionOperator(
            op_kind="conversion",
            conversion="descendants",
            input_types=["section"],
            output_type="searchblock",
        ),
        RepresentationOperator(op_kind="representation", representation="querysets"),
    ]


def complete_for_searchblocks(node):
    """
    Append the steps a graph needs to reach search blocks, where it omits them.

    **The reader's screen builds a union of branches, and a branch may be a
    picking operator and nothing else** -- "these three chapters", with no
    statement of what to do with them. A graph like that describes material
    without saying how to reach it, and the engine is allowed to say the rest:
    see the graph methodology, section 7. Nothing is rejected for being
    incomplete, and a graph that already names its own route is left exactly as
    it is.

    Where the completion goes depends on what the node is:

      * a **sequence** is a chain, so the steps go on the end of it;
      * a **union or an intersection** is a fan of independent branches, and
        each branch is completed on its own. Completing the fan as a whole would
        merge a search branch's blocks with a picking branch's sections and then
        convert the merged thing to sections, silently discarding every hit the
        search had found;
      * anything else is wrapped in a sequence with the steps after it.

    The node is modified in place and returned. It is the caller's own parsed
    graph -- the endpoints parse a fresh one per request -- and a copy would
    only make the stored `query` disagree with what was evaluated.
    """
    if node.op_kind in ("union", "intersection"):
        if not yields_searchblocks(node):
            node.operators = [
                complete_for_searchblocks(child) for child in node.operators
            ]
        return node

    if yields_searchblocks(node):
        return node

    if node.op_kind == "sequence":
        node.operators.extend(searchblock_chain())
        return node

    return SequenceOperator(
        op_kind="sequence",
        group_name="completed",
        group_purpose="searching",
        operators=[node, *searchblock_chain()],
    )


def yields_searchblocks(node):
    """
    Whether evaluating `node` ends in search blocks, read off the declarations.

    Static, and deliberately so: it reads `output_type`, which every conversion
    and every search operator declares, and never evaluates anything. A sequence
    is judged by its **last** declaring step, because a chain that converts to
    search blocks and then onwards to sections has moved away again. Picking and
    representation declare no output type and are transparent here -- picking is
    judged by what follows it, and representation changes how data travels
    rather than what it is.
    """
    if node.op_kind in ("union", "intersection"):
        # Every branch, because one branch short of search blocks is a graph
        # that still needs completing -- in that branch.
        return bool(node.operators) and all(
            yields_searchblocks(child) for child in node.operators
        )

    if node.op_kind == "sequence":
        for child in reversed(node.operators):
            if child.op_kind in ("sequence", "union", "intersection"):
                return yields_searchblocks(child)
            if getattr(child, "output_type", None) is not None:
                return child.output_type == "searchblock"
        return False

    return getattr(node, "output_type", None) == "searchblock"


def section_queryset_from(data_node):
    """
    Every section a data node reaches, as a queryset.

    **This builds a one-node graph and evaluates it, which is the toolbox being
    used as intended.** The operators are for code as much as for the reader's
    screen; what the screen needs is to be kept from composing a graph that
    cannot work, and code that names an operator and its parameters outright has
    already said what it means. The same holds for an agent composing one later.

    What code and agents can both do is drift from a vocabulary that keeps
    growing -- the one here has `conversion`, `descendants` and three input
    kinds hard-coded -- so a cheap validity check over an assembled graph will
    earn its place. It does not exist yet, and this is where its absence would
    first be felt.
    """
    resolved = eval_conversion(
        ConversionOperator(
            op_kind="conversion",
            conversion="descendants",
            input_types=["author", "book", "section"],
            output_type="section",
        ),
        data_node,
    )
    return LSSection.objects.filter(id__in=resolved.section_ids)

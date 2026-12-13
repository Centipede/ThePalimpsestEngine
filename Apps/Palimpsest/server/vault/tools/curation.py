"""
Hand curation of findings: the staff-side counterpart to the gather pipeline.

The gather run extracts one FindingOccurrence per mention and then asks a model
to cluster them into FindingContext groups. That clustering is imperfect -- it
splits one person over two contexts, lumps two people into one, leaves mentions
unclustered -- so staff need to merge, split, move and remove by hand, and to add
a finding the run missed.

Three rules govern everything here.

  * **Curation never writes a `completed` flag.** Those are the pipeline's record
    of its own work. Every operation appends a log entry through
    `manifests.log_only`, so a later gather run's skip decisions are unaffected.
    The doctrine is: gather first, then let staff clean up, never go back.

  * **Occurrences created by hand carry `extracted_data['manual'] = True`**, and
    the gather run's leftover-discard excludes those rows -- so a later run over
    an unflagged block cannot destroy curated work.

  * **Grouping only ever rewrites `of_context`.** Every operation requires the
    occurrences and the target context to share one facet and one section, which
    is what guarantees the denormalized `in_section_pf` / `in_book_mn` /
    `in_block_pi` columns never need to change and so cannot drift. A "merge
    across sections" request is therefore not a small extension of this module.

Every public function returns `(result, None)` or `(None, "error message")`. The
API turns the message into `{'error': msg}` with a 400, verbatim, so the messages
name the offending ids -- they are the entire error experience of the work area.
"""

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from vault.models import (
    Book,
    FacetQuery,
    FindingContext,
    FindingOccurrence,
    LSContent,
    LSSection,
    SectionInfoRecord,
    ContentInfoRecord,
    derive_finding_scope,
)
from vault.tools import manifests
from vault.tools.quotes import locate_quote

# Mirrors FindingContext.name_probably / FindingOccurrence.name.
NAME_MAX_LENGTH = 500


def _log_curation(operation, notes, section=None, block=None):
    """Record a curation operation, claiming no pipeline work was done."""
    if section is not None:
        manifests.log_only(SectionInfoRecord, section, operation, notes)
    if block is not None:
        manifests.log_only(ContentInfoRecord, block, operation, notes)


def _coerce_id_list(values, field_name):
    """De-duplicate while keeping order, so a double-checked box is not an error."""
    if not isinstance(values, (list, tuple)) or not values:
        return None, f"{field_name} must be a non-empty list of ids"
    try:
        return list(dict.fromkeys(int(v) for v in values)), None
    except (TypeError, ValueError):
        return None, f"{field_name} must be integers"


def _coerce_id(value, field_name):
    try:
        return int(value), None
    except (TypeError, ValueError):
        return None, f"{field_name} must be an integer"


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def validate_occurrence_group(
    occurrence_ids,
    target_context=None,
    require_context=None,
    require_homogeneous=True,
):
    """
    Fetch the occurrences named and check that they may be grouped.

    `target_context`      where they are headed; its facet and section join the
                          agreement check.
    `require_context`     they must already belong to this context (splitting,
                          moving out).
    `require_homogeneous` False for removal, which groups nothing and so
                          tolerates a mixed bag.
    """
    ids, error = _coerce_id_list(occurrence_ids, "occurrence_ids")
    if error:
        return None, error

    occurrences = list(
        FindingOccurrence.objects.select_related(
            "of_facet", "in_section", "in_block", "of_context"
        )
        .filter(pk__in=ids)
        .order_by("id")
    )
    missing = sorted(set(ids) - {o.pk for o in occurrences})
    if missing:
        return None, f"Unknown occurrence id(s): {missing}"

    # Only block-level findings may belong to a context. The section payload
    # selects a section-level finding by its scope, so putting one in a context
    # makes it vanish from that payload. Section-level findings are maintained
    # wholesale through the remove-records endpoint instead.
    #
    # A negative scope test rather than `scope == SECTION`: this is a refusal,
    # and anything that is not block-level has no business being curated at
    # block level -- which keeps holding when segment-level findings arrive,
    # without anyone having to revisit this line.
    #
    # The subquery_tag half stays as well. No writer currently produces a row
    # with both a block pointer and a subquery_tag, but that row is the one case
    # where this test and derive_finding_scope disagree, and the stricter of the
    # two answers is the right one here.
    section_level = sorted(
        o.pk
        for o in occurrences
        if o.scope != FindingOccurrence.Scope.CONTENT or o.subquery_tag
    )
    if section_level:
        return None, (
            f"Section-level findings cannot be curated at block level: {section_level}"
        )

    if require_context is not None:
        strays = sorted(
            o.pk for o in occurrences if o.of_context_id != require_context.pk
        )
        if strays:
            return None, (
                f"Occurrence(s) {strays} do not belong to context {require_context.pk}"
            )

    if require_homogeneous:
        facet_ids = {o.of_facet_id for o in occurrences}
        section_ids = {o.in_section_id for o in occurrences}
        if target_context is not None:
            facet_ids.add(target_context.of_facet_id)
            section_ids.add(target_context.in_section_id)
        # of_facet and in_section are SET_NULL, so an all-NULL set would sail
        # through an "all values equal" test on rows that are not actually
        # comparable. Refuse NULL outright.
        if None in facet_ids:
            return None, "Every occurrence and the target context must have a facet"
        if len(facet_ids) != 1:
            return None, "All occurrences and the target context must share one facet"
        if None in section_ids:
            return None, "Every occurrence and the target context must have a section"
        if len(section_ids) != 1:
            return None, "All occurrences and the target context must be in one section"

    return occurrences, None


def validate_context_group(contexts):
    """The mirror of the agreement check above, for contexts alone."""
    facet_ids = {c.of_facet_id for c in contexts}
    section_ids = {c.in_section_id for c in contexts}
    if None in facet_ids:
        return "Every context must have a facet"
    if len(facet_ids) != 1:
        return "All the contexts must share one facet"
    if None in section_ids:
        return "Every context must have a section"
    if len(section_ids) != 1:
        return "All the contexts must be in one section"
    return None


def _fetch_contexts(context_ids, field_name="source_context_ids", lock=False):
    ids, error = _coerce_id_list(context_ids, field_name)
    if error:
        return None, error

    queryset = FindingContext.objects.select_related(
        "of_facet", "of_identity", "in_section__of_book"
    )
    if lock:
        # of=('self',) so only the FindingContext rows are locked: a plain
        # FOR UPDATE over the select_related join would lock the section and
        # book rows too.
        queryset = queryset.select_for_update(of=("self",))

    # Ordered by pk so merge-target resolution among equally identified
    # contexts is reproducible rather than at the mercy of the planner.
    contexts = list(queryset.filter(pk__in=ids).order_by("pk"))
    missing = sorted(set(ids) - {c.pk for c in contexts})
    if missing:
        return None, f"Unknown context id(s): {missing}"
    return contexts, None


def resolve_merge_target(contexts, addressed_pk):
    """
    Which context survives a merge.

    **An identified context always survives**, whichever pk the request was
    addressed to: the identity is the expensive, human-made link, and the
    occurrences are what move. Two different identities among the sources is a
    refusal rather than a choice.
    """
    identified = [c for c in contexts if c.of_identity_id]
    if not identified:
        return next(c for c in contexts if c.pk == addressed_pk), None

    identity_ids = {c.of_identity_id for c in identified}
    if len(identity_ids) > 1:
        names = sorted(
            (c.of_identity.name or str(c.of_identity_id)) for c in identified
        )
        return None, (
            "Refusing to merge: the contexts carry different found identities "
            f"({', '.join(names)}). Unlink one of them first."
        )
    return identified[0], None


def cleanup_empty_contexts(contexts):
    """
    Delete whichever of these contexts is now holding nothing.

    The emptiness is **re-checked here, inside the caller's transaction**, rather
    than trusted from an earlier read: a context that just acquired an occurrence
    must not be deleted.
    """
    pks = {c.pk for c in contexts if c is not None and c.pk}
    if not pks:
        return []
    emptied = sorted(
        FindingContext.objects.filter(
            pk__in=pks, occurrences__isnull=True
        ).values_list("pk", flat=True)
    )
    if emptied:
        FindingContext.objects.filter(pk__in=emptied).delete()
    return emptied


def create_context_for(facet, section, name, user=None):
    """
    A new, unidentified context.

    The denormalized columns are stamped from the resolved section, never copied
    from another row's columns, so a stale value cannot propagate.
    """
    return FindingContext.objects.create(
        of_facet=facet,
        of_identity=None,
        in_section=section,
        in_section_pf=str(section.path_full),
        in_book_mn=section.of_book.machine_name,
        name_probably=(name or "")[:NAME_MAX_LENGTH],
        owned_by=user,
    )


# ---------------------------------------------------------------------------
# Section-level tools
# ---------------------------------------------------------------------------


def merge_finding_contexts(addressed, source_context_ids, name=None, user=None):
    """Fold the source contexts into one survivor and delete the ones left empty."""
    if not isinstance(source_context_ids, (list, tuple)) or not source_context_ids:
        return None, "source_context_ids must be a non-empty list of context ids"

    with transaction.atomic():
        contexts, error = _fetch_contexts(
            list(source_context_ids) + [addressed.pk], lock=True
        )
        if error:
            return None, error
        if len(contexts) < 2:
            return None, (
                f"source_context_ids must name at least one context other than "
                f"{addressed.pk}"
            )

        error = validate_context_group(contexts)
        if error:
            return None, error

        # Guard against the data anomaly of a section-level finding sitting in a
        # context: moving it would be wrong and deleting its context would
        # detach it, so refuse and name it.
        held = list(
            FindingOccurrence.objects.filter(of_context__in=contexts).values_list(
                "pk", flat=True
            )
        )
        if held:
            _, error = validate_occurrence_group(held, require_homogeneous=False)
            if error:
                return None, error

        target, error = resolve_merge_target(contexts, addressed.pk)
        if error:
            return None, error

        others = [c for c in contexts if c.pk != target.pk]
        moving = sorted(
            FindingOccurrence.objects.filter(of_context__in=others).values_list(
                "pk", flat=True
            )
        )
        if moving:
            # .update() bypasses auto_now, so modified_at is set by hand or the
            # curated rows would claim they were never touched.
            FindingOccurrence.objects.filter(pk__in=moving).update(
                of_context=target, modified_at=timezone.now()
            )

        if name:
            target.name_probably = name[:NAME_MAX_LENGTH]
            target.save(update_fields=["name_probably", "modified_at"])

        deleted = cleanup_empty_contexts(others)

        _log_curation(
            "merge_contexts",
            {
                "target_context": target.pk,
                "source_contexts": sorted(c.pk for c in others),
                "deleted_contexts": deleted,
                "moved_occurrences": len(moving),
            },
            section=target.in_section,
        )

    return {
        "target_context": target,
        "deleted_context_ids": deleted,
        "moved_occurrence_ids": moving,
    }, None


def move_occurrences_to_new_context(source, occurrence_ids, name=None, user=None):
    """
    Take the checked occurrences out of `source` and into a brand new,
    unidentified context. **This is the split tool**: splitting a group is
    moving part of it somewhere new.

    Refused for an identified source, because the identity says what the whole
    group is, and splitting it would leave that claim covering only part of the
    evidence.
    """
    with transaction.atomic():
        locked, error = _fetch_contexts([source.pk], "source context", lock=True)
        if error:
            return None, error
        source = locked[0]

        if source.of_identity_id:
            return None, (
                "Refusing to split an identified context: unlink the identity "
                "first, then split, then identify the parts."
            )

        occurrences, error = validate_occurrence_group(
            occurrence_ids, target_context=source, require_context=source
        )
        if error:
            return None, error

        section = source.in_section
        new_context = create_context_for(
            source.of_facet,
            section,
            name or occurrences[0].name or source.name_probably,
            user,
        )

        moving = sorted(o.pk for o in occurrences)
        FindingOccurrence.objects.filter(pk__in=moving).update(
            of_context=new_context, modified_at=timezone.now()
        )

        source_deleted = bool(cleanup_empty_contexts([source]))

        _log_curation(
            "split_context",
            {
                "source_context": source.pk,
                "new_context": new_context.pk,
                "moved_occurrences": moving,
                "source_deleted": source_deleted,
            },
            section=section,
        )

    return {
        "new_context": new_context,
        "source_context": None if source_deleted else source,
        "source_deleted": source_deleted,
        "moved_occurrence_ids": moving,
    }, None


def move_occurrences_to_existing_context(
    source, occurrence_ids, target_context_id, user=None
):
    """Move the checked occurrences out of `source` and into an existing context."""
    target_pk, error = _coerce_id(target_context_id, "target_context_id")
    if error:
        return None, error
    if target_pk == source.pk:
        return None, f"The target context {target_pk} is the source context"

    with transaction.atomic():
        contexts, error = _fetch_contexts(
            [source.pk, target_pk], "target_context_id", lock=True
        )
        if error:
            return None, error

        error = validate_context_group(contexts)
        if error:
            return None, error

        source = next(c for c in contexts if c.pk == source.pk)
        target = next(c for c in contexts if c.pk == target_pk)

        occurrences, error = validate_occurrence_group(
            occurrence_ids, target_context=target, require_context=source
        )
        if error:
            return None, error

        moving = sorted(o.pk for o in occurrences)
        FindingOccurrence.objects.filter(pk__in=moving).update(
            of_context=target, modified_at=timezone.now()
        )

        source_deleted = bool(cleanup_empty_contexts([source]))

        _log_curation(
            "move_occurrences",
            {
                "source_context": source.pk,
                "target_context": target.pk,
                "moved_occurrences": moving,
                "source_deleted": source_deleted,
            },
            section=target.in_section,
        )

    return {
        "target_context": target,
        "source_context": None if source_deleted else source,
        "source_deleted": source_deleted,
        "moved_occurrence_ids": moving,
    }, None


def remove_occurrences(occurrence_ids, delete_from_block=False, user=None):
    """
    Get rid of findings that should not be there.

    `delete_from_block=False` **detaches** them: the row survives with
    `of_context=NULL` and stays visible in the block payload, which is where an
    unclustered finding normally lives. `True` deletes the row outright. Either
    way, contexts left holding nothing are cleaned up.

    A mixed selection of facets and sections is allowed here: removal groups
    nothing, so there is nothing for the agreement rules to protect.
    """
    with transaction.atomic():
        occurrences, error = validate_occurrence_group(
            occurrence_ids, require_homogeneous=False
        )
        if error:
            return None, error

        context_pks = sorted({o.of_context_id for o in occurrences if o.of_context_id})
        contexts = list(
            FindingContext.objects.select_for_update(of=("self",)).filter(
                pk__in=context_pks
            )
        )

        pks = sorted(o.pk for o in occurrences)
        if delete_from_block:
            FindingOccurrence.objects.filter(pk__in=pks).delete()
            detached, deleted = [], pks
        else:
            FindingOccurrence.objects.filter(pk__in=pks).update(
                of_context=None, modified_at=timezone.now()
            )
            detached, deleted = pks, []

        deleted_context_ids = cleanup_empty_contexts(contexts)
        surviving = [c for c in contexts if c.pk not in deleted_context_ids]

        notes = {
            "detached_occurrences": detached,
            "deleted_occurrences": deleted,
            "deleted_contexts": deleted_context_ids,
        }
        sections = {o.in_section_id: o.in_section for o in occurrences if o.in_section_id}
        for section in sections.values():
            _log_curation("remove_occurrences", notes, section=section)
        if delete_from_block:
            blocks = {o.in_block_id: o.in_block for o in occurrences if o.in_block_id}
            for block in blocks.values():
                _log_curation("remove_occurrences", notes, block=block)

    return {
        "detached_occurrence_ids": detached,
        "deleted_occurrence_ids": deleted,
        "deleted_context_ids": deleted_context_ids,
        "affected_contexts": surviving,
    }, None


def add_occurrences_to_context(target, occurrence_ids, user=None):
    """Attach orphan occurrences, or move them from other contexts, to `target`."""
    with transaction.atomic():
        locked, error = _fetch_contexts([target.pk], "target context", lock=True)
        if error:
            return None, error
        target = locked[0]

        occurrences, error = validate_occurrence_group(
            occurrence_ids, target_context=target
        )
        if error:
            return None, error

        source_context_pks = sorted(
            {
                o.of_context_id
                for o in occurrences
                if o.of_context_id and o.of_context_id != target.pk
            }
        )
        source_contexts = list(
            FindingContext.objects.select_for_update(of=("self",)).filter(
                pk__in=source_context_pks
            )
        )

        moving = sorted(o.pk for o in occurrences)
        FindingOccurrence.objects.filter(pk__in=moving).update(
            of_context=target, modified_at=timezone.now()
        )

        deleted_context_ids = cleanup_empty_contexts(source_contexts)

        _log_curation(
            "add_occurrences_to_context",
            {
                "target_context": target.pk,
                "moved_occurrences": moving,
                "deleted_contexts": deleted_context_ids,
            },
            section=target.in_section,
        )

    return {
        "target_context": target,
        "moved_occurrence_ids": moving,
        "deleted_context_ids": deleted_context_ids,
    }, None


def cluster_occurrences_to_new_context(occurrence_ids, name=None, user=None):
    """Create a new context and move the named occurrences into it."""
    with transaction.atomic():
        occurrences, error = validate_occurrence_group(occurrence_ids)
        if error:
            return None, error

        first = occurrences[0]
        facet = first.of_facet
        section = first.in_section

        new_context = create_context_for(
            facet, section, name or first.name or first.quote, user
        )

        source_context_pks = sorted(
            {o.of_context_id for o in occurrences if o.of_context_id}
        )
        source_contexts = list(
            FindingContext.objects.select_for_update(of=("self",)).filter(
                pk__in=source_context_pks
            )
        )

        moving = sorted(o.pk for o in occurrences)
        FindingOccurrence.objects.filter(pk__in=moving).update(
            of_context=new_context, modified_at=timezone.now()
        )

        deleted_context_ids = cleanup_empty_contexts(source_contexts)

        _log_curation(
            "cluster_occurrences_to_new_context",
            {
                "new_context": new_context.pk,
                "moved_occurrences": moving,
                "deleted_contexts": deleted_context_ids,
            },
            section=section,
        )

    return {
        "new_context": new_context,
        "moved_occurrence_ids": moving,
        "deleted_context_ids": deleted_context_ids,
    }, None


# ---------------------------------------------------------------------------
# Block-level tools
# ---------------------------------------------------------------------------


def _resolve_block(block_id=None, book_mn=None, section_pf=None, block_pi=None):
    if block_id is not None:
        pk, error = _coerce_id(block_id, "block_id")
        if error:
            return None, error
        block = (
            LSContent.objects.select_related("in_section__of_book")
            .filter(pk=pk)
            .first()
        )
        if block is None:
            return None, f"Unknown block id {pk}"
        return block, None

    # LSContent.path_id is unique only within its section, so the whole triple
    # is required.
    if not (book_mn and section_pf and block_pi):
        return None, (
            "Name the block either by block_id, or by all three of book_mn, "
            "section_pf and block_pi"
        )

    book = Book.objects.filter(machine_name=book_mn).first()
    if book is None:
        return None, f"Unknown book machine name {book_mn!r}"
    section = LSSection.objects.filter(of_book=book, path_full=section_pf).first()
    if section is None:
        return None, f"Unknown section {section_pf!r} in book {book_mn!r}"
    block = (
        LSContent.objects.select_related("in_section__of_book")
        .filter(in_section=section, path_id=block_pi)
        .first()
    )
    if block is None:
        return None, f"Unknown content block {block_pi!r} in section {section_pf!r}"
    return block, None


def _resolve_facet(facet=None, facet_id=None):
    if facet_id is not None:
        pk, error = _coerce_id(facet_id, "facet_id")
        if error:
            return None, error
        found = FacetQuery.objects.filter(pk=pk).first()
        if found is None:
            return None, f"Unknown facet id {pk}"
        return found, None

    if not facet:
        return None, "facet (a machine name) or facet_id is required"
    found = FacetQuery.objects.filter(
        Q(machine_name_singular=facet) | Q(machine_name_plural=facet)
    ).first()
    if found is None:
        return None, f"Unknown facet {facet!r}"
    return found, None


def create_manual_occurrence(
    block_id=None,
    book_mn=None,
    section_pf=None,
    block_pi=None,
    facet=None,
    facet_id=None,
    quote=None,
    name=None,
    description=None,
    context_id=None,
    new_context=None,
    user=None,
):
    """
    Create a finding the gather run missed, from a quote the user supplies.

    The quote is located with the pipeline's own `locate_quote` so the reader can
    highlight it, but **a quote that cannot be found is still accepted** -- a
    human reading the page is a better witness than a fuzzy match, and the result
    reports whether it was located.

    `extracted_data` carries `manual=True`, which is what keeps a later gather
    run's leftover-discard from deleting this row.
    """
    quote = (quote or "").strip()
    if not quote:
        return None, "quote is required"
    if context_id is not None and new_context:
        return None, "Give either context_id or new_context, not both"

    block, error = _resolve_block(block_id, book_mn, section_pf, block_pi)
    if error:
        return None, error
    facet_obj, error = _resolve_facet(facet, facet_id)
    if error:
        return None, error

    section = block.in_section
    book = section.of_book

    span = locate_quote(quote, block.content_text or "")
    extracted_data = {"manual": True}
    if span:
        extracted_data["quote_start"], extracted_data["quote_end"] = span

    with transaction.atomic():
        target, created = None, False
        if context_id is not None:
            pk, error = _coerce_id(context_id, "context_id")
            if error:
                return None, error
            target = FindingContext.objects.filter(pk=pk).first()
            if target is None:
                return None, f"Unknown context id {pk}"
            if target.of_facet_id != facet_obj.pk:
                return None, f"Context {pk} is of another facet"
            if target.in_section_id != section.pk:
                return None, f"Context {pk} is in another section"
        elif new_context:
            wanted = (
                new_context.get("name_probably")
                if isinstance(new_context, dict)
                else None
            )
            target = create_context_for(
                facet_obj, section, wanted or name or quote[:NAME_MAX_LENGTH], user
            )
            created = True

        occurrence = FindingOccurrence.objects.create(
            of_facet=facet_obj,
            of_context=target,
            subquery_tag=None,
            # A hand-made finding is always against a block, so it is
            # content-level. Stated rather than left to the column default,
            # which is 'section'.
            scope=derive_finding_scope(in_block=block, in_section=section),
            in_book=book,
            in_book_mn=book.machine_name,
            in_section=section,
            in_section_pf=str(section.path_full),
            in_block=block,
            in_block_pi=block.path_id,
            name=(name or "")[:NAME_MAX_LENGTH],
            description=description or "",
            quote=quote,
            extracted_data=extracted_data,
            owned_by=user,
        )

        _log_curation(
            "manual_finding",
            {
                "occurrence": occurrence.pk,
                "facet": facet_obj.machine_name_plural,
                "block": block.path_id,
                "context": target.pk if target else None,
                "context_created": created,
                "quote_located": span is not None,
            },
            section=section,
            block=block,
        )

    return {
        "occurrence": occurrence,
        "target_context": target,
        "context_created": created,
        "quote_located": span is not None,
    }, None

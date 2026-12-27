"""
The processing manifest: the record of what has already been gathered.

One PROCESSING_MANIFEST info record per section, segment or content block holds a
`completed` block of binary flags plus an append-only `log`. Two rules govern
every write, and they are the reason the mechanism works at all:

  * **A flag is set only when the work genuinely finished.** A partial or failed
    run records its errors in the log and leaves the flag alone.
  * **A flag that is absent means nothing about that work is trusted.** A re-run
    is free to delete whatever leftovers it finds and regenerate from scratch.

So **an empty result is still a completed result**: a chapter that genuinely
mentions no people must end up flagged, or it is re-queried on every run for
ever. And clearing a name is how you ask for work to happen again -- which is
exactly what the maintenance endpoint does.

**This module reads, clears, and -- since December 2026 -- sets.** Setting a flag
is a claim that generation finished, so for as long as nothing here generated
anything the write half stayed behind with the old worker, and this docstring
said that when it arrived it would land beside the readers. It has: `vault/runner/`
walks phases now, and `update_manifest` is below, with the typed wrappers the
phase functions call. Nothing else changed -- the two rules above are what the
write path has to obey, and `log_only` stays a separate function precisely so
that the curation path cannot reach a flag.

Everything tolerates what is actually in the wild: no record at all,
`content_js` null, a payload predating one of the keys, or a key holding
something that is not a list. Anything unreadable reads as "not done", which is
the safe direction -- the cost is redoing work rather than losing it.
"""

import copy
import logging

from django.utils import timezone

from vault.models import (
    ContentInfoRecord,
    LSContent,
    LSSection,
    LSSegment,
    SectionInfoRecord,
    SegmentInfoRecord,
)

logger = logging.getLogger(__name__)

# The keys inside content_js['completed']. 'facet_contexts' only ever applies to
# sections, but reading it back as an empty list elsewhere is harmless and keeps
# the callers uniform.
COMPLETED_KEYS = ("facets", "facet_contexts", "essentials")

# Which FK on each record class points at its target.
FK_FIELDS = {
    SectionInfoRecord: "of_section",
    SegmentInfoRecord: "of_segment",
    ContentInfoRecord: "of_content",
}


def _fk_field(record_class):
    try:
        return FK_FIELDS[record_class]
    except KeyError:
        raise ValueError(f"Unsupported record class: {record_class}")


def _normalize_completed(content_js):
    """The completion flags out of a manifest payload, whatever shape it is in."""
    completed = (content_js or {}).get("completed") or {}
    if not isinstance(completed, dict):
        return {key: [] for key in COMPLETED_KEYS}

    out = {}
    for key in COMPLETED_KEYS:
        value = completed.get(key)
        out[key] = [str(v) for v in value] if isinstance(value, list) else []
    return out


def _manifest_record(record_class, target_obj):
    """
    The target's manifest record, or None.

    The lookup deliberately does not include `source`: a target that somehow
    carries two manifest rows with different sources would raise
    MultipleObjectsReturned. The readers take the first row, so everything here
    takes the first row.
    """
    return record_class.objects.filter(
        **{_fk_field(record_class): target_obj},
        kind=record_class.Kind.PROCESSING_MANIFEST,
    ).first()


# ---------------------------------------------------------------------------
# Reading
# ---------------------------------------------------------------------------


def read_completed(record_class, target_obj):
    """
    The flags for one target, as
    `{'facets': [...], 'facet_contexts': [...], 'essentials': [...]}`.

    A missing record or a missing key reads as an empty list.
    """
    record = _manifest_record(record_class, target_obj)
    return _normalize_completed(record.content_js if record else None)


def read_completed_batch(record_class, target_objs):
    """
    The same for many targets in one query, keyed by target id.

    Targets without a manifest record are present in the result with empty
    lists, so callers can index without a guard. **This is what keeps a section
    payload from going N+1 over its content blocks**, and it is why the `pm`
    query flag is affordable at all.
    """
    target_objs = list(target_objs)
    by_id = {obj.pk: {key: [] for key in COMPLETED_KEYS} for obj in target_objs}
    if not target_objs:
        return by_id

    fk = _fk_field(record_class)
    records = record_class.objects.filter(
        **{f"{fk}__in": target_objs},
        kind=record_class.Kind.PROCESSING_MANIFEST,
    ).values_list(f"{fk}_id", "content_js")

    for target_id, content_js in records:
        if target_id in by_id:
            by_id[target_id] = _normalize_completed(content_js)

    return by_id


def completed_has(completed, facet=None, essential=None, facet_context=None):
    """
    Whether every flag named is set, against flags already in hand.

    Naming nothing returns True, which makes `completed_has(c, **asked_for)` safe
    when nothing was asked for. Pair it with `read_completed_batch` so a loop
    over blocks does not re-query per block.
    """
    if facet is not None and facet not in completed.get("facets", []):
        return False
    if essential is not None and essential not in completed.get("essentials", []):
        return False
    if facet_context is not None and facet_context not in completed.get(
        "facet_contexts", []
    ):
        return False
    return True


def is_done(record_class, target_obj, facet=None, essential=None, facet_context=None):
    """`completed_has` for a single target, with the read included."""
    return completed_has(
        read_completed(record_class, target_obj),
        facet=facet,
        essential=essential,
        facet_context=facet_context,
    )


def filter_pending(record_class, target_objs, facet=None, essential=None, force=False):
    """
    The subset of `target_objs` whose named flag is not yet set, in the order
    given. `force=True` filters nothing out: the caller wants it all again.

    **One batch read, not one read per target.** This is what makes a re-run
    cheap -- a section whose blocks are all summarised schedules no batch at all
    -- and it is why `read_completed_batch` exists. Naming no flag returns
    everything, which keeps `filter_pending(..., **asked_for)` honest when
    nothing was asked for.
    """
    target_objs = list(target_objs)
    if force or (facet is None and essential is None):
        return target_objs

    completed_by_id = read_completed_batch(record_class, target_objs)
    return [
        obj
        for obj in target_objs
        if not completed_has(
            completed_by_id[obj.pk], facet=facet, essential=essential
        )
    ]


def pending_block_path_ids(blocks, facet=None, essential=None, force=False):
    """
    The `path_id`s of the blocks still owed this piece of work: a phase's cursor.

    A cursor of path_ids rather than of primary keys, because it is written into
    a job's `gather_info_status` JSON and read back by a human looking at the
    pane. `1.p` says where in the chapter the runner is; `48213` says nothing.

    The generating tools filter again, with this same function, since they are
    also called straight from the API. Filtering here as well is not belt and
    braces: it is what keeps a done section from scheduling a batch at all.
    """
    pending = filter_pending(
        ContentInfoRecord, blocks, facet=facet, essential=essential, force=force
    )
    return [block.path_id for block in pending]


def section_completed(section):
    return read_completed(SectionInfoRecord, section)


def content_completed(content_block):
    return read_completed(ContentInfoRecord, content_block)


# ---------------------------------------------------------------------------
# Clearing -- which is how work is asked for again
# ---------------------------------------------------------------------------


def remove_from_manifest(
    record_class,
    target_obj,
    facets=None,
    essentials=None,
    facet_contexts=None,
    operation=None,
):
    """
    Clear completion flags, so the work they stand for is gathered again.

    Does nothing when the target has no manifest record -- there is nothing to
    clear -- and nothing when none of the named flags was set, so the log does
    not fill with entries recording that nothing happened.

    `operation` goes into the log entry. It is worth passing: the log is the only
    durable audit trail of why a flag went away, since the task and job rows are
    deleted once a task finishes.
    """
    record = _manifest_record(record_class, target_obj)
    if not record:
        return

    content_js = record.content_js or {}
    completed_data = content_js.get("completed")
    if not isinstance(completed_data, dict):
        completed_data = {}

    updated = False
    for key, removing in (
        ("facets", facets),
        ("facet_contexts", facet_contexts),
        ("essentials", essentials),
    ):
        if not removing:
            continue
        current = completed_data.get(key)
        if not isinstance(current, list):
            continue
        remaining = [v for v in current if v not in removing]
        if len(remaining) != len(current):
            completed_data[key] = remaining
            updated = True

    if not updated:
        return

    log = content_js.get("log")
    if not isinstance(log, list):
        log = []

    notes = {
        "removed_facets": facets,
        "removed_facet_contexts": facet_contexts,
        "removed_essentials": essentials,
    }
    if operation:
        notes["operation"] = operation

    log.append(
        {"when": timezone.now().isoformat(), "notes": notes, "errors": []}
    )

    content_js["completed"] = completed_data
    content_js["log"] = log
    _save_validated(record_class, record, content_js, target_obj)


def log_only(record_class, target_obj, operation, notes):
    """
    Append a log entry and touch no flag.

    The audit path for work that is **not** pipeline work: a staff member merging
    two contexts by hand has done something worth recording, and has not done
    anything a later gather run should skip. The old code expressed this by
    calling `update_manifest` with no flag named and relying on it to do nothing;
    here it is its own function, so the "curation never writes flags" rule is
    structural rather than a convention anyone could break by passing one more
    argument.

    It creates a manifest record for a target that has none, which is harmless:
    an empty `content_js` already reads as "nothing done".
    """
    record = _get_or_create_manifest(record_class, target_obj)

    content_js = record.content_js or {}
    log = content_js.get("log")
    if not isinstance(log, list):
        log = []
    log.append(
        {
            "when": timezone.now().isoformat(),
            "notes": {"operation": operation, **(notes or {})},
            "errors": [],
        }
    )
    content_js["log"] = log
    _save_validated(record_class, record, content_js, target_obj)


def _create_defaults(record_class, target_obj):
    """
    The denormalized path and book columns to stamp on a manifest we create.

    Stamped from the target's own relations, never copied from another row's
    columns, so a stale value cannot propagate.
    """
    if record_class is SectionInfoRecord:
        return {
            "of_section_pf": str(target_obj.path_full),
            "in_book_mn": target_obj.of_book.machine_name,
        }
    if record_class is SegmentInfoRecord:
        return {
            "of_segment_pi": target_obj.path_id,
            "in_section_pf": str(target_obj.in_section.path_full),
            "in_book_mn": target_obj.in_section.of_book.machine_name,
        }
    if record_class is ContentInfoRecord:
        section = target_obj.in_section
        return {
            "of_content_pi": target_obj.path_id,
            "in_section_pf": str(section.path_full),
            "in_book_mn": section.of_book.machine_name,
        }
    raise ValueError(f"Unsupported record class: {record_class}")


def remove_from_manifest_batch(record_class, target_objs, **kwargs):
    for obj in target_objs:
        remove_from_manifest(record_class, obj, **kwargs)


# ---------------------------------------------------------------------------
# Setting -- the claim that generation finished
# ---------------------------------------------------------------------------


def _get_or_create_manifest(record_class, target_obj):
    """
    The target's manifest record, created when absent.

    Deliberately not `get_or_create()`: the lookup must not include `source`, or
    a target carrying two manifest rows with different sources raises
    MultipleObjectsReturned. The readers take the first row, so the writer does
    too -- `_manifest_record` is that same lookup.
    """
    record = _manifest_record(record_class, target_obj)
    if record is not None:
        return record

    return record_class.objects.create(
        **{_fk_field(record_class): target_obj},
        kind=record_class.Kind.PROCESSING_MANIFEST,
        source=record_class.Source.OPENAI_API,
        **_create_defaults(record_class, target_obj),
    )


def update_manifest(
    record_class,
    target_obj,
    facet=None,
    essential=None,
    facet_context=None,
    notes=None,
    errors=None,
    operation=None,
):
    """
    Set completion flags on the target's manifest record, and log the write.

    Called with no flag at all it records a failure: the errors go in the log and
    every flag stays as it was, so the next run picks the target up again. That
    is the shape of this module's first rule -- a flag is set only when the work
    genuinely finished -- and it is why a phase function can report a bad call
    here without lying about it.

    `notes` is copied rather than written into, because `operation` used to be
    injected straight into the caller's own dict.
    """
    record = _get_or_create_manifest(record_class, target_obj)

    content_js = record.content_js or {}
    completed_data = content_js.get("completed")
    if not isinstance(completed_data, dict):
        completed_data = {}

    for key, value in (
        ("facets", facet),
        ("facet_contexts", facet_context),
        ("essentials", essential),
    ):
        current = completed_data.get(key)
        current = set(current) if isinstance(current, list) else set()
        if value:
            current.add(value)
        # Only write back a key we were given or that was already there, so a
        # content or segment manifest does not grow a 'facet_contexts' key it
        # has no use for.
        if value or key in completed_data:
            completed_data[key] = sorted(current)

    log = content_js.get("log")
    if not isinstance(log, list):
        log = []

    log_notes = copy.deepcopy(notes) if notes else {}
    if operation:
        log_notes["operation"] = operation

    log.append(
        {
            "when": timezone.now().isoformat(),
            "notes": log_notes,
            "errors": list(errors or []),
        }
    )

    content_js["completed"] = completed_data
    content_js["log"] = log
    _save_validated(record_class, record, content_js, target_obj)


def _save_validated(record_class, record, content_js, target_obj):
    """
    Save through the pydantic model, keeping the raw payload if it will not
    validate.

    Losing the update would be worse than storing something unvalidated, so the
    payload is kept either way -- but it is reported, because a manifest that
    silently stops validating is how you get "everything is regenerated every
    run" without anyone noticing.
    """
    try:
        manifest = record_class.ProcessingManifest.model_validate(content_js)
        record.content_js = manifest.model_dump(mode="json")
    except Exception as exc:  # noqa: BLE001 - reported, then stored as-is
        logger.warning("Manifest validation failed for %s: %s", target_obj, exc)
        record.content_js = content_js

    record.save()


# Typed conveniences, for the three call sites that know their level.


def update_section_manifest(section: LSSection, **kwargs):
    update_manifest(SectionInfoRecord, section, **kwargs)


def update_segment_manifest(segment: LSSegment, **kwargs):
    update_manifest(SegmentInfoRecord, segment, **kwargs)


def update_content_manifest(content_block: LSContent, **kwargs):
    update_manifest(ContentInfoRecord, content_block, **kwargs)


def remove_section_manifest(section: LSSection, **kwargs):
    remove_from_manifest(SectionInfoRecord, section, **kwargs)


def remove_segment_manifest(segment: LSSegment, **kwargs):
    remove_from_manifest(SegmentInfoRecord, segment, **kwargs)


def remove_content_manifest(content_block: LSContent, **kwargs):
    remove_from_manifest(ContentInfoRecord, content_block, **kwargs)

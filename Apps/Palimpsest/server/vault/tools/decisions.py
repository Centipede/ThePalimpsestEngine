"""
Deciding identity candidates, and reporting what is proposed.

A FindingContext is scoped to one section, so a person mentioned in ten chapters
is ten contexts. Linking the first one is expensive human work -- hunting a
Wikidata QID -- and doing it nine more times is not fun. The scan that proposes
the rest is LLM work and is not in this backend; **what is here is everything
around it that is not.**

Three rules, all three inherited from the module this came out of:

  * **Nothing here sets `FindingContext.of_identity` except `accept_candidate`**,
    and that only runs because a person clicked. The identity link is the
    expensive human-made fact, and `curation.py` guards it the same way.
  * **A decided pair is never reconsidered.** The unique constraint on
    `(of_identity, of_context)` means a rejection -- by a human or by a low score
    -- is permanent and never re-billed. That is what makes a recurring scan safe
    to leave running, and it is why a rejected row is kept rather than deleted.
  * **No `completed` flag is ever written here.** Deciding is not pipeline work.
    Decisions are appended to the manifest log only.

Left behind with the worker: `build_dossier`, `triage_contexts`,
`compare_candidate`, `ensure_match_task`, `expand_frontier`,
`start_identity_scan` and `request_dossier_rebuild`. The endpoints that would
call the last two answer 501.

Every public function returns `(result, None)` or `(None, "error message")`, and
the message is what the work area shows, so the messages name ids.
"""

from django.db import transaction
from django.db.models import Count, Prefetch, Q
from django.utils import timezone

from vault.models import (
    BackgroundTask,
    FindingCandidate,
    FindingContext,
    FindingOccurrence,
    SectionInfoRecord,
)
from vault.tools import manifests


def _log_decision(operation, candidate, context):
    """
    Append to the section's manifest log. No completion flag: deciding is not
    pipeline work, and a gather run's skip decisions must not be affected by it.
    """
    section = context.in_section if context else None
    if section is None:
        return
    manifests.log_only(
        SectionInfoRecord,
        section,
        operation,
        {
            "candidate": candidate.pk,
            "context": context.pk,
            "identity": candidate.of_identity_id,
            "probability": candidate.probability,
            "stage": candidate.stage,
        },
    )


def _locked_candidate(pk, *related):
    return (
        FindingCandidate.objects.select_for_update(of=("self",))
        .select_related(*related)
        .filter(pk=pk)
        .first()
    )


def _decided_by(user):
    """The user, or None for a system decision. An AnonymousUser is not a user."""
    return user if (user and user.is_authenticated) else None


# ---------------------------------------------------------------------------
# The three verdicts
# ---------------------------------------------------------------------------


def accept_candidate(candidate, user=None):
    """
    Accept the proposal: link the context to the identity.

    **The one place in the whole scan that writes `FindingContext.of_identity`.**
    A context that has meanwhile acquired a different identity is refused by
    name rather than overwritten -- the same instinct as
    `curation.resolve_merge_target`.
    """
    with transaction.atomic():
        candidate = _locked_candidate(
            candidate.pk, "of_identity", "of_context__in_section"
        )
        if candidate is None:
            return None, "That candidate no longer exists"

        identity, context = candidate.of_identity, candidate.of_context
        if identity is None:
            return None, f"Candidate {candidate.pk} has lost its identity"
        if context is None:
            return None, f"Candidate {candidate.pk} has lost its context"

        if context.of_identity_id and context.of_identity_id != identity.pk:
            return None, (
                f"Context {context.pk} already carries the identity "
                f'"{context.of_identity.name}". Unlink it first.'
            )

        context.of_identity = identity
        context.save(update_fields=["of_identity", "modified_at"])

        candidate.verdict = FindingCandidate.Verdict.ACCEPTED
        candidate.decided_by = _decided_by(user)
        candidate.decided_at = timezone.now()
        candidate.save(update_fields=["verdict", "decided_by", "decided_at"])

        _log_decision("identity_candidate_accept", candidate, context)

    return {"candidate": candidate, "context": context, "identity": identity}, None


def reject_candidate(candidate, user=None):
    """Turn the proposal down. The row stays, which is what stops it coming back."""
    with transaction.atomic():
        candidate = _locked_candidate(candidate.pk, "of_context__in_section")
        if candidate is None:
            return None, "That candidate no longer exists"

        candidate.verdict = FindingCandidate.Verdict.REJECTED
        candidate.decided_by = _decided_by(user)
        candidate.decided_at = timezone.now()
        candidate.save(update_fields=["verdict", "decided_by", "decided_at"])

        _log_decision("identity_candidate_reject", candidate, candidate.of_context)

    return {"candidate": candidate}, None


def dismiss_candidate(candidate, user=None):
    """
    Settle the proposal without acting on it: an accept with no operation.

    For the case a curator meets constantly -- the context acquired its identity
    by another route, so accepting is refused by name and rejecting would be a
    lie about a finding that is correctly linked. Writes nothing but the verdict:
    no `of_identity`, no occurrences.

    **There is deliberately no guard on `context.of_identity` here.** A context
    already carrying an identity, this one or a different one, is the whole
    reason this exists. The row stays, like a rejection, so the pair is never
    proposed again.
    """
    with transaction.atomic():
        candidate = _locked_candidate(candidate.pk, "of_context__in_section")
        if candidate is None:
            return None, "That candidate no longer exists"

        candidate.verdict = FindingCandidate.Verdict.DISMISSED
        candidate.decided_by = _decided_by(user)
        candidate.decided_at = timezone.now()
        candidate.save(update_fields=["verdict", "decided_by", "decided_at"])

        _log_decision("identity_candidate_dismiss", candidate, candidate.of_context)

    return {"candidate": candidate}, None


# The three ways a person can settle a proposal. PENDING is deliberately absent:
# these are decisions, and nothing here un-decides a row.
DECIDERS = {
    FindingCandidate.Verdict.ACCEPTED: accept_candidate,
    FindingCandidate.Verdict.REJECTED: reject_candidate,
    FindingCandidate.Verdict.DISMISSED: dismiss_candidate,
}


def bulk_decide_candidates(candidate_ids, verdict, user=None):
    """
    Settle several at once -- the whole point being to clear ten chapters in one
    go. Any of the three decisions.

    **Each candidate is decided in its own transaction**, so one refusal does not
    undo the rest, and the result reports the failures by id rather than hiding
    them behind a count.
    """
    if not isinstance(candidate_ids, (list, tuple)) or not candidate_ids:
        return None, "candidate_ids must be a non-empty list of ids"
    try:
        ids = list(dict.fromkeys(int(v) for v in candidate_ids))
    except (TypeError, ValueError):
        return None, "candidate_ids must be integers"

    # isinstance first: the verdict arrives from request.data, and a JSON list or
    # object would be unhashable -- DECIDERS.get() would raise rather than refuse
    # politely.
    decide = DECIDERS.get(verdict) if isinstance(verdict, str) else None
    if decide is None:
        return None, f"verdict must be one of {sorted(str(v) for v in DECIDERS)}"

    candidates = {c.pk: c for c in FindingCandidate.objects.filter(pk__in=ids)}
    missing = sorted(set(ids) - set(candidates))
    if missing:
        return None, f"Unknown candidate id(s): {missing}"

    decided, failed = [], {}
    for pk in ids:
        _, error = decide(candidates[pk], user=user)
        if error:
            failed[pk] = error
        else:
            decided.append(pk)

    return {"decided_ids": decided, "failed": failed, "verdict": verdict}, None


# ---------------------------------------------------------------------------
# Status, for the work area
# ---------------------------------------------------------------------------


def match_status_for_identity(identity):
    """
    What the scan is doing for this identity, for a progress line.

    Read-only, and it works with no worker running -- which is the point: with
    the scan endpoints answering 501, this is what tells a curator that nothing
    is in progress rather than leaving the UI guessing.
    """
    task = BackgroundTask.objects.filter(
        goal=BackgroundTask.Goal.MATCH_IDENTITY, for_identity=identity
    ).first()

    counts = {v: 0 for v, _ in FindingCandidate.Verdict.choices}
    for row in FindingCandidate.objects.filter(of_identity=identity).values_list(
        "verdict", flat=True
    ):
        counts[row] = counts.get(row, 0) + 1

    status = {
        "identity_id": identity.pk,
        "dossier_built_at": identity.dossier_built_at,
        "has_dossier": bool(identity.dossier_text()),
        "candidates": counts,
        "task": None,
    }

    if task is not None:
        payload = task.get_match_identity_obj()
        jobs = task.jobs.all()
        status["task"] = {
            "id": task.pk,
            "phase": payload.phase if payload else None,
            "note": payload.note if payload else None,
            "radius": payload.frontier.radius if payload else None,
            "exhausted": payload.frontier.exhausted if payload else None,
            "seed_section_pf": payload.frontier.seed_section_pf if payload else None,
            "last_sliced_at": task.last_sliced_at,
            "sections_total": jobs.count(),
            "sections_done": jobs.filter(finished_at__isnull=False).count(),
        }

    return status, None


def pending_candidate_counts(contexts):
    """
    The chip numbers for a page full of grouped findings, in **at most two
    queries** -- one per kind of question below, and only for the kinds the page
    actually asks. A page of forty groups costs the same as a page of one.

    "Leopold I (3/72)": 3 proposals the compare pass has scrutinised and a human
    can decide now, 72 still sitting at the coarse triage score. Only pending
    rows are counted -- the chip is a review queue, so it shrinks as a curator
    works through it.

    A context that **carries an identity** is counted by that identity, across
    the whole corpus: the chip is about the person, not this one chapter. An
    **unidentified** context is counted by itself, where the same two numbers
    mean "identities proposed for this group" instead. They are genuinely
    different questions, so each entry says which one it answered in `basis`.

    Keyed by context pk and shaped for a serializer context, so nothing in a
    section payload has to count anything per row. Returns {} for an empty page
    without touching the database.
    """
    contexts = [c for c in contexts if c is not None]
    if not contexts:
        return {}

    identity_ids = {c.of_identity_id for c in contexts if c.of_identity_id}
    context_ids = {c.pk for c in contexts if not c.of_identity_id}

    compared = Count("pk", filter=Q(stage=FindingCandidate.Stage.COMPARED))
    triage = Count("pk", filter=Q(stage=FindingCandidate.Stage.TRIAGE))
    pending = FindingCandidate.objects.filter(
        verdict=FindingCandidate.Verdict.PENDING
    )

    by_identity, by_context = {}, {}
    if identity_ids:
        by_identity = {
            row["of_identity_id"]: row
            for row in (
                pending.filter(of_identity_id__in=identity_ids)
                # .order_by() is NOT optional. FindingCandidate carries
                # Meta.ordering, and values().annotate() folds the ordering
                # fields into the GROUP BY -- which would group by the row's own
                # id and return one row per candidate, not per identity.
                .order_by()
                .values("of_identity_id")
                .annotate(compared=compared, triage=triage)
            )
        }
    if context_ids:
        by_context = {
            row["of_context_id"]: row
            for row in (
                pending.filter(of_context_id__in=context_ids)
                .order_by()
                .values("of_context_id")
                .annotate(compared=compared, triage=triage)
            )
        }

    counts = {}
    for context in contexts:
        if context.of_identity_id:
            row = by_identity.get(context.of_identity_id) or {}
            basis, of = "identity", context.of_identity_id
        else:
            row = by_context.get(context.pk) or {}
            basis, of = "context", context.pk
        counts[context.pk] = {
            "basis": basis,
            "of": of,
            "compared": row.get("compared", 0),
            "triage": row.get("triage", 0),
        }
    return counts


def found_in_tree_for_identity(identity):
    """
    The books and chapters this identity is already linked to, grouped for the
    work area's expander.

    books -> sections (id, title, coded path, path_full for the new-tab arrow) ->
    the grouped findings in each -> the quotes and descriptions under each group,
    so a curator can compare what is already known against a proposal side by
    side.

    Built **context-first** rather than through `FoundIdentity.linked_occurrences()`:
    that helper is occurrence-first and keeps only content-level findings -- so a
    group whose findings are all section-level would vanish from the tree -- does
    not select the book this groups by, and orders by machine name rather than
    reading order.

    Bounded query count whatever the size of the answer: the contexts, their
    occurrences, the coded paths and the two chip aggregates.
    """
    # Imported here rather than at module load: this is the only function in the
    # package that needs the serializer layer, and vault/tools must stay
    # importable without it.
    from vault.serializers.findings import (
        FindingContextFatSerializer,
        FoundIdentityBriefSerializer,
        InBookSerializer,
        InSectionSerializer,
    )
    from vault.tools.paths import coded_path_map

    contexts = list(
        FindingContext.objects.filter(of_identity=identity)
        # of_identity as well: the fat serializer nests the identity brief,
        # which would otherwise be one SELECT per context for the same row.
        .select_related("of_facet", "of_identity", "in_section__of_book")
        .prefetch_related(
            Prefetch(
                "occurrences",
                # order_key, not in_block_pi: that is a string, so "10.p" would
                # sort before "2.p" and the quotes would read out of order.
                queryset=FindingOccurrence.objects.select_related("of_facet").order_by(
                    "in_block__order_key", "id"
                ),
            )
        )
        .order_by("in_book_mn", "in_section_pf", "id")
    )

    serializer_context = {
        "candidate_counts": pending_candidate_counts(contexts),
        "coded_paths": coded_path_map(
            [c.in_section for c in contexts if c.in_section_id]
        ),
    }

    books, book_index, unplaced = [], {}, []
    occurrences_total = sections_total = 0

    for context in contexts:
        node = FindingContextFatSerializer(context, context=serializer_context).data
        occurrence_count = len(node.get("occurrences") or [])
        occurrences_total += occurrence_count

        section = context.in_section
        if section is None:
            # A context whose section was deleted under it. Still worth showing:
            # it carries quotes, and hiding it would make the totals lie.
            unplaced.append(node)
            continue

        book = section.of_book
        key = ("book", book.pk) if book else ("mn", context.in_book_mn)
        book_entry = book_index.get(key)
        if book_entry is None:
            if book is not None:
                header = InBookSerializer(book).data
            else:
                # A denormalized machine name with no Book row left. Reported
                # rather than dropped, so a queue cannot go silently missing.
                header = {
                    "id": None,
                    "machine_name": context.in_book_mn,
                    "abbrev": None,
                    "title": None,
                }
            book_entry = dict(
                header, section_count=0, occurrence_count=0, sections=[]
            )
            book_index[key] = book_entry
            books.append(book_entry)

        seen_sections = book_entry.setdefault("_sections", {})
        section_entry = seen_sections.get(section.pk)
        if section_entry is None:
            section_entry = dict(
                InSectionSerializer(section, context=serializer_context).data,
                contexts=[],
            )
            seen_sections[section.pk] = section_entry
            book_entry["sections"].append(section_entry)
            book_entry["section_count"] += 1
            sections_total += 1

        section_entry["contexts"].append(node)
        book_entry["occurrence_count"] += occurrence_count

    for book_entry in books:
        book_entry.pop("_sections", None)

    return {
        "identity": FoundIdentityBriefSerializer(identity).data,
        "totals": {
            "books": len(books),
            "sections": sections_total,
            "contexts": len(contexts),
            "occurrences": occurrences_total,
        },
        "books": books,
        "unplaced": unplaced,
    }


def seed_section_for_identity(identity):
    """
    Where a staff-initiated scan would start when nobody just linked anything.

    The scan itself is 501 here, but this is pure and is what the work area reads
    to say where a scan *would* begin: the most recently touched chapter this
    identity is already linked to -- the nearest thing available to "where the
    work is happening". Reading order breaks the tie, so the same identity always
    yields the same seed.
    """
    context = (
        FindingContext.objects.filter(of_identity=identity, in_section__isnull=False)
        .select_related("in_section")
        .order_by("-modified_at", "in_book_mn", "in_section_pf", "id")
        .first()
    )
    if context is None:
        return None, (
            f'"{identity.name}" is not linked to any chapter yet, so there is '
            f"nowhere to start the scan. Link a finding to it first, or name a "
            f"seed_section_id."
        )
    return context.in_section, None

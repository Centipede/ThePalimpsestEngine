"""
Starting and steering the background identity scan -- the database half of it.

The scan asks whether a person identified in one chapter is the person mentioned
in another. Three layers do that: a queryset narrows the field, a cheap triage
call rejects most of what is left, and a close comparison proposes the survivors.
**Only the first layer is here.** Everything that needs a model -- the dossier,
the triage, the comparison -- belongs to the runner's slice code, and `vault/tools/`
imports no client.

So what this module owns is exactly what a request may do: pick a seed, create or
wake the one task for an identity, and reach one ring further out when the runner
asks it to. All of it is pure database work, and all of it is safe inside a
request.

**A match-identity task is not deleted when it runs out of work.** It goes
`dormant` and is re-woken, with a fresh seed, the next time the user links a
context to the same identity. That is the difference from a gather-info task, and
it is why `ensure_match_task` gets-or-wakes rather than replacing.
"""

import logging

from django.db import transaction

from vault.models import (
    BackgroundJob,
    BackgroundTask,
    FindingContext,
    LSSection,
)
from vault.tools.decisions import seed_section_for_identity

logger = logging.getLogger(__name__)

#: How many sections either side of the seed a scan will ever reach.
MAX_RADIUS = 20

#: New sections enqueued per expansion. Small on purpose: each enqueued section
#: becomes triage work, and a proposal in front of the user after two ticks is
#: worth more than a complete frontier nobody has seen yet.
RING_STEP = 2

#: Rebuild the corpus half of the dossier once the linked-occurrence count has
#: grown by this much. Without it the first chapter's summary would be used for
#: ever, and the dossier would never learn the name variants that later accepted
#: chapters introduced.
CORPUS_STALE_GROWTH = 1.5


def candidate_contexts_in_section(section, identity):
    """
    The contexts in this section that could still turn out to be this identity.

    Layer 1 of the match, and it is this queryset rather than a model call: same
    facet only, so a person is only ever searched for among people, and nothing
    already identified or already decided about.
    """
    return (
        FindingContext.objects.filter(
            in_section=section,
            of_facet=identity.of_facet_id,
            of_identity__isnull=True,
        )
        .exclude(candidates__of_identity=identity)
        .order_by("id")
    )


def corpus_is_stale(identity, current_count):
    """
    True once enough new occurrences have been accepted that the corpus briefing
    is behind.

    Public and here rather than in the generating half, because both halves ask
    it and it is arithmetic over a JSON field: `ensure_match_task` needs it to
    decide whether a woken task owes a dossier pass, and `build_dossier` needs it
    to decide whether to make one.
    """
    previous = (identity.dossier_info or {}).get("corpus_occurrence_count") or 0
    if not previous:
        return True
    return current_count >= previous * CORPUS_STALE_GROWTH


def _needs_dossier(identity, force):
    """
    One rule for both branches of `ensure_match_task`: a dossier is needed when
    there is none, when it is being forced, or when enough occurrences have been
    linked since it was written that it no longer describes what we know.

    Checked on creation as well as on re-wake, because an identity can already
    have a stale dossier the first time a task is made for it.
    """
    return (
        force
        or not identity.dossier_built_at
        or not identity.dossier_text()
        or corpus_is_stale(identity, identity.linked_occurrences().count())
    )


def ensure_match_task(identity, seed_section, force=False):
    """
    Get or create the one match-identity task for this identity, seeded at
    `seed_section`. Returns (task, None) or (None, reason).

    Normally called right after the user has linked a finding by hand, which is
    the whole reason the scan starts near what they are reading: the act of
    linking is the best available signal of where they are.
    """
    if identity is None or identity.pk is None:
        return None, "An identity is required"
    if seed_section is None or seed_section.pk is None:
        return None, "A seed section is required"
    if not identity.of_facet_id:
        return None, (
            f"Identity {identity.pk} has no facet, so there is nothing to "
            f"compare it against. Facets are copied from the context on linking."
        )

    book = seed_section.of_book

    with transaction.atomic():
        task = (
            BackgroundTask.objects.select_for_update(of=("self",))
            .filter(goal=BackgroundTask.Goal.MATCH_IDENTITY, for_identity=identity)
            .first()
        )

        frontier = BackgroundTask.MatchFrontier(
            seed_section_pf=str(seed_section.path_full)
        )
        phase = "build_dossier" if _needs_dossier(identity, force) else "scanning"

        if task is None:
            payload = BackgroundTask.TaskMatchIdentity(
                phase=phase, frontier=frontier, force=force
            )
            task = BackgroundTask(
                goal=BackgroundTask.Goal.MATCH_IDENTITY,
                title=(
                    f"Match identity {identity.name} from "
                    f"{book.abbrev}|{seed_section.path_full}"
                ),
                in_book=book,
                for_identity=identity,
            )
            task.set_match_identity_obj(payload)
            task.save()
            return task, None

        # Existing task: re-seed it where the user now is, and wake it if it had
        # gone quiet. The note is cleared, because whatever it said about why the
        # scan stopped is no longer the current answer.
        payload = task.get_match_identity_obj() or BackgroundTask.TaskMatchIdentity(
            frontier=frontier
        )
        payload.frontier = frontier
        payload.note = None
        payload.force = payload.force or force
        payload.phase = phase
        task.in_book = book
        task.set_match_identity_obj(payload)
        task.save(update_fields=["match_identity", "in_book"])

    return task, None


def _sections_in_reading_order(book):
    # LSSection.Meta.ordering is ['order_key', 'path_full'], so this is already
    # reading order and needs no sort of its own.
    return list(LSSection.objects.filter(of_book=book))


def expand_frontier(task):
    """
    Enqueue up to RING_STEP more sections as jobs, working outwards from the seed.

    Rings, not a straight sweep: the chapters immediately before and after the
    one the user was reading are the likeliest to be about the same person, so
    they are examined first and a useful proposal appears sooner.

    Only sections that actually hold a live candidate context are enqueued, so a
    task never accumulates jobs with nothing to do.
    """
    identity = task.for_identity
    payload = task.get_match_identity_obj()
    if identity is None or payload is None:
        return None, f"Task {task.pk} is not a usable match-identity task"
    # Guarded rather than left to filter(of_book=None), which would quietly
    # answer with another book's sections.
    if task.in_book_id is None:
        return None, f"Task {task.pk} has no book to scan"

    sections = _sections_in_reading_order(task.in_book)
    by_pf = {str(section.path_full): index for index, section in enumerate(sections)}
    seed_index = by_pf.get(payload.frontier.seed_section_pf)
    if seed_index is None:
        payload.frontier.exhausted = True
        payload.note = f"Seed section {payload.frontier.seed_section_pf} is gone"
        task.set_match_identity_obj(payload)
        task.save(update_fields=["match_identity"])
        return {"added": [], "exhausted": True}, None

    # str() each one: path_full is a django_ltree PathValue, and a PathValue
    # neither equals nor hashes equal to its own string form. Comparing raw
    # values against str(...) would make this guard silently useless and re-queue
    # a section that already has a job -- which is what happens on re-wake, since
    # ensure_match_task resets the radius to 0.
    already = {
        str(path) for path in task.jobs.values_list("in_section__path_full", flat=True)
    }
    added = []

    # The last ring worth walking: whichever end of the book is further from the
    # seed, capped. Bounding the loop by this rather than by MAX_RADIUS alone
    # keeps a short book from spinning through twenty empty rings to discover it
    # has run out.
    last_ring = min(MAX_RADIUS, max(seed_index, len(sections) - 1 - seed_index))

    radius = payload.frontier.radius
    while len(added) < RING_STEP and radius < last_ring:
        radius += 1
        for index in (seed_index - radius, seed_index + radius):
            if not 0 <= index < len(sections):
                continue
            section = sections[index]
            if str(section.path_full) in already:
                continue
            if not candidate_contexts_in_section(section, identity).exists():
                continue
            BackgroundJob.objects.create(of_task=task, in_section=section)
            already.add(str(section.path_full))
            added.append(str(section.path_full))

    # Exhausted once the rings have run past both ends, not merely when this call
    # found nothing: a chapter that mentions nobody sits between ones that do.
    payload.frontier.radius = radius
    payload.frontier.exhausted = radius >= last_ring
    task.set_match_identity_obj(payload)
    task.save(update_fields=["match_identity"])

    return (
        {
            "added": added,
            "radius": radius,
            "exhausted": payload.frontier.exhausted,
        },
        None,
    )


def start_identity_scan(identity, seed_section=None, force=False):
    """
    (Re)start the background scan for one identity, for a curator who is not
    reading a chapter.

    Thin on purpose: resolve the seed, then hand over to `ensure_match_task`,
    whose refusals -- an identity with no facet, above all -- are relayed word for
    word rather than worked around.
    """
    if seed_section is None:
        seed_section, error = seed_section_for_identity(identity)
        if error:
            return None, error

    task, error = ensure_match_task(identity, seed_section, force=force)
    if error:
        return None, error

    payload = task.get_match_identity_obj()
    return (
        {
            "task": task,
            "seed_section": seed_section,
            "phase": payload.phase if payload else None,
        },
        None,
    )


def request_dossier_rebuild(identity):
    """
    Ask for the dossier to be rebuilt, by setting the phase. Nothing is built
    here. Returns (result, None) or (None, reason).

    The dossier is two summarizations over up to 40k characters of article text,
    so it belongs on the runner and not in a request: a request that times out
    mid-call would leave `dossier_info` half-written with no audit trail. Setting
    the phase also un-dormants the task, so the next tick picks it up.

    The old server had an `inline=True` escape hatch that did the work in the
    request, for an identity with no task and no chapter to seed one from. It is
    not here, and the view says so with a 501 rather than pretending: there is no
    model client in this backend to run it with, and reproducing the blocking
    path would be writing the thing the runner exists to replace.
    """
    task = BackgroundTask.objects.filter(
        goal=BackgroundTask.Goal.MATCH_IDENTITY, for_identity=identity
    ).first()

    if task is None:
        return None, (
            f'"{identity.name}" has no scan task to rebuild the dossier on. '
            f"Start a scan first, which seeds one from a linked chapter."
        )

    payload = task.get_match_identity_obj()
    if payload is None:
        return None, f"Task {task.pk} carries no usable match-identity payload."

    payload.phase = "build_dossier"
    payload.force = True
    payload.note = None
    task.set_match_identity_obj(payload)
    task.save(update_fields=["match_identity"])
    return {"mode": "queued", "task": task}, None

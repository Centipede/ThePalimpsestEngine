"""
The two calls the pyramid is made of: writing a section, and absorbing one.

`vault/tools/pyramid.py` works out *which* step comes next and what a section is
written knowing; this asks. A down step is the ordinary essentials call with the
ascent context added, so it lives in `generating/essentials.py` and is only
dispatched here. An up step is this module's own: it synthesises a section's own
representation together with its children's absorbed ones into one that stands
for the whole subtree.

**`run_pyramid_step` never raises, and that is the whole reason it exists.** A
step is dispatched from inside a runner slice; an exception escaping it would be
caught by the phase's own blanket clause, which records nothing against the step
and leaves the walk to offer the same step again on the next tick, for ever. Here
the failure comes back as a value, the walk counts it, and `MAX_STEP_ATTEMPTS`
bounds it at three per run. The one exception to the exception is deliberate:
`BaseException` is re-raised, because the slice deadline and the interrupt are
not failures of the step and must not be counted as such.
"""

import logging

from django.utils import timezone

from service import answering
from vault.models import EssentialDigest
from vault.tools import manifests
from vault.tools.essentials import (
    ABSORBED,
    invalidate_absorbed_ancestors,
    section_label,
)
from vault.tools.generating.essentials import (
    DENSE_SUMMARY_GUIDE,
    section_gather_essentials,
)
from vault.tools.languages import language_name
from vault.tools.pyramid import (
    build_ascent_context,
    clip,
    digests_by_section,
    own_representation,
    render_ascent_context,
    subtree_representation,
)

logger = logging.getLogger(__name__)

#: Characters of one child's representation in an up step, where the children
#: *are* the content rather than context around it.
ABSORB_BUDGET_CHILD = 12000

#: Characters of a child's brief summary, which goes in front of it as a label.
ABSORB_BUDGET_BRIEF = 1200

ABSORB_GUIDE = """

You are given the representation of a section's own text, which may be absent
because some sections consist of nothing but their subsections, and the
representations of its immediate subsections. Each of those already stands for
that subsection's entire subtree. Produce ONE representation that stands for the
whole of this section and everything beneath it.

Synthesise; do not concatenate. Merge what the parts share, keep what only one
part establishes, and make the relations between them explicit: what the
sequence builds, what it resolves, what it leaves open, and what a reader needs
from this part of the book in order to understand what comes after it. Preserve
named entities, dates, places, terminology and claims at the level of the whole
subtree, and drop detail that only mattered inside one subsection.

If the subsections mark a clear change of subject, argument, period, location,
perspective or conceptual framework, say so.
"""


def absorb_schema():
    return {
        "caption": {
            "type": "string",
            "description": (
                "A caption for this section and everything beneath it, in the "
                "language of the source text."
            ),
        },
        "theme": {
            "type": "string",
            "description": (
                "The general theme of this section and everything beneath it, in "
                "the language of the source text."
            ),
        },
        "prose_summary": {
            "type": "string",
            "description": (
                "A prose summary covering this section and all of its "
                "subsections, in the language of the source text."
            ),
        },
        "brief_summary": {
            "type": "string",
            "description": (
                "A brief summary covering this section and all of its "
                "subsections, in the language of the source text."
            ),
        },
        "llm_summary": {
            "type": "string",
            "description": DENSE_SUMMARY_GUIDE + ABSORB_GUIDE,
        },
    }


def build_absorb_instruction(language):
    lang = language_name(language) or "the language of the source text"
    return (
        f"You are a friendly assistant that speaks {lang}. You are given "
        "representations of parts of a book and you produce one representation "
        "of the whole of the part they belong to. It is not meant for human "
        "consumption.\n"
        + DENSE_SUMMARY_GUIDE
        + ABSORB_GUIDE
        + "\n"
        f"IMPORTANT: The book is written in {lang}. Write all prose you produce "
        f"-- the caption, the theme and every summary -- in {lang}. Do not "
        "translate into English and do not mix languages. Proper names keep the "
        "form used in the text, and the JSON field names of the schema stay "
        "exactly as given."
    )


def build_absorb_prompt(section, own_text, child_texts, missing, language):
    lang = language_name(language) or "the language of the source text"
    parts = [f"=== SECTION: {section_label(section)} ===", ""]
    parts.append("## This section's own text, as a representation")
    parts.append(
        own_text.strip()
        if own_text
        else "This section has no text of its own: it consists of its subsections."
    )
    parts.append("")
    parts.append(
        "## Immediate subsections, each already standing for its whole subtree"
    )
    parts.append("")
    for label, text, brief in child_texts:
        parts.append(f"[{label}]")
        if brief:
            parts.append(clip(brief, ABSORB_BUDGET_BRIEF))
        parts.append(clip(text, ABSORB_BUDGET_CHILD))
        parts.append("")
    for path_full in missing:
        parts.append(f"[{path_full} - no representation available; do not invent one]")
    if missing:
        parts.append("")
    parts.append(f"Write every prose field in {lang}.")
    return "\n".join(parts)


def section_absorb(section, children):
    """
    The up step: make this section's digest stand for the section and its whole
    subtree. Returns True when it wrote, False when it did not.

    `children` is `[(section, is_vacuous)]` -- the walk passes the tree it
    already has in memory rather than making this query it again.

    The five prose fields are written as a complete set and `absorbed_at` is
    stamped; the `own_*` fields are left exactly as the down step wrote them,
    which is what makes this re-runnable.

    **The flag is set only when every child that could have a representation had
    one.** A gap -- a child whose own step failed -- still produces a record,
    because a parent with no summary at all is worse for search and for the
    ascent than one built from most of its children; but the flag stays unset and
    the gap goes in the manifest log, so a later run repairs it. A vacuous child
    is not a gap: it can never have a representation, and must not hold its
    parent's flag hostage for ever.
    """
    if not children:
        # Not this function's job: a leaf's own representation already stands for
        # its subtree, and the down step stamps it.
        logger.info(
            "pyramid absorb: section %s has no subsections, nothing to absorb.",
            section.path_full,
        )
        return False

    digests = digests_by_section(
        [section.pk] + [child.pk for child, _vacuous in children]
    )
    own_text = own_representation(digests.get(section.pk))

    child_texts, missing = [], []
    for child, vacuous in children:
        digest = digests.get(child.pk)
        text = subtree_representation(digest)
        if text:
            child_texts.append(
                (section_label(child), text, digest.brief_summary if digest else None)
            )
        elif not vacuous:
            # str(): path_full is a PathValue and one of these ends up in a join.
            missing.append(str(child.path_full))

    if not child_texts:
        message = (
            f"Absorb: section {section.path_full} has no subsection representation "
            f"to absorb (missing: {', '.join(missing) or 'all vacuous'})"
        )
        logger.warning("pyramid absorb: %s", message)
        manifests.update_section_manifest(
            section, operation="pyramid-absorb", errors=[message]
        )
        return False

    language = section.of_book.language
    try:
        answer = answering.answer_object(
            build_absorb_prompt(section, own_text, child_texts, missing, language),
            build_absorb_instruction(language),
            absorb_schema(),
            name="section_absorb",
        )
    except answering.ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        message = f"Absorbing {section.path_full} failed: {exc}"
        logger.warning("pyramid absorb: %s", message)
        manifests.update_section_manifest(
            section, operation="pyramid-absorb", errors=[message]
        )
        return False

    write_absorbed(section, answer, child_texts, missing)
    return True


def write_absorbed(section, answer, child_texts, missing):
    """
    All five prose fields in one write, and `absorbed_at` with them.

    One write because a row holding an absorbed caption above an own-text theme
    would be worse than either, and nothing downstream could tell which it was
    looking at.
    """
    digest, _created = EssentialDigest.objects.update_or_create(
        in_section=section,
        in_block=None,
        defaults={
            "in_book_mn": section.of_book.machine_name,
            "in_section_pf": str(section.path_full),
            "caption": answering.scrub(answer.get("caption") or ""),
            "theme": answering.scrub(answer.get("theme") or ""),
            "prose_summary": answering.scrub(answer.get("prose_summary") or ""),
            "brief_summary": answering.scrub(answer.get("brief_summary") or ""),
            "llm_summary": answering.scrub(answer.get("llm_summary") or ""),
            "absorbed_at": timezone.now(),
        },
    )

    notes = {
        "digest_record_id": digest.pk,
        "absorbed_children": [label for label, _text, _brief in child_texts],
    }

    if missing:
        # Written but not flagged: a flag means the work genuinely finished, and
        # this did not.
        manifests.update_section_manifest(
            section,
            operation="pyramid-absorb",
            notes=notes,
            errors=[f"Absorbed without a representation for: {', '.join(missing)}"],
        )
    else:
        manifests.update_section_manifest(
            section,
            essential=ABSORBED,
            operation="pyramid-absorb",
            notes=notes,
        )

    # This section now says something different about its subtree, so its
    # ancestors' absorbed representations are out of date -- exactly as for a
    # rewritten digest.
    invalidate_absorbed_ancestors(section, operation="pyramid-absorb")
    return digest


def run_pyramid_step(walk, step):
    """
    Do one step of a walk. Returns True when it finished, False when it did not,
    and **never raises** -- see the module docstring for why that matters.
    """
    node = step.node
    section = node.section

    try:
        if step.kind == "down":
            ascent = render_ascent_context(
                build_ascent_context(walk.tree, node), walk.tree.book
            )
            written, message = section_gather_essentials(
                section,
                needs=list(walk.digest_needs),
                force=walk.force,
                ascent_text=ascent,
                require_own=True,
            )
            if message:
                logger.warning(
                    "pyramid down: section %s: %s", section.path_full, message
                )
            return written is not None

        children = [(child.section, child.is_vacuous) for child in node.children]
        return section_absorb(section, children)

    except BaseException as exc:
        # BaseException is re-raised below: the slice deadline and the interrupt
        # are not failures of this step and must not be counted as such. Only an
        # ordinary Exception becomes a recorded failure.
        if not isinstance(exc, Exception):
            raise
        logger.warning(
            "pyramid %s: step %s failed: %s",
            step.kind,
            step.key,
            exc,
            exc_info=True,
        )
        try:
            manifests.update_section_manifest(
                section,
                operation=f"pyramid-{step.kind}",
                errors=[f"{type(exc).__name__}: {exc}"],
            )
        except Exception:  # noqa: BLE001
            # The manifest is where failures are supposed to go, so losing it is
            # worth a line of its own -- but it must not turn into the exception
            # this function promised not to raise.
            logger.exception(
                "pyramid %s: could not record the failure of %s.", step.kind, step.key
            )
        return False

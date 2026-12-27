"""
Writing a section's digest and outline: one call, both records.

The generating counterpart to `vault/tools/essentials.py`, which holds the part
of this that decides what is no longer true. The pair is the one in
`generating/__init__.py`'s list: the pure half reads manifests and stands down
stale claims and costs nothing; this half costs money and can come back with
something unusable.

**One call produces both the digest and the outline**, whatever `needs` asks
for, which is why narrowing `needs` against the manifest before the call is what
actually saves anything. A section already holding both is answered without
asking anybody.

**The ascent is a parameter here and is unused until the pyramid lands.** The
pyramid's down step *is* this call with the book's established state in front of
it -- that is why §14 says the pyramid subsumes the plain phase rather than
running after it. Carrying `ascent_text` and `require_own` from the start means
the pyramid adds a caller rather than a second copy of the prompt, and the
`ASCENT_GUIDE` below is the paragraph that turns "summarise this chapter" into
"continue the book's state". The plain `section_essentials` phase passes neither.

**The contract with the runner** is `generating/identity.py`'s: every function
returns `(result, None)` or `(None, message)`, and an ordinary provider problem
is a message rather than an exception. A message means nothing was written and
the slice can be retried -- which is what the phase function turns into
`'deferred'`, so the job keeps its phase instead of advancing past work that did
not happen. `ProviderUnavailable` is the one exception that propagates: no key
is not a transient condition and the loop should say so loudly.
"""

import logging

from django.utils import timezone

from service import answering
from vault.models import (
    EssentialDigest,
    EssentialOutline,
    SectionInfoRecord,
)
from vault.tools import manifests
from vault.tools.essentials import (
    ABSORBED,
    ESSENTIALS,
    has_own_representation,
    invalidate_absorbed_ancestors,
    section_label,
)
from vault.tools.languages import language_name

logger = logging.getLogger(__name__)

#: What goes in the log and in the manifest entries this module writes.
OPERATION = "gather-essentials"

#: Characters of section text in one prompt. A long chapter is truncated rather
#: than split: the outline's paragraph ranges have to come back addressing the
#: paragraphs that were actually shown, and a second call would see a second
#: numbering. The cap is generous enough that no section in the library reaches
#: it, and is here so that one outlandish section cannot produce an outlandish
#: bill.
SECTION_TEXT_BUDGET = 120000

#: The standing instruction for the dense machine-readable summary. Carried over
#: verbatim from the old server, because every digest in the live database was
#: written to it and a changed instruction would make the new ones incomparable.
DENSE_SUMMARY_GUIDE = """
Your goal is to make a compressed representation of the book's current semantic state,
optimised for continuing an AI conversation about the text.

A representation is not meant for human consumption. You may use dense language, compressed syntax, lists, fragments, or other forms that efficiently preserve information. Prioritise information density and semantic usefulness over readability or elegance.

Compress by leaving out function words and filler, by using fragments, lists, abbreviations, and arrows or symbols for relations, and by stating only what matters. Do NOT compress by removing spaces or by changing how words are spelled: keep words separated by spaces and written normally. Running words together does not save tokens - it costs more of them - and it makes word boundaries ambiguous, which loses information.

The representation should preserve what is necessary for understanding how subsequent text fits into the book's developing argument, narrative, concepts, events, and context.

Give particular attention to what the material changes in the semantic state established by the preceding material: what is newly established, developed, contradicted, clarified, connected, left unresolved, or made important for what follows.

Information that may be valuable includes:

- people and entities introduced or becoming important
- events and dates
- places
- important concepts
- claims made by the author
- causal relationships
- conflicts and unresolved questions
- references to things discussed earlier
- terminology and how the author uses it
- developments that may become important later
- changes in people's positions
- the author's argumentative trajectory
- things that are left unresolved
- significant changes of subject, argument, period, location, perspective, or conceptual framework

Do not attempt to preserve every detail. Preserve details according to their likely usefulness for understanding subsequent material.

Write the representation in the same language as the source text. Do not translate it into English.
"""

#: Added to the instruction only when there is an ascent context to continue
#: from, which today is never -- the pyramid is the caller that will pass one.
ASCENT_GUIDE = """
The BOOK CONTEXT and LOCAL CONTEXT sections above are compressed representations of what the book
has already established, broadest first. They are there so that you can see where the current
section stands in the book's argument. Do not restate them and do not summarise them.

Write the representation of the CURRENT SECTION as a continuation of that state. Give particular
attention to what this section changes in it: what is newly established, developed, contradicted,
clarified, connected, left unresolved, or made important for what follows. You are not answering
"what is this section about?" but "after this section, what do we now know, believe, understand or
have unresolved that matters for understanding what comes next?"
"""


def answer_schema():
    """
    The shape one call comes back in, as a JSON-schema properties map.

    `answer_object` makes every key required and forbids the rest, so this is
    the old pydantic response model stated in the form the provider enforces --
    including `paragraph_segments`, which is why the identity scan's
    `answer_object` had to be general rather than string-typed.
    """
    return {
        "caption": {
            "type": "string",
            "description": "A caption for the section, in the language of the source text.",
        },
        "theme": {
            "type": "string",
            "description": "The general theme of the section, in the language of the source text.",
        },
        "prose_summary": {
            "type": "string",
            "description": "A prose summary of the section, in the language of the source text.",
        },
        "brief_summary": {
            "type": "string",
            "description": "A brief summary of the section, in the language of the source text.",
        },
        "llm_summary": {"type": "string", "description": DENSE_SUMMARY_GUIDE.strip()},
        "paragraph_segments": {
            "type": "array",
            "description": (
                "The section's paragraphs grouped into logical, consecutive "
                "segments, using the paragraph numbers given in the material."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "ranges": {
                        "type": "array",
                        "description": "Paragraph numbers and intervals, e.g. ['1-5', '6', '7-12'].",
                        "items": {"type": "string"},
                    },
                    "caption": {
                        "type": "string",
                        "description": "A short caption for the segment, in the language of the source text.",
                    },
                    "description": {
                        "type": "string",
                        "description": "A description of the segment, in the language of the source text.",
                    },
                    "keywords": {
                        "type": "array",
                        "description": "Keywords epitomising the segment, in the language of the source text.",
                        "items": {"type": "string"},
                    },
                },
                "required": ["ranges", "caption", "description", "keywords"],
            },
        },
    }


def pending_essentials(section, needs, force=False, require_own=False):
    """
    Which of `needs` this section does not already have.

    `require_own` adds the pyramid's condition: a digest with no
    `own_llm_summary` predates the pyramid and counts as pending however the
    manifest reads, because the manifest says 'digest' and is not wrong. **The
    walker has to decide whether to schedule the call by this same condition**,
    or every already-done section costs a tick to discover it has nothing to do.
    """
    if force:
        return list(needs)

    already = manifests.section_completed(section)["essentials"]
    legacy = require_own and not has_own_representation(section)
    return [
        name
        for name in needs
        if name not in already or (name == "digest" and legacy)
    ]


def section_text(section):
    """
    The section's paragraphs, numbered from 1, as the prompt shows them.

    The numbering is the outline's addressing scheme, so it is produced in
    exactly one place. Blocks are taken in reading order, images and tables
    included: a table's text is part of what the chapter says, and skipping one
    would shift every number after it.
    """
    pieces, used = [], 0
    for index, block in enumerate(section.contents_ordered(), start=1):
        piece = f"Paragraph {index}:\n{block.content_text}\n\n---\n"
        if used + len(piece) > SECTION_TEXT_BUDGET:
            logger.warning(
                "gather-essentials: section %s is longer than the prompt budget; "
                "%s paragraph(s) of %s were sent.",
                section.path_full,
                index - 1,
                section.contents.count(),
            )
            break
        pieces.append(piece)
        used += len(piece)
    return "".join(pieces)


def build_instruction(language, ascent_text=""):
    """The standing instruction: what kind of answer this is."""
    lang = language_name(language) or "the language of the source text"
    instruction = (
        f"You are a friendly assistant that speaks {lang}. Be brief. Use markdown "
        "formatting. Make lists when it makes sense. Emphasise key words (but "
        "sparingly). Your goal is to generate essentials for a book section, "
        "including a digest and an outline. The digest must include a theme, prose "
        "summary, brief summary, and a dense LLM summary. The outline should group "
        "paragraphs into logical, consecutive segments. The dense LLM summary must "
        "follow these guidelines:\n" + DENSE_SUMMARY_GUIDE + "\n\n"
        f"IMPORTANT: The book is written in {lang}. Write all prose you produce -- "
        f"captions, themes, summaries, descriptions, names and keywords -- in {lang}, "
        "including the dense llm_summary, which is meant for later machine use. Do "
        "not translate into English and do not mix languages. Exceptions: quotes must "
        "be copied verbatim from the source text, proper names keep the form used in "
        "the text, and the JSON field names of the schema stay exactly as given."
    )
    # The guide only appears when there is actually a context to continue from.
    if ascent_text:
        instruction += "\n\n" + ASCENT_GUIDE
    return instruction


def build_prompt(section, blocks_text, ascent_text=""):
    """The material: this section, and where in the book it sits."""
    lang = language_name(section.of_book.language) or "the language of the source text"
    prompt = (
        "Here is the content of a chapter/section of a book. Please provide a "
        "general theme and a brief summary, plus the dense llm_summary. Also, group "
        "the paragraphs into logical, consecutive segments for the outline. Use the "
        "paragraph indices provided (e.g., '1-5', '6', '7-12').\n\n"
        f"Section Content:\n{blocks_text}"
    )
    if ascent_text:
        prompt = (
            f"{ascent_text}\n\n"
            f"=== CURRENT SECTION: {section_label(section)} ===\n\n"
            f"{prompt}"
        )
    return prompt + f"\n\nWrite every prose field in {lang}."


def section_gather_essentials(
    section,
    needs=None,
    force=False,
    ascent_text="",
    require_own=False,
):
    """
    Write this section's digest and outline. The pyramid's "down" step.

    Returns `({"wrote": [...], "skipped": [...]}, None)` or `(None, message)`.
    An empty `wrote` with no message means the section already had everything
    asked for, which is a success and costs nothing.

    Raises `ProviderUnavailable` when there is no key at all. Everything else a
    provider can do -- a refusal, a timeout, an answer that will not parse --
    comes back as a message, with the manifest untouched and the errors in its
    log, so that a later run picks this section up again.
    """
    if needs is None:
        needs = list(ESSENTIALS)
    needs = [name for name in needs if name in ESSENTIALS]
    if not needs:
        return {"wrote": [], "skipped": []}, None

    pending = pending_essentials(
        section, needs, force=force, require_own=require_own
    )
    skipped = [name for name in needs if name not in pending]
    if not pending:
        logger.info(
            "gather-essentials: section %s already has %s; not asking.",
            section.path_full,
            ", ".join(needs),
        )
        return {"wrote": [], "skipped": skipped}, None

    blocks_text = section_text(section)
    if not blocks_text.strip():
        # Not a failure and not work: a section that is only a heading has
        # nothing to summarize, and saying so is what keeps the phase from
        # coming back to it. No flag is set, because nothing was written.
        return {"wrote": [], "skipped": skipped, "empty": True}, None

    instruction = build_instruction(section.of_book.language, ascent_text=ascent_text)
    prompt = build_prompt(section, blocks_text, ascent_text=ascent_text)

    try:
        answer = answering.answer_object(
            prompt, instruction, answer_schema(), name="section_essentials"
        )
    except answering.ProviderUnavailable:
        raise
    except answering.AnswerNotUnderstood as exc:
        return None, _record_failure(
            section, f"The answer could not be read as essentials: {exc}"
        )
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, _record_failure(section, f"Essentials call failed: {exc}")

    wrote = []
    if "digest" in pending:
        write_digest(section, answer)
        wrote.append("digest")
    if "outline" in pending:
        write_outline(section, answer)
        wrote.append("outline")

    logger.info(
        "gather-essentials: section %s wrote %s.", section.path_full, ", ".join(wrote)
    )
    return {"wrote": wrote, "skipped": skipped}, None


def _record_failure(section, message):
    """
    Put a failed call in the manifest log and leave every flag alone.

    `update_manifest` with no flag named is the one way to write that something
    was attempted and did not finish. Returning the message is what the caller
    hands back as the second half of its pair.
    """
    manifests.update_section_manifest(
        section, operation=OPERATION, errors=[message]
    )
    logger.warning("gather-essentials: section %s: %s", section.path_full, message)
    return message


def write_digest(section, answer):
    """
    Write the section's own digest, and stand down what it has just invalidated.

    The five prose fields go in **as a complete set**, together with their
    `own_*` twins: until an up step replaces them, a section's own values are
    its final values, and a row holding a mix of absorbed and own-text values is
    worse than either.

    A leaf is marked absorbed on the spot -- it has no subtree, so its own
    representation already stands for everything beneath it, and saying so here
    is what keeps the pyramid from scheduling an up step that has nothing to do.
    A section with children gets the opposite: whatever absorbed claim it had is
    now built on a digest that has changed, so the claim goes.
    """
    is_leaf = not section.children().exists()
    prose = {
        "caption": answer["caption"],
        "theme": answer["theme"],
        "prose_summary": answer["prose_summary"],
        "brief_summary": answer["brief_summary"],
        "llm_summary": answer["llm_summary"],
    }

    digest, _created = EssentialDigest.objects.update_or_create(
        in_section=section,
        in_block=None,
        defaults={
            "in_book_mn": section.of_book.machine_name,
            "in_section_pf": str(section.path_full),
            **prose,
            **{f"own_{key}": value for key, value in prose.items()},
            "absorbed_at": timezone.now() if is_leaf else None,
        },
    )

    manifests.update_section_manifest(
        section,
        essential="digest",
        operation=OPERATION,
        notes={"digest_record_id": digest.pk},
    )

    if is_leaf:
        manifests.update_section_manifest(
            section,
            essential=ABSORBED,
            operation=OPERATION,
            notes={"reason": "leaf: the section is its own subtree"},
        )
    else:
        manifests.remove_from_manifest(
            SectionInfoRecord, section, essentials=[ABSORBED], operation=OPERATION
        )

    invalidate_absorbed_ancestors(section, operation=OPERATION)
    return digest


def write_outline(section, answer):
    """Write the section's outline, validated through its own pydantic model."""
    segments = EssentialOutline.ParagraphSegments(
        paragraph_segments=[
            EssentialOutline.ParagraphSegment(
                ranges=[str(value) for value in segment.get("ranges") or []],
                caption=segment.get("caption") or "",
                description=segment.get("description") or "",
                keywords=[str(value) for value in segment.get("keywords") or []],
            )
            for segment in answer.get("paragraph_segments") or []
        ]
    )

    outline, _created = EssentialOutline.objects.update_or_create(
        in_section=section,
        in_block=None,
        defaults={
            "in_book_mn": section.of_book.machine_name,
            "in_section_pf": str(section.path_full),
            "segments": segments.model_dump(mode="json"),
        },
    )

    manifests.update_section_manifest(
        section,
        essential="outline",
        operation=OPERATION,
        notes={"outline_record_id": outline.pk},
    )
    return outline

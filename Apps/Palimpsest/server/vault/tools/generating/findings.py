"""
Asking one facet of five blocks at a time: the block-level findings.

One facet, one batch, one call. The facet's own query carries the instruction --
the whole point of a facet is that what to look for is data rather than code --
and three things are added around it, each of which exists because the answer was
worse without it:

  * **The sibling exclusions.** A single-facet query has no competing bucket, so
    it admits anything loosely associated with the facet; the old hardcoded
    extraction got this for free by asking for people, times, places and works in
    one schema, which told the model implicitly that a country is not a person.
    Listing the other active facets gives a finding somewhere else to go.
  * **The non-finding filter.** Models answer "no time period found" as though it
    were a finding, in English even when the book is not, and such a row reaches
    the reader as an entity called "no time period found". The prompt asks for an
    empty list and this catches what comes anyway.
  * **Quote verification.** A finding whose quote cannot be found in the block it
    was filed against is either invented or filed against the wrong paragraph.
    Either way it is dropped, and the offsets of the ones that survive are kept
    so the reader highlights the passage instead of searching for it again.

**Every block in the batch is flagged, not only the ones that yielded a
finding.** The query ran over all of them, and a paragraph that genuinely
mentions nobody is done. Flagging only the productive blocks would re-ask the
barren ones on every run for ever -- which is this pipeline's most expensive
mistake and the reason the manifest treats an empty result as a result.
"""

import logging

from service import answering
from vault.models import (
    ContentInfoRecord,
    EssentialDigest,
    FindingOccurrence,
    SectionInfoRecord,
    derive_finding_scope,
    get_active_facets_for_book,
)
from vault.tools import manifests
from vault.tools.findings import discard_block_leftovers
from vault.tools.languages import language_name
from vault.tools.quotes import locate_quote

logger = logging.getLogger(__name__)

#: What goes in the manifest log of the blocks this module writes.
OPERATION = "find_facets"

#: Blocks per call, as the old server had it.
BATCH_SIZE = 5

#: Characters of block text in one prompt, across the whole batch.
BATCH_TEXT_BUDGET = 60000

#: Drop a finding whose quote cannot be located in the block it was reported
#: for. False keeps everything the model returns, which is only useful while
#: working on a prompt.
VERIFY_QUOTES = True

#: Phrases that mean "I found nothing", in English plus the languages the
#: library holds. English is always checked, because a model falls back to it
#: when it has nothing to report in the book's own language.
NON_FINDING_PHRASES = {
    "en": [
        "no information", "not found", "none found", "no mentions", "no relevant",
        "n/a", "not mentioned", "not available", "no specific", "no time period",
        "no geographical", "no person", "no organization", "none mentioned",
    ],
    "da": [
        "ingen oplysninger", "ingen information", "ikke fundet", "ingen fundet",
        "ingen omtale", "ikke nævnt", "ikke angivet", "ikke tilgængelig",
        "ingen relevante", "ingen specifikke", "ingen tidsperiode",
        "ingen geografisk", "ingen personer", "ingen organisationer", "ingen nævnt",
    ],
    "de": [
        "keine informationen", "nicht gefunden", "keine gefunden", "keine erwähnung",
        "nicht erwähnt", "nicht angegeben", "nicht verfügbar", "keine relevanten",
        "keine spezifischen", "kein zeitraum", "keine geografische", "keine personen",
        "keine organisationen", "keine genannt",
    ],
    "fr": [
        "aucune information", "non trouvé", "aucun trouvé", "aucune mention",
        "non mentionné", "non indiqué", "non disponible", "aucun pertinent",
        "aucune pertinente", "aucun spécifique", "aucune période",
        "aucune zone géographique", "aucune personne", "aucune organisation",
        "aucun mentionné",
    ],
}
# 'dk' is this project's wrong code for Danish, and it is in the data. See
# vault/tools/languages.py.
NON_FINDING_PHRASES["dk"] = NON_FINDING_PHRASES["da"]


def is_valid_finding(finding, language=None):
    """
    Whether this is a real extraction or a model saying "nothing here".

    Pure, and tested directly: it reads a dict and a language code. It lives
    beside the prompt that provokes the behaviour rather than in `vault/tools/`,
    because the phrase list and the instruction asking for an empty list are two
    halves of one decision.
    """
    quote = (finding.get("quote") or "").strip()
    if len(quote) < 3:
        return False

    phrases = list(NON_FINDING_PHRASES["en"])
    if language:
        phrases += NON_FINDING_PHRASES.get(language.strip().lower(), [])

    said = f"{finding.get('name') or ''} {finding.get('description') or ''}".lower()
    return not any(phrase in said for phrase in phrases)


def sibling_exclusions(facet, sibling_facets):
    """
    Describe the other facets being collected, so that a finding which is not an
    instance of this one has somewhere else to belong.
    """
    others = [other for other in (sibling_facets or []) if other.pk != facet.pk]
    if not others:
        return ""

    lines = []
    for other in others:
        prose = (other.prose_description or "").strip()
        hint = prose.splitlines()[0].strip() if prose else ""
        line = f"- {other.machine_name_plural} ({other.name})"
        if hint:
            line += f": {hint}"
        lines.append(line)

    singular = facet.machine_name_singular or facet.name
    return (
        "\n\nOTHER FACETS: these are collected separately, by their own queries:\n"
        + "\n".join(lines)
        + "\nA finding that belongs to one of those facets belongs THERE, not "
        f"here. Leave it out, even when it stands in the same sentence as a real "
        f"{singular}. Return only findings that genuinely are instances of "
        f"{facet.name} itself. When in doubt about which facet something belongs "
        "to, leave it out."
    )


def answer_schema(block_ids):
    """One entry per finding, each naming the block it came from."""
    return {
        "results": {
            "type": "array",
            "description": (
                "Every finding in these blocks, or an empty list when there are "
                "none. block_id is copied exactly from the material and is one "
                f"of: {', '.join(block_ids)}."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "block_id": {
                        "type": "string",
                        "description": "The Block ID this finding was found in.",
                    },
                    "name": {
                        "type": "string",
                        "description": "The name as used in this passage, in the language of the source text.",
                    },
                    "justification": {
                        "type": "string",
                        "description": (
                            "One short sentence on why this is an instance of the "
                            "facet being collected, and not of one of the other "
                            "facets listed. In the language of the source text."
                        ),
                    },
                    "description": {
                        "type": "string",
                        "description": "What this passage says about it, in the language of the source text.",
                    },
                    "quote": {
                        "type": "string",
                        "description": "The words from the block that say so, copied verbatim.",
                    },
                },
                "required": [
                    "block_id",
                    "name",
                    "justification",
                    "description",
                    "quote",
                ],
            },
        }
    }


def build_instruction(facet, language, sibling_facets):
    lang = language_name(language) or "the language of the source text"
    return (
        f"You are extracting information for the facet: {facet.name}.\n"
        f"Goal: {facet.query_block[language]}\n"
        "Return a list of findings, each associated with a block ID. If no "
        'relevant information is found in the text, return an empty list: '
        '{ "results": [] }.\n'
        "CRITICAL: Do NOT return placeholder findings or 'non-findings' like 'no "
        "time period found', 'none', 'n/a', or similar messages. If it is not in "
        "the text, it should not be in the output.\n"
        f"IMPORTANT: The book is written in {lang}. Write the name and the "
        f"description of every finding in {lang}. Do not translate into English "
        "and do not mix languages. The quote must be copied verbatim from the "
        "block text, proper names keep the form used in the text, and the JSON "
        "field names of the schema stay exactly as given."
        + sibling_exclusions(facet, sibling_facets)
    )


def build_prompt(blocks):
    """
    The blocks, each under its own id, with its summary as context.

    The summary comes from the block's digest, which is why `blocks_summarize`
    runs before this phase when both are asked for: a paragraph read with one
    sentence of context above it yields better findings than one read bare. An
    unsummarised block simply has an empty context line.
    """
    digests = {
        digest.in_block_id: digest
        for digest in EssentialDigest.objects.filter(in_block__in=blocks)
    }
    pieces, used = [], 0
    for block in blocks:
        digest = digests.get(block.pk)
        context = ""
        if digest:
            context = digest.brief_summary or digest.prose_summary or ""
        piece = (
            f"Block ID: {block.path_id}\nSummary Context: {context}\n"
            f"Content:\n{block.content_text}\n\n---\n"
        )
        if used + len(piece) > BATCH_TEXT_BUDGET and pieces:
            logger.warning(
                "find_facets: batch truncated at %s blocks by the prompt budget.",
                len(pieces),
            )
            break
        pieces.append(piece)
        used += len(piece)
    return f"Find occurrences in these blocks:\n{''.join(pieces)}"


def blocks_find_facets_batch(section, batch, facet, sibling_facets=None, force=False):
    """
    One facet, one batch. Returns `({"created": n, "blocks": n}, None)` or
    `(None, message)`.

    `sibling_facets` is computed here when not given, but
    `get_active_facets_for_book` cascades per facet, so a caller that loops
    should compute it once and pass it in.
    """
    language = section.of_book.language
    if language not in (facet.query_block or {}):
        # Not a failure: this facet simply has no query in this book's language,
        # and asking in another language would answer about another book.
        logger.info(
            "find_facets: facet %s has no query for language %r; skipping.",
            facet.machine_name_plural,
            language,
        )
        return {"created": 0, "blocks": 0, "skipped": True}, None

    pending = manifests.filter_pending(
        ContentInfoRecord, batch, facet=facet.machine_name_plural, force=force
    )
    if not pending:
        logger.info(
            "find_facets: all %s block(s) of this batch are done for %s; not asking.",
            len(batch),
            facet.machine_name_plural,
        )
        return {"created": 0, "blocks": 0}, None
    if len(pending) != len(batch):
        logger.info(
            "find_facets: %s: skipping already-done block(s) %s",
            facet.machine_name_plural,
            ", ".join(b.path_id for b in batch if b not in pending),
        )

    # Whatever is on these blocks for this facet is the debris of a half-finished
    # run: the flag is not set, so by the manifest's own rule it is not trusted.
    discard_block_leftovers(section, pending, facet)

    if sibling_facets is None:
        sibling_facets = get_active_facets_for_book(section.of_book)

    try:
        answer = answering.answer_object(
            build_prompt(pending),
            build_instruction(facet, language, sibling_facets),
            answer_schema([block.path_id for block in pending]),
            name="block_findings",
        )
    except answering.ProviderUnavailable:
        raise
    except answering.AnswerNotUnderstood as exc:
        return None, _record_batch_failure(
            pending, facet, f"The batch answer could not be read: {exc}"
        )
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, _record_batch_failure(
            pending, facet, f"Find-facets call failed: {exc}"
        )

    created = write_findings(section, pending, facet, answer.get("results") or [])

    # Every block in the batch, productive or not. See the module docstring.
    for block in pending:
        manifests.update_content_manifest(
            block,
            facet=facet.machine_name_plural,
            operation=OPERATION,
            notes={"facet_id": facet.pk, "facet_name": facet.name},
        )

    if created:
        # New occurrences make the section's clustering for this facet
        # incomplete, so the claim is stood down and the clustering phase looks
        # at this facet again.
        manifests.remove_from_manifest(
            SectionInfoRecord,
            section,
            facet_contexts=[facet.machine_name_plural],
            operation=OPERATION,
        )

    logger.info(
        "find_facets: %s in section %s: %s finding(s) from %s block(s).",
        facet.machine_name_plural,
        section.path_full,
        created,
        len(pending),
    )
    return {"created": created, "blocks": len(pending)}, None


def write_findings(section, blocks, facet, results):
    """
    Turn the answer into occurrences, dropping what cannot be trusted.

    Three reasons to drop one, and each is logged rather than silent: it is a
    non-finding placeholder, it names a block that was not in the batch, or its
    quote is not in the block it was filed against.
    """
    by_path_id = {block.path_id: block for block in blocks}
    created = 0

    for finding in results:
        if not isinstance(finding, dict):
            continue
        if not is_valid_finding(finding, section.of_book.language):
            logger.info(
                "find_facets: dropping a non-finding for %s: %r",
                facet.machine_name_plural,
                finding.get("name"),
            )
            continue

        block = by_path_id.get(str(finding.get("block_id")))
        if block is None:
            logger.warning(
                "find_facets: the answer named block %r, which was not in the batch.",
                finding.get("block_id"),
            )
            continue

        span = locate_quote(finding.get("quote"), block.content_text or "")
        if VERIFY_QUOTES and span is None:
            logger.info(
                "find_facets: dropping %r in block %s: its quote is not in that "
                "block.",
                finding.get("name"),
                block.path_id,
            )
            continue

        extracted = {"justification": finding.get("justification") or ""}
        if span:
            extracted["quote_start"], extracted["quote_end"] = span

        FindingOccurrence.objects.create(
            of_facet=facet,
            # Stated, not left to the column default, which is 'section' and
            # would mislabel every block finding. derive_finding_scope is the
            # single definition of the rule.
            scope=derive_finding_scope(in_block=block, in_section=section),
            in_book=section.of_book,
            in_book_mn=section.of_book.machine_name,
            in_section=section,
            in_section_pf=str(section.path_full),
            in_block=block,
            in_block_pi=block.path_id,
            name=finding.get("name") or "",
            description=finding.get("description") or "",
            quote=finding.get("quote") or "",
            extracted_data=extracted,
        )
        created += 1

    return created


def _record_batch_failure(blocks, facet, message):
    """
    Record one failed call against every block it was about.

    The batch is consumed whether or not the call worked -- see
    `generating/blocks.py`, which says why at length -- so this log entry is the
    only trace that these blocks were attempted for this facet. No flag is set,
    so a later run asks again.
    """
    for block in blocks:
        manifests.update_content_manifest(
            block,
            operation=OPERATION,
            notes={
                "facet_id": facet.pk,
                "facet_name": facet.name,
                "batch_start": blocks[0].path_id,
            },
            errors=[message],
        )
    logger.warning(
        "find_facets: batch starting at %s failed for %s: %s",
        blocks[0].path_id,
        facet.machine_name_plural,
        message,
    )
    return message


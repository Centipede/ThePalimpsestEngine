"""
Asking a facet of a whole section: the findings a paragraph cannot hold.

Some findings only exist at the size of a chapter. "What is this section mainly
about" has no answer in any one paragraph, and the facet machinery has three
variants for the question: **one** central finding, **a few** central findings,
or **many** tag-like ones. Which of the three are asked is a property of the
facet's application to this book, not of the facet, because the same facet is
worth one answer in a novel and twenty in a reference work.

**Two passes, as the old server had it, and the division is the point.** First a
prose analysis in the facet's own language, where the model may reason at
length; then a structured pass that turns that prose into rows against the
facet's stored schema. Asking for prose and structure in one call gets worse
prose, because a schema is an instruction to be brief. Asking twice costs a call
and keeps the reasoning.

**One facet per slice**, prose and all its variants together. The manifest flag
is per facet and means "every enabled variant ran without error", so the
variants of one facet cannot be split across slices without making that flag a
lie. Zero findings from a variant is a *completed* variant -- a chapter may
genuinely contain none -- but a variant that failed leaves the flag off, or a
half-failed facet becomes indistinguishable from one that had nothing to report.

Note, December 2026: no facet application in the live library enables a section
variant, so this phase currently finds nothing to do there. It is built because
the frontend can ask for it and the old worker had it, and it is tested here
rather than against real data.
"""

import logging

from service import answering
from vault.models import (
    FindingOccurrence,
    SectionInfoRecord,
    cascade_facets_for_book,
    derive_finding_scope,
)
from vault.tools import manifests
from vault.tools.languages import language_name

logger = logging.getLogger(__name__)

#: What goes in the section manifest log when this phase writes.
OPERATION = "section_find_facets"

#: Characters of section text in the prose prompt.
SECTION_TEXT_BUDGET = 120000

#: The three variants, as (flag on the application, query field, schema field).
VARIANTS = (
    ("one", "use_section_one", "query_section_one", "schema_section_one"),
    ("few", "use_section_few", "query_section_few", "schema_section_few"),
    ("many", "use_section_many", "query_section_many", "schema_section_many"),
)

#: The variants that ask for a list rather than a single finding.
LIST_VARIANTS = frozenset({"few", "many"})


def enabled_variants(facet, application, language):
    """
    The variants this facet's application asks for, that have a query in this
    language. Returns `[(name, query, schema), ...]`.

    A variant with no query in the book's language is dropped rather than asked
    in another: the answer would be about another book's language, and a
    half-translated finding is worse than a missing one.
    """
    found = []
    for name, use_field, query_field, schema_field in VARIANTS:
        if not getattr(application, use_field, False):
            continue
        query = (getattr(facet, query_field, None) or {}).get(language)
        if not query:
            logger.info(
                "section_find_facets: %s/%s has no query for language %r; skipping.",
                facet.machine_name_plural,
                name,
                language,
            )
            continue
        found.append((name, query, getattr(facet, schema_field, None)))
    return found


def section_facets_for(section, facet_names, force=False):
    """
    The facets this section owes section-level work on, as `[(facet, app)]`.

    Three filters, in the order that costs least: the facet must be asked for,
    its application must enable at least one section variant, and it must not
    already be flagged in the section's manifest. A facet that is done costs
    nothing here -- not even a place in the prompt.
    """
    from vault.models import FacetQuery

    done = [] if force else manifests.read_completed(SectionInfoRecord, section)["facets"]
    language = section.of_book.language
    wanted = []

    for name in facet_names:
        if name in done:
            logger.info(
                "section_find_facets: facet %s is already done for section %s.",
                name,
                section.path_full,
            )
            continue
        facet = FacetQuery.objects.filter(machine_name_plural=name).first()
        if facet is None:
            logger.warning("section_find_facets: facet %r is gone; skipping.", name)
            continue
        application = cascade_facets_for_book(section.of_book, facet)
        if application is None or application.disable:
            continue
        if not enabled_variants(facet, application, language):
            continue
        wanted.append((facet, application))

    return wanted


def section_text(section):
    """
    The section's paragraphs, numbered from 1 -- the same addressing the outline
    uses, so a quote can be traced back to where it came from.
    """
    pieces = [f"Book: {section.of_book.title}\nSection: {section.title_text}\n"]
    used = len(pieces[0])
    for index, block in enumerate(section.contents_ordered(), start=1):
        piece = f"\nParagraph {index}: {block.content_text}\n"
        if used + len(piece) > SECTION_TEXT_BUDGET and index > 1:
            logger.warning(
                "section_find_facets: section %s truncated at paragraph %s by the "
                "prompt budget.",
                section.path_full,
                index - 1,
            )
            break
        pieces.append(piece)
        used += len(piece)
    return "".join(pieces)


def build_prose_instruction(facet, language):
    lang = language_name(language) or "the language of the source text"
    return (
        "You are an expert analyst. You will be given a book section and what to "
        f"look for in it, for the facet: {facet.name}. Provide a rich prose "
        "analysis answering what is asked. Be detailed and capture nuances.\n"
        f"IMPORTANT: The book is written in {lang}. Write the analysis in {lang}. "
        "Do not translate into English and do not mix languages. Quotes must be "
        "copied verbatim from the section text, and proper names keep the form "
        "used in the text."
    )


def build_prose_prompt(section, variants):
    asked = "\n".join(
        {
            "one": f"- One central finding: {query}",
            "few": f"- A few central findings: {query}",
            "many": f"- Many tag-like findings: {query}",
        }[name]
        for name, query, _schema in variants
    )
    return (
        f"Section content:\n{section_text(section)}\n\n"
        f"What to look for:\n{asked}\n"
    )


#: The only keywords the provider's strict JSON-schema mode accepts. A stored
#: facet schema was written for a validator that accepted everything, so anything
#: else is dropped: `format`, `minItems`, `pattern` and their kind constrain the
#: *values*, which strict mode does not police and which the prompt asks for in
#: words anyway.
STRICT_KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "additionalProperties",
        "items",
        "enum",
        "anyOf",
        "description",
        "title",
    }
)


def strict_schema(node, where="schema"):
    """
    One sub-schema, rewritten into what strict structured output accepts.

    Strict mode is narrower than the JSON Schema these were written in, in three
    ways that all showed up in the first live run:

      * **Every object must list every key in `required`** and set
        `additionalProperties: false`. A field the model cannot fill comes back
        empty, which is the same bargain the essentials phase makes.
      * **Every array must declare `items`.** A tuple written as `prefixItems`
        -- `interval_years` is `[start, end]` that way -- leaves no `items` at
        all, and the call is refused outright. A homogeneous tuple collapses to
        an array of that type, which says the same thing minus the length; a
        mixed one collapses to strings, with a warning, because guessing one
        branch would be worse than asking for text.
      * **Unknown keywords are refused**, not ignored. See `STRICT_KEYWORDS`.
    """
    if not isinstance(node, dict) or not node:
        return {"type": "string"}

    out = {key: value for key, value in node.items() if key in STRICT_KEYWORDS}
    kind = out.get("type")

    if kind is None:
        # Infer rather than refuse: these schemas predate strict mode and a
        # missing `type` beside `properties` means exactly one thing.
        if "properties" in node:
            kind = "object"
        elif "items" in node or "prefixItems" in node:
            kind = "array"
        else:
            kind = "string"
        out["type"] = kind

    if "anyOf" in out:
        out["anyOf"] = [
            strict_schema(branch, f"{where}|") for branch in out["anyOf"]
        ]
        return out

    if kind == "object":
        properties = {
            name: strict_schema(value, f"{where}.{name}")
            for name, value in (node.get("properties") or {}).items()
        }
        out["properties"] = properties
        out["required"] = list(properties)
        out["additionalProperties"] = False
        return out

    if kind == "array":
        items = node.get("items")
        if not isinstance(items, dict) or not items:
            items = _items_from_prefix(node.get("prefixItems"), where)
        out["items"] = strict_schema(items, f"{where}[]")
        return out

    return out


def _items_from_prefix(prefix_items, where):
    """
    An `items` for a tuple written as `prefixItems`, or a string fallback.

    A tuple of one repeated type is an array of that type with the length
    dropped, which is a faithful translation. Anything else is text, and said so
    out loud.
    """
    if isinstance(prefix_items, list) and prefix_items:
        kinds = {
            item.get("type") for item in prefix_items if isinstance(item, dict)
        }
        if len(kinds) == 1 and None not in kinds:
            return {"type": kinds.pop()}
    logger.warning(
        "section_find_facets: %s is an array with no usable item type; asking "
        "for strings. Fix the facet's schema to say what it holds.",
        where,
    )
    return {"type": "string"}


def strict_object(properties, required=None):
    """
    A JSON-schema object the provider's strict mode will accept, from a stored
    properties map. `required` is ignored on purpose: strict mode requires every
    key, and a field the model cannot fill comes back empty.
    """
    return strict_schema(
        {"type": "object", "properties": dict(properties or {})}, "schema"
    )


def schema_properties(schema):
    """
    The properties map of a stored facet schema, however it was written.

    A schema may be a whole JSON schema (`{"type": "object", "properties":
    {...}}`) or just the properties map. Both shapes are in the data.
    """
    if not isinstance(schema, dict) or not schema:
        return None
    if "properties" in schema and isinstance(schema["properties"], dict):
        return schema["properties"]
    if "type" in schema:
        return None
    return schema


def variant_schema(variant, properties):
    """The answer shape for one variant: a list for few/many, one for one."""
    item = strict_object(properties)
    if variant in LIST_VARIANTS:
        return {
            "findings": {
                "type": "array",
                "description": "Every finding of this kind, or an empty list.",
                "items": item,
            }
        }
    return dict(item["properties"])


def extract_structured(facet, variant, prose, properties, language):
    """
    Turn the prose into rows. Returns `(findings, None)` or `(None, message)`.

    An empty list is a result, not a failure: a chapter may genuinely contain
    none of what was asked for.
    """
    lang = language_name(language) or "the language of the prose"
    instruction = (
        "Convert this prose analysis into structured data according to the "
        f"schema. The prose is written in {lang}: keep all text values in that "
        "language and do not translate them. The field names of the schema stay "
        "exactly as given. Leave a field empty when the prose does not say."
    )
    try:
        answer = answering.answer_object(
            f"Prose: {prose}",
            instruction,
            variant_schema(variant, properties),
            name=f"{facet.machine_name_singular}_{variant}",
        )
    except answering.ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, str(exc)

    if variant in LIST_VARIANTS:
        found = answer.get("findings")
        return (found if isinstance(found, list) else []), None
    return ([answer] if answer else []), None


def section_find_facets(section, facet, application, force=False):
    """
    One facet of one section: prose, then rows. Returns `(result, None)` or
    `(None, message)`.

    The flag goes on only when every enabled variant came back without error.
    """
    language = section.of_book.language
    variants = enabled_variants(facet, application, language)
    if not variants:
        return {"variants": [], "created": 0, "settled": False}, None

    try:
        prose_answer = answering.answer_object(
            build_prose_prompt(section, variants),
            build_prose_instruction(facet, language),
            {
                "analysis": {
                    "type": "string",
                    "description": (
                        "The prose analysis, in the language of the source text."
                    ),
                }
            },
            name="facet_prose",
        )
    except answering.ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        message = f"Prose analysis for {facet.machine_name_plural} failed: {exc}"
        _record_failure(section, facet, [message])
        return None, message

    prose = (prose_answer.get("analysis") or "").strip()
    if not prose:
        message = f"No prose analysis returned for {facet.machine_name_plural}."
        _record_failure(section, facet, [message])
        return None, message

    # The facet is not flagged, so nothing stored for it at section level is
    # trusted: a half-finished earlier run left occurrences behind and writing
    # is a create(), so they would otherwise accumulate on every attempt. An
    # exact scope match, not "everything that is not content level": a
    # segment-level finding is not this facet's section-level output and must
    # survive a section-level regeneration.
    discarded, _ = FindingOccurrence.objects.filter(
        in_section=section,
        of_facet=facet,
        scope=FindingOccurrence.Scope.SECTION,
    ).delete()
    if discarded:
        logger.info(
            "section_find_facets: discarded %s leftover section-level "
            "occurrence(s) for %s before regenerating.",
            discarded,
            facet.machine_name_plural,
        )

    covered, failures, created = [], [], 0

    for variant, _query, schema in variants:
        properties = schema_properties(schema)
        if properties is None:
            # No schema: the prose itself is the finding. Worth a warning,
            # because a variant enabled without a schema is usually an oversight
            # rather than a choice.
            logger.warning(
                "section_find_facets: %s/%s is enabled but has no schema; "
                "storing the prose itself.",
                facet.machine_name_plural,
                variant,
            )
            write_occurrence(section, facet, variant, description=prose)
            created += 1
            covered.append(variant)
            continue

        found, error = extract_structured(facet, variant, prose, properties, language)
        if error is not None:
            failures.append(
                f"Structured extraction failed for {facet.machine_name_plural} "
                f"({variant}): {error}"
            )
            continue
        for data in found:
            write_occurrence(section, facet, variant, extracted=data)
            created += 1
        covered.append(variant)

    notes = {
        "facet_id": facet.pk,
        "facet_name": facet.name,
        "variants_covered": covered,
        "findings": created,
    }
    settled = not failures
    if failures:
        notes["variants_failed"] = len(failures)

    manifests.update_section_manifest(
        section,
        facet=facet.machine_name_plural if settled else None,
        operation=OPERATION,
        notes=notes,
        errors=failures or None,
    )

    logger.info(
        "section_find_facets: %s in section %s: %s finding(s) over variant(s) %s%s.",
        facet.machine_name_plural,
        section.path_full,
        created,
        ", ".join(covered) or "none",
        "" if settled else " (not flagged: a variant failed)",
    )
    return {"variants": covered, "created": created, "settled": settled}, None


def write_occurrence(section, facet, variant, description=None, extracted=None):
    """
    One section-level occurrence, tagged with the variant that produced it.

    The name is looked for in the data under the handful of keys a schema is
    likely to use, and falls back to the facet's own name -- a section-level
    finding is often a statement about the section rather than a named thing.
    """
    extracted = extracted or {}
    name = (
        extracted.get("name")
        or extracted.get("title")
        or extracted.get("entity")
        or facet.name
    )
    if description is None:
        description = (
            extracted.get("description")
            or extracted.get("summary")
            or extracted.get("details")
            or ""
        )

    return FindingOccurrence.objects.create(
        of_facet=facet,
        # A section-level finding has no block pointer. Stated rather than left
        # to the column default, so the row does not depend on what that default
        # happens to be.
        scope=derive_finding_scope(in_block=None, in_section=section),
        in_book=section.of_book,
        in_book_mn=section.of_book.machine_name,
        in_section=section,
        in_section_pf=str(section.path_full),
        name=answering.scrub(str(name)),
        description=answering.scrub(str(description)),
        extracted_data=extracted,
        subquery_tag=f"section_{variant}",
    )


def _record_failure(section, facet, errors):
    """A failure before any variant ran: logged, flagging nothing."""
    manifests.update_section_manifest(
        section,
        operation=OPERATION,
        notes={"facet_id": facet.pk, "facet_name": facet.name},
        errors=errors,
    )
    for message in errors:
        logger.warning("section_find_facets: %s", message)

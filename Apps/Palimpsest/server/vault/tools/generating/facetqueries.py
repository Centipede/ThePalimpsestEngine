"""
Drafting a facet's four queries from its prose description.

A facet is defined twice: once in prose, for the person maintaining it, and once
as four prompts in every language the library holds -- one for a paragraph, and
three for a whole section at different sizes. Writing those twenty-odd prompts by
hand is the part of adding a facet that stops people adding facets, so the
facet editor has a button that drafts them.

**Three things make this different from everything else in this package.** It
runs inside a request rather than a runner slice, because there is nothing to
queue: the records it writes are the facet's own fields and the person is looking
at them. It is the only generating tool whose subject is configuration rather
than a book. And it writes **only what is missing**: a prompt somebody has edited
by hand is not a gap, and quietly replacing it with a fresh draft would make the
button dangerous to press -- which, for a button whose whole purpose is to be
pressed early and often, is the only failure that matters.

Per language, so one unreadable answer costs that language and no other.
"""

import logging

from service import answering
from vault.tools.languages import language_name

logger = logging.getLogger(__name__)

#: The four query fields, in the order they are explained to the model.
QUERY_FIELDS = (
    "query_block",
    "query_section_one",
    "query_section_few",
    "query_section_many",
)

INSTRUCTION = (
    "The user will provide a prose description of a research facet. Your task is "
    "to generate four different LLM prompts (queries) for scanning text at "
    "different levels of detail.\n"
    "1. 'query_block': Use this to find all relevant occurrences in a single "
    "paragraph. Example for 'person': 'List all people mentioned in this "
    "paragraph with a brief description and a quote.'\n"
    "2. 'query_section_one': Use this to find the single most important entity "
    "in a whole chapter. It should be very detailed and verbose. Example for "
    "'person': 'Identify the single most central person in this chapter. Provide "
    "a very detailed biography based only on this chapter, including their role, "
    "actions, and key quotes.'\n"
    "3. 'query_section_few': Use this to find the few most important entities in "
    "a chapter. Leave out anything peripheral. Example for 'person': 'Identify "
    "the 3-5 main figures this chapter is about. For each, describe their "
    "primary contribution to the narrative here.'\n"
    "4. 'query_section_many': Use this to find a broad list of all entities of "
    "this type. Example for 'person': 'List all people, historical or fictional, "
    "mentioned in this chapter as tag-like entities.'\n"
    "\n"
    "Ensure all queries are adapted to the provided facet description."
)


def answer_schema(wanted):
    """One string per query still missing, and nothing for the ones already written."""
    described = {
        "query_block": "The prompt for finding every occurrence in one paragraph.",
        "query_section_one": (
            "The prompt for the single most important instance in a whole "
            "section. Detailed and verbose."
        ),
        "query_section_few": (
            "The prompt for the few central instances in a section, leaving out "
            "the peripheral."
        ),
        "query_section_many": (
            "The prompt for a broad, tag-like list of every instance in a section."
        ),
    }
    return {field: {"type": "string", "description": described[field]} for field in wanted}


def missing_fields(facet, language):
    """Which of the four this facet has nothing for in this language."""
    return [
        field
        for field in QUERY_FIELDS
        if not (getattr(facet, field) or {}).get(language)
    ]


def library_languages():
    """
    Every language the library actually holds, so a facet is drafted for the
    books that exist rather than for a list of languages somebody once typed.
    """
    from vault.models import Book

    return sorted(
        {
            code
            for code in Book.objects.values_list("language", flat=True).distinct()
            if code
        }
    )


def draft_for_language(facet, language):
    """
    Draft the queries this facet is missing in one language.

    Returns `(filled, None)` -- a dict of field name to the prompt drafted -- or
    `(None, message)`. An empty dict means nothing was missing, which costs no
    call.
    """
    wanted = missing_fields(facet, language)
    if not wanted:
        return {}, None

    lang = language_name(language) or language
    instruction = (
        INSTRUCTION
        + f"\nWrite every query in {lang}. The JSON field names stay exactly as "
        "given and are not translated."
    )

    try:
        answer = answering.answer_object(
            facet.prose_description,
            instruction,
            answer_schema(wanted),
            name="facet_queries",
        )
    except answering.ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, f"{lang}: {exc}"

    filled = {}
    for field in wanted:
        drafted = (answer.get(field) or "").strip()
        if drafted:
            filled[field] = drafted
    return filled, None


def populate_facet_queries(facet, languages=None):
    """
    Draft every query this facet is missing, in every language the library
    holds. Returns `(written, errors)`.

    `written` maps language code to the fields drafted for it; `errors` is one
    message per language that could not be drafted. The facet is saved once, with
    only the fields that changed -- so a language that failed leaves the rest
    intact, and a second press of the button asks only for what is still missing.
    """
    if not (facet.prose_description or "").strip():
        raise ValueError("No prose description available to populate from.")

    written, errors = {}, []

    for language in languages if languages is not None else library_languages():
        filled, error = draft_for_language(facet, language)
        if error is not None:
            logger.warning(
                "facet queries: %s: %s", facet.machine_name_plural, error
            )
            errors.append(error)
            continue
        if not filled:
            continue
        for field, text in filled.items():
            # The JSONField may be None on a facet nobody has drafted yet.
            current = dict(getattr(facet, field) or {})
            current[language] = text
            setattr(facet, field, current)
        written[language] = sorted(filled)

    if written:
        facet.save(update_fields=list(QUERY_FIELDS))
        logger.info(
            "facet queries: %s drafted %s.",
            facet.machine_name_plural,
            ", ".join(f"{code} ({len(fields)})" for code, fields in written.items()),
        )

    return written, errors

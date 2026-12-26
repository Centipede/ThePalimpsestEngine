"""
The three layers of identity matching that cost money.

Layer 1 is `scanning.candidate_contexts_in_section`, which is a queryset and is
not here: same facet, not already identified, not already decided about. What is
here is what happens to the survivors.

  * **The dossier** (`build_dossier`) -- everything known about one identity,
    condensed for a model rather than a reader. Two prose passes: one over the
    Wikipedia article, one over the occurrences already linked. In English
    whatever the books' languages, deliberately: one identity's occurrences can
    span books in several languages, so the dossier needs one language they can
    all be compared against.
  * **Triage** (`triage_contexts`) -- fifty candidates against one dossier in a
    single Decisions call. The dossier travels once as the shared input and is
    prompt-cached; each candidate is one cheap predicate carrying only its own
    name and a quote or two. That asymmetry is the whole reason the scan is
    affordable, and it is why each candidate comes back with its own probability
    rather than as a line in a list the model had to write out.
  * **The close comparison** (`compare_candidate`) -- one survivor read properly
    against the dossier, as a structured answer rather than a score, because the
    person deciding needs the reasoning and a Decisions answer carries a number
    and no prose.

**Two costs are bounded here rather than by the runner.** `TRIAGE_BATCH` is how
many predicates ride on one dossier, and `COMPARE_BATCH` is how many close reads
one slice does -- the second is small because a comparison is a whole call each,
and putting a readable proposal in front of someone after two ticks is worth more
than a complete answer nobody has seen.

**What a failure means here is a contract with the runner**: every function
returns `(result, None)` or `(None, message)` and raises nothing for an ordinary
provider problem. A returned message means nothing was consumed and the slice can
be retried -- which is what `DEFERRED` is for, and why a refused triage question
must never be recorded as a rejection. The alternative, dropping it, silently
loses a chapter.
"""

import logging

from django.db import IntegrityError, transaction
from django.utils import timezone

from service import answering
from vault.models import FindingCandidate
from vault.tools import wikipedia
from vault.tools.scanning import corpus_is_stale

logger = logging.getLogger(__name__)

#: Contexts per Decisions call. The API allows far more; fifty is a batch a
#: person can watch arrive.
TRIAGE_BATCH = 50

#: Close comparisons per slice. One call each, so this is small on purpose.
COMPARE_BATCH = 2

#: Below this triage probability a candidate is rejected outright, without ever
#: being compared.
TRIAGE_KEEP_PROBABILITY = 0.25

#: Below this, a compared candidate is recorded as rejected rather than put in
#: front of a person as a proposal.
PROPOSE_PROBABILITY = 0.50

#: Characters of article text sent to the dossier summarizer.
WIKIPEDIA_CHAR_BUDGET = 40000

#: Characters of occurrence text in any one prompt.
CORPUS_TEXT_BUDGET = 12000

#: Quotes per candidate in a triage question, and how much of each. Keep it
#: short: fifty of these ride on one call.
TRIAGE_QUOTE_SAMPLE = 2
TRIAGE_QUOTE_CHARS = 180

WIKIPEDIA_INSTRUCTION = (
    "Condense this encyclopedia article into a dense English briefing that "
    "another model will use to decide whether a person mentioned in an old book "
    "is this same person. Keep every identifying detail: full name and all "
    "variant names and titles, dates of birth and death, offices held with "
    "dates, places, close relatives by name, and the events this person is "
    "known for. Drop prose, assessment and anything not identifying."
)

CORPUS_INSTRUCTION = (
    "These are mentions of one person, gathered from books that may be in "
    "several languages. Condense them into a dense English briefing that another "
    "model will use to decide whether a person mentioned elsewhere is this same "
    "person. Record the name forms actually used, what the person does in these "
    "passages, who they appear alongside, and any dates or places. Do not "
    "speculate beyond the text."
)


def facet_name(identity):
    if identity.of_facet_id and identity.of_facet.machine_name_singular:
        return identity.of_facet.machine_name_singular
    return "entity"


def occurrences_as_text(occurrences, budget):
    """Flatten occurrences into prompt text, truncated at `budget` characters."""
    lines, used = [], 0
    for occurrence in occurrences:
        piece = (
            f'- In {occurrence.in_book_mn or "?"} / '
            f'{occurrence.in_section_pf or "?"}: '
            f'named "{occurrence.name or "?"}". {occurrence.description or ""} '
            f'Quote: "{(occurrence.quote or "").strip()}"'
        ).strip()
        if used + len(piece) > budget:
            break
        lines.append(piece)
        used += len(piece)
    return "\n".join(lines)


def _briefing(subject, body, instruction):
    """One prose pass. Returns (text, None) or (None, message)."""
    if not (body or "").strip():
        return None, "Nothing to summarize"

    prompt = (
        f"The subject is: {subject}\n\n"
        f"Write only the briefing, in English, as compact prose or short "
        f"labelled lines. No preamble.\n\n--- SOURCE ---\n{body}"
    )
    try:
        text = answering.answer_question(instruction, prompt)
    except answering.ProviderUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, f"Dossier summarization failed: {exc}"

    text = (text or "").strip()
    if not text:
        return None, "The model returned an empty briefing"
    return text, None


def build_dossier(identity, force=False):
    """
    Fill `llm_wikipedia` and `llm_corpus`. Returns
    `({"wikipedia": bool, "corpus": bool, "occurrence_count": int}, None)` or
    `(None, message)`.

    A dossier with neither half is reported as an error, because matching against
    an empty dossier is worse than not matching at all: every answer it produced
    would be about nothing.
    """
    info = dict(identity.dossier_info or {})
    wrote_wikipedia = False
    wrote_corpus = False

    if identity.wikipedia_url and (force or not identity.llm_wikipedia):
        title = wikipedia.title_from_url(identity.wikipedia_url)
        lang = wikipedia.lang_from_url(identity.wikipedia_url)
        if not title:
            info["wikipedia_error"] = f"Not an article URL: {identity.wikipedia_url}"
        else:
            page, error = wikipedia.plaintext(
                title, lang=lang, max_chars=WIKIPEDIA_CHAR_BUDGET
            )
            if error:
                info["wikipedia_error"] = error
                logger.warning("dossier for %s: %s", identity.name, error)
            else:
                summary, error = _briefing(
                    identity.name, page["text"], WIKIPEDIA_INSTRUCTION
                )
                if error:
                    info["wikipedia_error"] = error
                else:
                    identity.llm_wikipedia = summary
                    info["wikipedia_title"] = page["title"]
                    info.pop("wikipedia_error", None)
                    wrote_wikipedia = True

    occurrences = list(identity.linked_occurrences())
    if occurrences and (
        force or not identity.llm_corpus or corpus_is_stale(identity, len(occurrences))
    ):
        summary, error = _briefing(
            identity.name,
            occurrences_as_text(occurrences, budget=CORPUS_TEXT_BUDGET),
            CORPUS_INSTRUCTION,
        )
        if error:
            info["corpus_error"] = error
        else:
            identity.llm_corpus = summary
            info["corpus_occurrence_count"] = len(occurrences)
            info.pop("corpus_error", None)
            wrote_corpus = True

    info["model"] = answering.DEFAULT_MODEL
    identity.dossier_info = info
    identity.dossier_built_at = timezone.now()
    identity.save(
        update_fields=[
            "llm_wikipedia",
            "llm_corpus",
            "dossier_info",
            "dossier_built_at",
        ]
    )

    if not identity.dossier_text():
        return None, (
            f"Nothing known about {identity.name!r} to match against: no "
            f"Wikipedia article and no linked occurrences."
        )

    return (
        {
            "wikipedia": wrote_wikipedia,
            "corpus": wrote_corpus,
            "occurrence_count": len(occurrences),
        },
        None,
    )


def _sample_quotes(context):
    quotes = []
    for occurrence in context.occurrences.all()[:TRIAGE_QUOTE_SAMPLE]:
        text = (occurrence.quote or occurrence.description or "").strip()
        if text:
            quotes.append(f'"{text[:TRIAGE_QUOTE_CHARS]}"')
    return "; ".join(quotes) if quotes else "(no quote recorded)"


def triage_contexts(identity, contexts):
    """
    Score many contexts against one dossier in a single call -- layer 2.

    Returns `({"decided": {pk: probability}, "refused": [pk]}, None)` or
    `(None, message)`. A refused question is undecided and not a zero: the caller
    must leave it on its cursor so the next slice asks again.
    """
    if not contexts:
        return {"decided": {}, "refused": []}, None

    dossier = identity.dossier_text()
    if not dossier:
        return None, f"Identity {identity.pk} has no dossier to match against"

    kind = facet_name(identity)
    by_name = {f"c{context.pk}": context for context in contexts}

    questions = [
        {
            "name": name,
            "instructions": (
                f'A book names someone as "{context.name_probably or "?"}" in '
                f'section {context.in_section_pf or "?"}. Sample mentions: '
                f"{_sample_quotes(context)}. Is this remotely worth examining "
                f"more closely as the same {kind} as the dossier subject? Answer "
                f"yes for a plausible variant, translation, title, shortening or "
                f"OCR corruption of the subject's name, or for someone the "
                f"dossier describes. Answer no for a clearly different {kind}, "
                f"including a relative who shares the surname."
            ),
        }
        for name, context in by_name.items()
    ]

    try:
        decided_by_name, unanswered = answering.decide(
            f"Dossier on {identity.name}.\n\n{dossier}",
            questions,
            # Stable per identity, not per batch: the dossier is what is cached,
            # and it is the same dossier for every batch of this scan.
            cache_key=f"dossier-{identity.pk}",
        )
    except answering.ProviderUnavailable as exc:
        return None, str(exc)
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, f"Triage call failed: {exc}"

    decided = {by_name[name].pk: probability for name, probability in decided_by_name.items()}
    refused = [by_name[name].pk for name in unanswered if name in by_name]

    if refused:
        logger.info(
            "triage: %s context(s) left undecided for identity %s; they will be "
            "asked about again.",
            len(refused),
            identity.pk,
        )

    return {"decided": decided, "refused": refused}, None


def record_triage_results(identity, contexts, decided):
    """
    Turn triage scores into candidate rows.

    Below the keep threshold the row is written as `rejected` rather than
    skipped: that is what stops the context being proposed, and paid for, on
    every later pass.
    """
    by_pk = {context.pk: context for context in contexts}
    kept, dropped = [], []

    for pk, probability in decided.items():
        context = by_pk.get(pk)
        if context is None:
            continue
        verdict = (
            FindingCandidate.Verdict.PENDING
            if probability >= TRIAGE_KEEP_PROBABILITY
            else FindingCandidate.Verdict.REJECTED
        )
        candidate, error = upsert_candidate(
            identity,
            context,
            stage=FindingCandidate.Stage.TRIAGE,
            triage_probability=probability,
            verdict=verdict,
            evidence={"model": answering.DECISIONS_MODEL, "layer": "triage"},
        )
        if error:
            logger.warning("triage: %s", error)
            continue
        if verdict == FindingCandidate.Verdict.PENDING:
            kept.append(candidate.pk)
        else:
            dropped.append(candidate.pk)

    return {"kept": kept, "rejected": dropped}


def upsert_candidate(identity, context, **fields):
    """
    Create or update the one candidate row for this (identity, context) pair.

    The unique constraint is the point, so a race between a scan slice and a
    hand-made suggestion resolves to one row rather than an IntegrityError
    reaching the runner.
    """
    section = context.in_section
    defaults = dict(
        of_facet_id=context.of_facet_id,
        in_book_mn=section.of_book.machine_name if section else None,
        in_section_pf=str(section.path_full) if section else None,
        **fields,
    )
    try:
        with transaction.atomic():
            candidate, _ = FindingCandidate.objects.update_or_create(
                of_identity=identity, of_context=context, defaults=defaults
            )
    except IntegrityError as exc:
        return None, f"Could not record a candidate for context {context.pk}: {exc}"
    return candidate, None


COMPARISON_SHAPE = {
    "same_entity": {
        "type": "boolean",
        "description": "True only if these are one and the same individual.",
    },
    "probability": {
        "type": "number",
        "description": "0.0-1.0 confidence that they are the same individual.",
    },
    "reasoning": {
        "type": "string",
        "description": (
            "Two or three sentences in English naming the decisive evidence, "
            "for a human deciding whether to accept this."
        ),
    },
    "decisive_quotes": {
        "type": "array",
        "items": {"type": "string"},
        "description": "The quotes from the passages that settled it.",
    },
}


def comparison_instruction(kind):
    return (
        f"You decide whether two descriptions refer to the same {kind}.\n\n"
        f"You are given a dossier on a known {kind}, and a set of passages from "
        f"a book that mention someone. Books are OCR-scanned and may be in any "
        f"language, so names appear translated, titled, shortened or corrupted. "
        f"Judge the identity, not the spelling.\n\n"
        f"Be strict about relatives: a parent, child, sibling or spouse who "
        f"shares a surname or a title is a different individual, and a title "
        f"that passed down a family names different people in different "
        f"generations. Say so in your reasoning when that is what you see. Weigh "
        f"dates, offices, places and named associates above name similarity. If "
        f"the passages do not contain enough to tell, say so and give a low "
        f"probability. Write the reasoning in English."
    )


def compare_candidate(candidate):
    """
    Read one candidate context closely against the dossier -- layer 3.

    Returns `({"candidate", "probability", "verdict"}, None)` or
    `(None, message)`.

    A structured answer rather than a score: the person deciding needs the
    reasoning, and the quotes that settled it, to accept or reject without
    reading the chapter again.
    """
    identity, context = candidate.of_identity, candidate.of_context
    if identity is None or context is None:
        return None, f"Candidate {candidate.pk} has lost its identity or its context"

    dossier = identity.dossier_text()
    if not dossier:
        return None, f"Identity {identity.pk} has no dossier to match against"

    occurrences = list(
        context.occurrences.select_related("in_block", "in_section").all()
    )
    if not occurrences:
        # An empty context cannot be judged. Rejected rather than skipped, so it
        # is not looked at again on every pass.
        candidate.verdict = FindingCandidate.Verdict.REJECTED
        candidate.stage = FindingCandidate.Stage.COMPARED
        candidate.probability = 0.0
        candidate.reasoning = "The context holds no occurrences to compare."
        candidate.save(
            update_fields=["verdict", "stage", "probability", "reasoning"]
        )
        return {"candidate": candidate.pk, "skipped": "no occurrences"}, None

    passages = (
        f"--- DOSSIER: {identity.name} ---\n{dossier}\n\n"
        f'--- PASSAGES mentioning "{context.name_probably or "?"}" '
        f'in {candidate.in_section_pf or "?"} ---\n'
        f"{occurrences_as_text(occurrences, budget=CORPUS_TEXT_BUDGET)}"
    )

    try:
        answer = answering.answer_object(
            passages,
            comparison_instruction(facet_name(identity)),
            COMPARISON_SHAPE,
            name="match_comparison",
        )
    except answering.ProviderUnavailable as exc:
        return None, str(exc)
    except answering.AnswerNotUnderstood as exc:
        return None, f"Comparison of candidate {candidate.pk} came back unusable: {exc}"
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, f"Comparison failed for candidate {candidate.pk}: {exc}"

    probability = max(0.0, min(1.0, float(answer.get("probability") or 0.0)))
    same = bool(answer.get("same_entity"))

    candidate.stage = FindingCandidate.Stage.COMPARED
    candidate.probability = probability
    candidate.reasoning = answer.get("reasoning") or ""
    candidate.evidence = {
        "model": answering.DEFAULT_MODEL,
        "layer": "compare",
        "same_entity": same,
        "decisive_quotes": list(answer.get("decisive_quotes") or []),
    }
    # A model that says "not the same" but scores high is contradicting itself.
    # Take the conservative reading rather than putting it in front of a person
    # as a proposal.
    proposed = same and probability >= PROPOSE_PROBABILITY
    candidate.verdict = (
        FindingCandidate.Verdict.PENDING
        if proposed
        else FindingCandidate.Verdict.REJECTED
    )
    candidate.save(
        update_fields=["stage", "probability", "reasoning", "evidence", "verdict"]
    )

    return (
        {
            "candidate": candidate.pk,
            "probability": probability,
            "verdict": candidate.verdict,
        },
        None,
    )

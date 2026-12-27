"""
Summarising content blocks, five to a call, with the previous five behind them.

The block-level counterpart to `generating/essentials.py`. A section's own digest
is one call for the whole chapter; a block's is one call for a *batch* of
paragraphs, and the difference shapes everything here:

  * **The batch is the unit of failure.** A call that comes back unusable is
    recorded against every block in the batch and the batch is then consumed, so
    that one bad batch costs one call per run rather than one call per idle
    period for ever. The `digest` flag stays unset, so a later run picks those
    blocks up again -- which is failure mode 3 of §14, "skip the step for this
    run", applied to a batch instead of a step. `deferred` is for a phase whose
    call is indivisible and has nothing to drop; dropping is strictly better
    here, because the spend is bounded by the work rather than by the clock.
  * **The rolling context is the point.** Each batch is given the dense summary
    of the block before it, and returns the dense summary of its own last block.
    That is what makes a paragraph's summary read as part of a chapter rather
    than as an isolated fragment, and it is why these batches must be walked in
    reading order and never in parallel.

Everything else is `generating/essentials.py`'s contract: `(result, None)` or
`(None, message)`, with `ProviderUnavailable` the one exception that propagates,
and no vendor imported anywhere -- every call goes through `service.answering`.
"""

import logging

from service import answering
from vault.models import ContentInfoRecord, EssentialDigest
from vault.tools import manifests
from vault.tools.languages import language_name

logger = logging.getLogger(__name__)

#: What goes in the manifest log of the blocks this module writes.
OPERATION = "summarize"

#: Blocks per call. Five is the old server's number and is kept: it is small
#: enough that one unusable answer costs little and large enough that the rolling
#: context is not re-sent for every paragraph.
BATCH_SIZE = 5

#: Characters of block text in one prompt, across the whole batch. A guard
#: against one freak paragraph, not a working limit.
BATCH_TEXT_BUDGET = 60000

DENSE_BLOCK_GUIDE = (
    "A dense, information-rich summary of the block, intended as context for a "
    "language model in subsequent tasks, written in the same language as the "
    "source text. Compress it by leaving out function words and filler and by "
    "using fragments, lists and abbreviations -- never by running words "
    "together: words stay separated by spaces and spelled normally."
)


def answer_schema(block_ids):
    """
    The shape one batch comes back in.

    `block_id` travels in the answer rather than being inferred from the order,
    because a model that drops or reorders a block would otherwise have its
    answers written onto the wrong paragraphs -- silently, and in a column
    nobody re-reads. The ids are listed in the description so that the model is
    told exactly which ones it owes.
    """
    return {
        "results": {
            "type": "array",
            "description": (
                "One entry per block, with the block_id copied exactly as given. "
                "Every one of these ids must appear: "
                f"{', '.join(block_ids)}."
            ),
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "block_id": {
                        "type": "string",
                        "description": "The Block ID exactly as given in the material.",
                    },
                    "caption": {
                        "type": "string",
                        "description": "A caption for the block, in the language of the source text.",
                    },
                    "summary": {
                        "type": "string",
                        "description": "A brief summary of the block, in the language of the source text.",
                    },
                    "llm_summary": {"type": "string", "description": DENSE_BLOCK_GUIDE},
                },
                "required": ["block_id", "caption", "summary", "llm_summary"],
            },
        }
    }


def build_instruction(language):
    lang = language_name(language) or "the language of the source text"
    return (
        f"You are an assistant that summarizes book content and speaks {lang}. "
        "For each block of text, provide a caption, a brief summary, and a dense "
        "'llm summary'. The dense llm summary is a highly condensed, "
        "information-rich version intended as context for a language model in "
        "subsequent tasks. Compress it by leaving out function words and filler "
        "and by using fragments, lists and abbreviations, never by removing "
        "spaces: words stay separated and spelled normally, since running them "
        "together costs more tokens than it saves and makes word boundaries "
        "ambiguous. You will receive a rolling context which is the dense llm "
        "summary of previous blocks. Always return every block ID you were "
        "given.\n\n"
        f"IMPORTANT: The book is written in {lang}. Write all prose you produce "
        f"-- captions, summaries and descriptions -- in {lang}, including the "
        "dense llm summary, which is meant for later machine use and is carried "
        "over as the rolling context for the following blocks. Do not translate "
        "into English, do not mix languages, and do not switch language between "
        "blocks. Exceptions: quotes must be copied verbatim from the source "
        "text, proper names keep the form used in the text, and the JSON field "
        "names of the schema stay exactly as given."
    )


def build_prompt(blocks, rolling_context, language):
    lang = language_name(language) or "the language of the source text"
    blocks_text, used = [], 0
    for block in blocks:
        piece = f"Block ID: {block.path_id}\nContent:\n{block.content_text}\n\n---\n"
        if used + len(piece) > BATCH_TEXT_BUDGET and blocks_text:
            logger.warning(
                "summarize: batch truncated at %s blocks by the prompt budget.",
                len(blocks_text),
            )
            break
        blocks_text.append(piece)
        used += len(piece)
    return (
        f"Rolling Context from previous blocks:\n{rolling_context}\n\n"
        f"Please process the following blocks:\n{''.join(blocks_text)}"
        f"\n\nWrite every prose field in {lang}."
    )


def rolling_context_before(blocks, first_path_id):
    """
    The dense summary of the block before this batch, or "".

    Read from the record rather than carried in the job's JSON on purpose: a
    restart mid-section must continue with the same context the previous batch
    produced, and the digest is where that is durable. It is one query.
    """
    path_ids = [block.path_id for block in blocks]
    try:
        index = path_ids.index(first_path_id)
    except ValueError:
        return ""
    if index == 0:
        return ""

    previous = blocks[index - 1]
    digest = EssentialDigest.objects.filter(in_block=previous).first()
    return (digest.llm_summary or "") if digest else ""


def blocks_summarize_batch(section, batch, rolling_context="", force=False):
    """
    Summarise one batch of blocks. Returns `(dense_summary, None)` or
    `(None, message)`.

    The dense summary returned is the last written block's, for the next batch
    to carry -- `rolling_context` unchanged when nothing was written, which keeps
    a skipped or empty batch from breaking the chain.

    Blocks already flagged `digest` are dropped from the batch, and a batch that
    empties this way costs no call at all.
    """
    pending = manifests.filter_pending(
        ContentInfoRecord, batch, essential="digest", force=force
    )
    if not pending:
        logger.info(
            "summarize: all %s block(s) of this batch already have a digest; "
            "not asking.",
            len(batch),
        )
        return rolling_context, None
    if len(pending) != len(batch):
        logger.info(
            "summarize: skipping already-summarized block(s) %s",
            ", ".join(b.path_id for b in batch if b not in pending),
        )

    language = section.of_book.language
    try:
        answer = answering.answer_object(
            build_prompt(pending, rolling_context, language),
            build_instruction(language),
            answer_schema([block.path_id for block in pending]),
            name="block_summaries",
        )
    except answering.ProviderUnavailable:
        raise
    except answering.AnswerNotUnderstood as exc:
        return None, _record_batch_failure(
            pending, f"The batch answer could not be read: {exc}"
        )
    except Exception as exc:  # noqa: BLE001 - any provider failure is a message
        return None, _record_batch_failure(pending, f"Summarize call failed: {exc}")

    by_id = {
        str(result.get("block_id")): result
        for result in answer.get("results") or []
        if isinstance(result, dict)
    }

    last_dense = rolling_context
    for block in pending:
        result = by_id.get(block.path_id)
        if result is None:
            # Not a batch failure: the rest of the answer is good. This block
            # keeps no flag, so a later run asks about it again.
            logger.warning(
                "summarize: block %s is missing from the answer.", block.path_id
            )
            manifests.update_content_manifest(
                block,
                operation=OPERATION,
                errors=[f"Block ID {block.path_id} missing from the answer"],
            )
            continue
        last_dense = write_block_digest(section, block, result) or last_dense

    return last_dense, None


def _record_batch_failure(blocks, message):
    """
    Record one failed call against every block it was about.

    **The batch is consumed whether or not the call worked**, so without this the
    blocks would lose their digest with no trace at all -- and the task is
    deleted once it finishes, which makes the manifest log the only audit trail
    there is. No flag is set, so a later run picks these blocks up again.
    """
    for block in blocks:
        manifests.update_content_manifest(
            block,
            operation=OPERATION,
            notes={"batch_start": blocks[0].path_id},
            errors=[message],
        )
    logger.warning(
        "summarize: batch starting at %s failed: %s", blocks[0].path_id, message
    )
    return message


def write_block_digest(section, block, result):
    """
    Write one block's digest, and return its dense summary for the chain.

    A block digest has **no `own_*` values and no `absorbed_at`**: those belong
    to a section, which has a subtree to absorb. `theme` is the caption, because
    the column is not nullable and a paragraph has no theme distinct from what
    its caption already says -- the old server did the same and the value is
    read nowhere else.
    """
    digest, _created = EssentialDigest.objects.update_or_create(
        in_block=block,
        defaults={
            "in_book_mn": section.of_book.machine_name,
            "in_section": section,
            "in_section_pf": str(section.path_full),
            "in_block_pi": block.path_id,
            "caption": result.get("caption") or "",
            "theme": result.get("caption") or "",
            "prose_summary": result.get("summary") or "",
            "llm_summary": result.get("llm_summary") or "",
        },
    )
    manifests.update_content_manifest(
        block,
        essential="digest",
        operation=OPERATION,
        notes={"record_id": digest.pk},
    )
    return digest.llm_summary

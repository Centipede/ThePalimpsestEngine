"""
The rewrites a reader asks a model for: captions, dense restatements, and a
condensed context.

Three operations, and what they have in common is that **the material is the
reader's own**. Nothing here answers a question or fetches from the library: a
turn is rewritten shorter, or a conversation's context is rewritten denser, and
the original is never replaced -- `question`/`answer` and `context_full` stay
exactly as they were, with the rewrite stored beside them.

The prompts are the product. They are carried over from the old server almost
word for word, because the difference between "Free will _and_ neurol.
determinism... still compatibilism?" and "The user asks about the relationship
between free will and neurological determinism" is the whole of why the caption
is worth generating: one is readable in a folded turn and the other is not. Where
they are reworded it is noted.

They live here rather than in a view because they are the part worth reading,
testing and tuning, and a view should be about requests.
"""

from study.tools import answering

#: How a turn's two summaries differ, told to the model as a standing
#: instruction. A note is for the eye scanning a folded conversation; a summary
#: is for whoever -- reader or model -- needs to know what the turn was about
#: without reading it again.
QUESTION_INSTRUCTION = (
    "You are an assistant that summarizes user messages in two ways.\n"
    "1. 'question_note': A quick, telegram-style caption of the user's message. "
    "Use symbols (e.g. ->, &, +), markdown, and abbreviations. Aim for a "
    "one-liner. Avoid all fluff like 'the user says' or 'summarize'. "
    "Example: 'Free will _and_ neurol. determinism... still compatibilism?'. "
    "Do not answer the question. Do not resolve the question using the context. "
    "Do not list entities from the context unless they are explicitly present "
    "in the message itself. Summarize only what the user is asking. Use context "
    "only to clarify ambiguous references (like 'this', 'it') if absolutely "
    "required.\n"
    "2. 'question_summary': A dense, contextually resolved representation of the "
    "message. Incorporate relevant discussion history and article context to "
    "explain what the user is referring to."
)

ANSWER_INSTRUCTION = (
    "You are an assistant that summarizes assistant responses in two ways.\n"
    "1. 'answer_note': A quick, telegram-style caption of the assistant's "
    "response. Use symbols, markdown, and abbreviations. Aim for a one-liner. "
    "Avoid fluff like 'the assistant responds' or 'the response says'. "
    "Example: 'Yes. Not if free will is just an analytic property.'. "
    "Keep it standalone and avoid resolving references unless necessary for "
    "basic understanding.\n"
    "2. 'answer_summary': A dense, contextually resolved representation of the "
    "answer. Relate the answer to the user's previous question and the book's "
    "context."
)

CONDENSE_INSTRUCTION = (
    "Condense the provided text into a dense, high-information-density "
    "representation optimized for an AI assistant to answer future questions. "
    "Preserve all facts, entities, and relationships."
)

#: `ConversationTurn.question_note` and `answer_note` are 200 characters. A model
#: asked for a one-liner usually obeys, and "usually" is not a length.
NOTE_LENGTH = 200


def _context_of(conversation):
    """
    The material a rewrite is resolved against: the dense context if one has
    been written, the full one otherwise. **Dense first**, because that is what
    condensing it was for.
    """
    return conversation.context_dense or conversation.context_full or ""


def _dialogue_before(turn, include_own_question=False):
    """
    The conversation up to `turn`, as one line per exchange.

    Each turn is represented by its summary where it has one and by its full
    text where it does not, so a long conversation that has been summarised
    costs little to resolve the next caption against.

    Ordering is by `created_at` then `id`, which is the model's own `ordering`:
    two turns written in the same transaction can share a timestamp.
    """
    earlier = turn.of_conversation.turns.filter(created_at__lt=turn.created_at)
    parts = []
    for previous in earlier.order_by("created_at", "id"):
        asked = previous.question_summary or previous.question
        answered = previous.answer_summary or previous.answer
        parts.append(f"User: {asked}. Assistant: {answered}")
    if include_own_question:
        # Summarising an answer needs the question it answered, which is in this
        # turn rather than an earlier one.
        parts.append(f"User: {turn.question_summary or turn.question}")
    return ", ".join(parts)


def _prompt(purpose, context, dialogue, material, hint):
    parts = [
        f"Context for {purpose}:",
        f"From book: {context}",
        f"Previous dialogue: {dialogue}",
        "",
        material,
    ]
    if hint:
        # The reader's own note, where they have written one: "say it like
        # this". It goes last so it is the final thing read.
        parts.append(f"Here is a hint on how to represent this message: {hint}.")
    return "\n".join(parts)


def summarise_question(turn, *, hint=None, model=None):
    """
    A caption and a dense restatement of what the reader asked.

    Returns the two fields; it does not save them. `hint` is the reader's own
    note, which overrides the stored one when the request carries one -- an
    empty hint is no hint, and falls back to what is stored, as before.
    """
    prompt = _prompt(
        "resolving ambiguous references only",
        _context_of(turn.of_conversation),
        _dialogue_before(turn),
        f"Current user message to summarize, not answer:\n{turn.question}",
        hint or turn.question_note,
    )
    return answering.answer_fields(
        prompt,
        QUESTION_INSTRUCTION,
        ("question_note", "question_summary"),
        model=model,
        name="user_summaries",
    )


def summarise_answer(turn, *, hint=None, model=None):
    """A caption and a dense restatement of what the model answered."""
    prompt = _prompt(
        "resolving ambiguous references and providing depth",
        _context_of(turn.of_conversation),
        _dialogue_before(turn, include_own_question=True),
        f"Current assistant message to summarize:\n{turn.answer}",
        hint or turn.answer_note,
    )
    return answering.answer_fields(
        prompt,
        ANSWER_INSTRUCTION,
        ("answer_note", "answer_summary"),
        model=model,
        name="assistant_summaries",
    )


def condense(text, *, model=None):
    """
    A conversation's material, rewritten dense.

    The reader presses this when a conversation has grown long enough that
    resending the whole of its material every turn has become the slow part.
    What comes back goes in `context_dense`; `context_full` is never touched,
    and is what a second condensation would be made from again.
    """
    return answering.answer_question(CONDENSE_INSTRUCTION, text, model=model)

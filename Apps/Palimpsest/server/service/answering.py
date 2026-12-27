"""
Asking a language model something. The only module that holds a client.

**Moved out of `study/tools/` in December 2026, and that move was a decision.**
It began on the study side because the reader's dialogue was the first thing to
need it, but nothing in it was ever study-shaped: it composes no prompt and knows
about no model of ours. The library's generating half needs the same four ways to
ask, and `vault` may not import `study` -- so rather than a second client in
`vault` or an inverted dependency, the module moved **below both apps**, into
`service`, which both already import for settings and provider keys. §5 and §14 of
the migration document record this as the shared-module answer to the question
they left open; the alternative was a client-bearing package inside `vault`.

Both apps now import it as `from service import answering`. The arrow is
untouched: `vault` -> `service` and `study` -> `service`, and still never
`vault` -> `study`.

**One function per way of asking, named for what it does and not for who does
it.** `answer_question` takes a prompt, a question and a model name and returns
text. Inside it there is an OpenAI client; outside it nothing knows that, and no
view, serializer or URL in this backend names a vendor.

**The sore point, written down rather than solved:** there is no plan yet for how
a reader sets up their own provider. `service/providers.py` holds a key if the
container was given one and `manage.py env_report` proves it arrived, and that is
the whole of the story -- there is no account flow, no model catalogue, no way for
someone running this to choose. So this module does the one thing the old server
did, with OpenAI, and the shape of the gap is:

  * which provider is used is decided here, not by the caller and not by the
    reader;
  * the model name arrives from the request, because the reading UI has a
    dropdown -- narrowed now to the one model this is tested against. A real
    scheme, where the backend says which models it has keys and names for, is a
    separate decision and is not pretended at here;
  * `ProviderUnavailable` is raised when there is no key, and the endpoints turn
    it into the same 501 and the same sentence the routes answered before any of
    this existed. A fresh checkout behaves exactly as it did.

When the setup story is designed, what changes is the body of this module.

**Five ways to ask.** Three are the reading UI's: a question against material
(`answer_question`), a question with the conversation so far behind it
(`answer_dialogue`), and a rewrite that has to come back as named string fields
(`answer_fields`). Two arrived with the identity scan: `answer_object`, which is
`answer_fields` generalised to a whole JSON schema because a comparison has to
come back as a bool, a number, prose and a list of quotes; and `decide`, which is
the one place the Decisions API is called -- many cheap predicate questions
against one shared input, which is what makes triaging fifty candidates cost one
call.

Each returns plain Python -- text, a dict, or a list of answers -- and no caller
ever sees a provider object or a response envelope.

**Everything that comes back is scrubbed of NUL characters.** Postgres refuses
`\x00` in a text column, and a model that emits one would otherwise fail the
save rather than the call, several frames away from here with a `ValueError` that
names neither. The old project had a helper for this and every caller had to
remember it; doing it at the boundary is one place instead of twenty.
"""

import json

from service import providers

#: The provider this backend asks. One name, in one place.
PROVIDER = "openai"

#: The model used when a request names none. The reading UI sends one, so this
#: is the floor rather than the normal case.
DEFAULT_MODEL = "gpt-5.6-luna"

#: The model the Decisions API is asked. It supports one, which is why this is
#: a constant here rather than an argument with a default.
DECISIONS_MODEL = "gpt-6-luna"

#: Seconds to wait for an answer. Explicit, like every other outbound call in
#: this codebase: a reader waiting on a dialog deserves a failure rather than a
#: request that never returns, and a long answer over a whole chapter is slow
#: enough that the SDK's own default is the wrong shape of guess.
TIMEOUT_SECONDS = 120


class AnswerNotUnderstood(RuntimeError):
    """
    The provider answered, and not in the shape that was asked for.

    Only `answer_fields` raises it: a rewrite that must come back as named
    fields can fail in a way a free-text answer cannot. The endpoints turn it
    into 502 rather than 500 -- the request was fine, this backend is fine, and
    an upstream gave an answer that could not be used.
    """


class ProviderUnavailable(RuntimeError):
    """
    No key for the provider this backend would ask.

    Not an error in the request and not a bug: it is the ordinary state of a
    checkout that was never given a key. The endpoints answer 501 with a
    sentence a reader can act on, which is what the routes did before they had
    any implementation at all.
    """


def available():
    """Whether a question can be answered here at all. What a view asks first."""
    return providers.has(PROVIDER)


def _client():
    """
    The provider client, or `ProviderUnavailable`. The only place one is built.

    The SDK is imported here rather than at module scope: it is needed only when
    a key exists, and `manage.py check` on a checkout without one should not
    depend on the package being installed.
    """
    api_key = providers.key(PROVIDER)
    if api_key is None:
        raise ProviderUnavailable(
            f"No {providers.NAMES[PROVIDER]} key is configured in this container."
        )

    from openai import OpenAI

    return OpenAI(api_key=api_key, timeout=TIMEOUT_SECONDS)


def scrub(value):
    """
    Strip NUL characters out of anything a model gave back.

    Recursive over lists and dicts, because `answer_object` returns both. A NUL
    reaches Postgres as `ValueError: A string literal cannot contain NUL (0x00)
    characters` from inside a `save()`, which names neither the field nor the
    model and happens long after the call that caused it.
    """
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, list):
        return [scrub(item) for item in value]
    if isinstance(value, dict):
        return {key: scrub(item) for key, item in value.items()}
    return value


def _said(response):
    return scrub(response.choices[0].message.content or "")


def answer_question(prompt, question, model=None):
    """
    Answer `question` against `prompt`, and return the text of the answer.

    `prompt` is the whole of the context: the system instruction and the
    material, already composed by the caller. `question` is the reader's own
    words.
    """
    response = _client().chat.completions.create(
        model=model or DEFAULT_MODEL,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": question},
        ],
    )
    return _said(response)


def answer_dialogue(prompt, exchanges, question, model=None):
    """
    Answer `question` with the conversation so far behind it.

    `exchanges` is the turns in order, as `(question, answer)` pairs, and they
    are replayed as the alternating messages a provider expects. **The whole
    conversation is sent every time**, which is what the old server did and what
    makes a reply follow from what came before; it is also why condensing the
    context exists at all.

    Returns the answer **and the messages it was composed from**, because
    `Conversation.conversation_history` keeps exactly that. Those messages are
    roles and content and nothing else -- a generic transcript, not a provider's
    own object -- so storing them does not tie the row to whoever answered.
    """
    messages = [{"role": "system", "content": prompt}]
    for asked, answered in exchanges:
        messages.append({"role": "user", "content": asked})
        messages.append({"role": "assistant", "content": answered})
    messages.append({"role": "user", "content": question})

    response = _client().chat.completions.create(
        model=model or DEFAULT_MODEL, messages=messages
    )
    return _said(response), messages


def answer_object(prompt, instruction, properties, model=None, name="answer"):
    """
    Ask for an answer shaped like `properties`, and return it as a dict.

    `properties` is a JSON-schema properties map -- `{"same": {"type":
    "boolean"}, ...}` -- and every key in it is required and nothing else is
    allowed, which is enforced by the provider rather than hoped for. A reply
    that still cannot be read as that object raises `AnswerNotUnderstood`.

    `instruction` is the standing instruction (what kind of answer this is) and
    `prompt` is this particular material. They arrive in that order and are sent
    the other way round, because the standing instruction belongs in the system
    message and the material in the user's.
    """
    response = _client().chat.completions.create(
        model=model or DEFAULT_MODEL,
        messages=[
            {"role": "system", "content": instruction},
            {"role": "user", "content": prompt},
        ],
        response_format={
            "type": "json_schema",
            "json_schema": {
                "name": name,
                "strict": True,
                "schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": dict(properties),
                    "required": list(properties),
                },
            },
        },
    )

    said = _said(response)
    try:
        answer = json.loads(said)
    except ValueError as exc:
        raise AnswerNotUnderstood(f"The answer was not JSON: {said[:200]}") from exc
    if not isinstance(answer, dict) or any(key not in answer for key in properties):
        raise AnswerNotUnderstood(
            f"The answer did not carry {', '.join(properties)}: {said[:200]}"
        )
    return {key: scrub(answer[key]) for key in properties}


def answer_fields(prompt, instruction, fields, model=None, name="fields"):
    """
    Ask for a rewrite that comes back as named **string** fields.

    The common case of `answer_object`, and the only one the reading UI needs:
    every field is prose. Kept as its own name because "ask for these fields" is
    what the summary writers mean, and spelling `{"type": "string"}` three times
    at each call site would say nothing extra.
    """
    return answer_object(
        prompt,
        instruction,
        {key: {"type": "string"} for key in fields},
        model=model,
        name=name,
    )


def decide(subject, questions, model=None, cache_key=None):
    """
    Ask many cheap yes/no questions against one shared input. The Decisions API.

    `subject` is the material every question is about -- a dossier, say -- and
    `questions` is a list of `{"name": ..., "instructions": ...}`, each of which
    becomes a `predicate`. The point is the asymmetry: the subject travels once
    and is prompt-cached across calls, while each question costs almost nothing,
    so fifty candidates can be triaged in one call and each still comes back with
    its own probability rather than as a line in a list the model had to write.

    Returns `{name: probability}` for the questions that were answered and a list
    of the names that were not. **A refusal is not a low score.** A question can
    come back refused while its siblings succeed, and a question the response
    never mentions is undecided too -- both are returned as unanswered so the
    caller can ask again rather than record a rejection nobody made.

    `cache_key` is passed to the provider as its prompt-cache key. Pass something
    stable per subject -- the identity's primary key, not the batch's.
    """
    client = _client()
    if not hasattr(client, "decisions"):
        # Not a crash: an older SDK in the image. The caller's contract is that
        # nothing was consumed, so the slice is deferred and resumes by itself
        # once the image is rebuilt.
        raise ProviderUnavailable(
            "This openai package has no Decisions API; openai>=3.26.0 is "
            "needed. Rebuild the image and this resumes by itself."
        )

    asked = {
        question["name"]: question
        for question in questions
        if question.get("name")
    }
    if not asked:
        return {}, []

    response = client.decisions.create(
        model=model or DECISIONS_MODEL,
        input=subject,
        questions=[
            {
                "type": "predicate",
                "name": name,
                "instructions": question["instructions"],
            }
            for name, question in asked.items()
        ],
        **({"prompt_cache_key": cache_key} if cache_key else {}),
    )

    decided, unanswered = {}, []
    for answer in getattr(response, "answers", None) or []:
        name = getattr(answer, "name", None)
        if name not in asked:
            continue
        # Check the type before reading a result: a refusal carries no
        # probability at all, and reading one off it would be a zero.
        if getattr(answer, "type", None) != "predicate":
            unanswered.append(name)
            continue
        probability = getattr(answer, "probability", None)
        if probability is None:
            unanswered.append(name)
            continue
        decided[name] = float(probability)

    unanswered.extend(name for name in asked if name not in decided and name not in unanswered)
    return decided, unanswered

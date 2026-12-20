"""
Asking a language model a question about material from the library.

**One function, named for what it does and not for who does it.**
`answer_question` takes a prompt, a question and a model name and returns text.
Inside it there is an OpenAI client; outside it nothing knows that, and no view,
serializer or URL in this backend names a vendor.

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

**Three ways to ask, because the reading UI asks in three ways:** a question
against material (`answer_question`), a question with the conversation so far
behind it (`answer_dialogue`), and a rewrite that has to come back as named
fields (`answer_fields`). Each returns plain Python -- text or a dict -- and no
caller ever sees a provider object or a response envelope.
"""

import json

from service import providers

#: The provider this backend asks. One name, in one place.
PROVIDER = "openai"

#: The model used when a request names none. The reading UI sends one, so this
#: is the floor rather than the normal case.
DEFAULT_MODEL = "gpt-5.6-luna"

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


def _said(response):
    return response.choices[0].message.content or ""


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


def answer_fields(prompt, instruction, fields, model=None, name="fields"):
    """
    Ask for a rewrite that comes back as named string fields, and return a dict.

    `fields` is the keys wanted; every one is required and nothing else is
    allowed, which is enforced by the provider rather than hoped for -- the
    request carries a JSON schema. A reply that still cannot be read as that
    object raises `AnswerNotUnderstood`.

    `instruction` is the standing instruction (what kind of rewrite this is) and
    `prompt` is this particular material. They arrive in that order and are sent
    the other way round, because the standing instruction belongs in the system
    message and the material in the reader's.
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
                    "properties": {key: {"type": "string"} for key in fields},
                    "required": list(fields),
                },
            },
        },
    )

    said = _said(response)
    try:
        answer = json.loads(said)
    except ValueError as exc:
        raise AnswerNotUnderstood(f"The answer was not JSON: {said[:200]}") from exc
    if not isinstance(answer, dict) or any(key not in answer for key in fields):
        raise AnswerNotUnderstood(
            f"The answer did not carry {', '.join(fields)}: {said[:200]}"
        )
    return {key: answer[key] for key in fields}

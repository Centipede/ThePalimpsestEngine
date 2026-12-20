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

When the setup story is designed, what changes is the body of one function.
"""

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


def answer_question(prompt, question, model=None):
    """
    Answer `question` against `prompt`, and return the text of the answer.

    `prompt` is the whole of the context: the system instruction and the
    material, already composed by the caller. `question` is the reader's own
    words. Returning plain text, with no provider object and no response
    envelope, is what keeps the choice of provider inside this module.
    """
    api_key = providers.key(PROVIDER)
    if api_key is None:
        raise ProviderUnavailable(
            f"No {providers.NAMES[PROVIDER]} key is configured in this container."
        )

    # Imported here rather than at module scope: the package is only needed when
    # a key exists, and `manage.py check` on a checkout without one should not
    # depend on it being installed.
    from openai import OpenAI

    client = OpenAI(api_key=api_key, timeout=TIMEOUT_SECONDS)
    response = client.chat.completions.create(
        model=model or DEFAULT_MODEL,
        messages=[
            {"role": "system", "content": prompt},
            {"role": "user", "content": question},
        ],
    )
    return response.choices[0].message.content or ""

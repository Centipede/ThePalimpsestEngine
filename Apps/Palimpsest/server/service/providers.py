"""
Which model providers this container has a key for.

One module, so that no view, serializer or tool reads a key out of the
environment on its own. Two things follow from that, and both are the point:

  * a key is never logged or serialized by accident, because the only thing
    anything outside this module can ask for is whether one is *present*;
  * when a provider's key moves -- a different variable, a secrets manager, a
    file mounted by the orchestrator -- it moves here and nowhere else.

Absent is normal. This repository runs with no keys at all, and every endpoint
that needs one refuses with 501 and a reason. So nothing here raises, and
nothing here has a default that happens to work.
"""

from django.conf import settings

#: Keys this backend knows about, and what to call them to a person.
NAMES = {
    "anthropic": "Anthropic",
    "openai": "OpenAI",
}


def key(provider):
    """
    The key for `provider`, or None. The only reader of the setting.

    Strips, and treats whitespace as absent. settings.py strips too, which makes
    this look redundant -- it is not. A guarantee this module states is a
    guarantee this module has to keep, and "configured, with a key of three
    spaces" is the single worst answer it could give: it would send a request
    with a blank credential and report a provider as working.
    """
    value = settings.PALIMPSEST_PROVIDER_KEYS.get(provider)
    if value is None:
        return None
    return value.strip() or None


def has(provider):
    """Whether `provider` is configured. What a view should ask."""
    return key(provider) is not None


def configured():
    """Every configured provider, in the order NAMES declares them."""
    return [provider for provider in NAMES if has(provider)]


def masked(provider):
    """
    The key as it may be shown to a person: its last four characters.

    Enough to tell two keys apart when one of them is the wrong one, which is
    the actual question someone asks of a report like this. Never enough to use.
    """
    value = key(provider)
    if value is None:
        return None
    return f"...{value[-4:]}" if len(value) > 4 else "...(too short to mask)"

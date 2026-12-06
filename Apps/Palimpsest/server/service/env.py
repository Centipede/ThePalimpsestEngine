"""
Strict readers for the container environment.

Two bugs in the previous backend's settings are the reason this module exists:

    DEBUG = not not os.environ.get("DEBUG", False)

which is truthy for DEBUG=0 -- so debug mode could never be turned off by the
obvious means -- and a python-dotenv load with override=True, which let a .env
file on disk silently beat the values docker compose had passed in.

So: nothing in this project loads a dotenv file. Docker compose is the only
source of container environment, and every reader below is explicit about what
it does with a missing or malformed value.
"""

import os

TRUE_VALUES = frozenset({"1", "true", "yes", "on"})
FALSE_VALUES = frozenset({"0", "false", "no", "off", ""})


class ImproperEnvironment(Exception):
    """Raised at import time, so a misconfigured container fails to boot."""


def text(name, default=None):
    value = os.environ.get(name)
    return default if value is None else value


def required(name):
    value = os.environ.get(name)
    if not value:
        raise ImproperEnvironment(
            f"{name} is not set. It has no default: see docker/env/django.env.example."
        )
    return value


def flag(name, default=False):
    """
    A boolean that only accepts values a human would recognise as one.

    Anything else raises rather than quietly picking a side, which is the whole
    point: '0' must mean false.
    """
    raw = os.environ.get(name)
    if raw is None:
        return default

    lowered = raw.strip().lower()
    if lowered in TRUE_VALUES:
        return True
    if lowered in FALSE_VALUES:
        return False

    raise ImproperEnvironment(
        f"{name}={raw!r} is not a boolean. Use one of: "
        f"{', '.join(sorted(TRUE_VALUES | {'0', 'false', 'no', 'off'}))}."
    )


def number(name, default):
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ImproperEnvironment(f"{name}={raw!r} is not an integer.") from exc


def comma_list(name, default=()):
    """Comma-separated values, blanks dropped. Used for hosts and origins."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return list(default)
    return [item.strip() for item in raw.split(",") if item.strip()]

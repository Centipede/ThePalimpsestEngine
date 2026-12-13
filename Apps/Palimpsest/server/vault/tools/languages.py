"""
Language codes: to a display name, and to a Postgres full-text configuration.

**This project uses `dk` for Danish, which is not a valid ISO code.** It is `da`.
That is wrong and it is in the data, so it is handled rather than corrected: the
books carry it, the search blocks carry it, and renaming it is a phase-C job like
every other data change.

The old version of this reached for `langcodes` when a code was not in its table,
which was the trap. `langcodes` parses `dk` **without raising** -- it resolves to
something else entirely -- so the fallback silently produced a wrong answer for
the one code this project most needed to get right. The table below covers every
language in the library and a few more, and an unknown code comes back as itself
rather than as a guess. That is the whole reason `langcodes` is not a dependency.
"""

# 'dk' and 'da' both map to Danish on purpose. See the module docstring.
LANGUAGE_NAMES = {
    "en": "English",
    "da": "Danish",
    "dk": "Danish",
    "de": "German",
    "fr": "French",
    "ru": "Russian",
    "it": "Italian",
    "es": "Spanish",
    "nl": "Dutch",
    "pl": "Polish",
    "sv": "Swedish",
}

# Postgres ships a text-search configuration per language, and `to_tsvector`
# needs its name. Only the two the library actually holds are mapped: a wrong
# configuration stems with the wrong rules and quietly degrades every search,
# whereas None is handled by the caller.
POSTGRES_FTS_CONFIGS = {
    "en": "english",
    "da": "danish",
    "dk": "danish",
}


def language_name(code):
    """
    A human-readable name for a language code, or the code itself.

    Returns the code unchanged when it is not known, rather than guessing. An
    unfamiliar code in a book's metadata should look unfamiliar.
    """
    if not code:
        return ""
    return LANGUAGE_NAMES.get(code.strip().lower(), code)


#: What an unrecognised language is searched with. See postgres_fts_config.
UNSTEMMED = "simple"


def postgres_fts_config(code):
    """
    The Postgres text-search configuration for a language.

    An unknown code gets **'simple'**, which lowercases and splits and nothing
    else. That is a worse search than a stemmed one and a far better one than
    stemming Danish text with English rules.

    'simple' rather than the old None, which is the same mistake one level down:
    `SearchQuery(config=None)` does not mean "do not stem", it means "use
    Postgres's `default_text_search_config`" -- English on every installation
    anyone has configured. Returning the configuration explicitly is the only
    way the caller gets what this docstring promises.
    """
    if not code:
        return UNSTEMMED
    return POSTGRES_FTS_CONFIGS.get(code.strip().lower(), UNSTEMMED)

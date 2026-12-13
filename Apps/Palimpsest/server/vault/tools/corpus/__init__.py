"""
The corpus query evaluator: a small operator graph over the library.

A query is a tree of operators. `/search/corpus/` builds exactly one shape of
it, and that shape is the whole of what this package is exercised by:

    picking -> conversion(descendants -> section) -> representation(querysets)
            -> search_postgres_fts(-> content)

`types.py` is the vocabulary, as pydantic models, so a corpus arriving as JSON
is validated before anything touches the database. `operators.py` evaluates a
node. `search.py` is the Postgres full-text half.

**Two of the three search operators are not here.** `search_fuzzy_search` wants
textdistance and `search_semantic_vector` wants an embedding model, and neither
is in this backend -- so each raises a clear "not migrated" rather than
returning an empty result that would read as "nothing found". The full-text
operator needs nothing but Postgres, which is why it works.

The study object kinds -- `qa`, `conversation`, `conversation_turn`, `article` --
stay in the type vocabulary and **pass through untouched**, exactly as the
picking operator already treated them. Their id lists survive a round trip; they
simply never resolve to a queryset, because those models are not in this
backend. See `operators.STUDY_KINDS`.
"""

"""
The library's pure logic, lifted out of the views.

**One rule governs this package: nothing under `vault/tools/` imports langchain,
openai, spacy, nltk, textdistance or any other model client.** Everything here
runs against Postgres, which is what makes it testable, fast, and portable into
whatever eventually replaces the worker.

**Two modules are exempt, by name: `wikidata.py` and `wikipedia.py`**, which
hold every outbound request in this package. They are here because they are pure
in the way that matters -- no model, no prompt, one documented API each -- and
keeping them here is what makes "the network lives in two named files" a thing
you can check. Neither imports a model client.

The rule exists because the old project's tool modules mixed the two halves in
one file. `tools_section_pyramid.py` held both the itinerary planner, which is
arithmetic over a tree, and the step that calls an LLM to write a summary -- so
the status endpoint, which makes no model call at all, could not be imported
without pulling in langchain. The split is by that boundary and no other, and it
is checkable in one command:

    grep -rE 'langchain|openai|spacy|nltk|textdistance' server/vault/tools/
    grep -rln 'import requests' server/vault/tools/   # wikidata.py, wikipedia.py

**The generating half has arrived, and it is `generating/`** -- a sub-package
beside the pure ones, named for which half it is, as this docstring predicted in
November. The rule above survives it intact, because nothing in there imports a
vendor either: every model call in this backend goes through
`service/answering.py`, which is the one module that knows what an SDK is.

That module began as `study/tools/answering.py`, and asking a reader's question
was the first thing it did. The library's identity matching asks the same
questions of the same provider, and `vault` may not import `study`, so in
December 2026 it moved below both apps rather than being copied into one --
section 5 of the migration document had left exactly this open.

`wikipedia.py` is the second outbound destination in this package, beside
`wikidata.py`: the article behind an identity's `wikipedia_url`, fetched as
plain text for its dossier. The same exemption and the same reason -- an
identifier resolves to a document somewhere else or it resolves to nothing.

**No re-exporting from this file.** Callers import the module they mean --
`from vault.tools import manifests`, `from vault.tools.curation import
merge_contexts` -- which keeps the dependency graph readable and is the old
project's style for the same reason.
"""

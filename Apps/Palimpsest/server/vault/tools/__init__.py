"""
The library's pure logic, lifted out of the views.

**One rule governs this package: nothing under `vault/tools/` imports langchain,
openai, spacy, nltk, textdistance or any other model client.** Everything here
runs against Postgres, which is what makes it testable, fast, and portable into
whatever eventually replaces the worker.

**One module is exempt, by name: `wikidata.py`**, which holds the only two
outbound requests in this codebase. It is in this package because it is pure in
the way that matters -- no model, no prompt, one documented API -- and keeping it
here is what makes "the network lives in exactly one file" a thing you can
check. It never imports a model client either.

The rule exists because the old project's tool modules mixed the two halves in
one file. `tools_section_pyramid.py` held both the itinerary planner, which is
arithmetic over a tree, and the step that calls an LLM to write a summary -- so
the status endpoint, which makes no model call at all, could not be imported
without pulling in langchain. The split is by that boundary and no other, and it
is checkable in one command:

    grep -rE 'langchain|openai|spacy|nltk|textdistance' server/vault/tools/
    grep -rln 'import requests' server/vault/tools/     # wikidata.py, alone

The generation half is not here yet and may never be in this process. When it
arrives it belongs in this same package, beside its pure counterpart, under a
name that says which half it is.

**The first model call in this backend did not land here**, and that is not a
breach of the rule. `study/tools/answering.py` asks a language model a reader's
question about material from the library; it is study-side work, it imports no
vault tool, and the grep above still comes back with nothing but this docstring.
What this package gained for it is `corpus/materialise.py`, which prepares the
material and calls nothing -- the pure counterpart, arriving first.

**No re-exporting from this file.** Callers import the module they mean --
`from vault.tools import manifests`, `from vault.tools.curation import
merge_contexts` -- which keeps the dependency graph readable and is the old
project's style for the same reason.
"""

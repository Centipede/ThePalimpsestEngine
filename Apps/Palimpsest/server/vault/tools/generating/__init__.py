"""
The half of the library's tools that asks a language model.

`vault/tools/` states one rule: nothing in it imports a model client. This
package is where the generating half lives **beside its pure counterpart**, which
is what that module's docstring predicted when it said the generation half "may
never be in this process" but would, if it arrived, belong in the same package
"under a name that says which half it is". This is that name.

The rule is not bent, and the one-command check still comes back clean:

    grep -rE 'langchain|openai|spacy|nltk|textdistance' server/vault/tools/

Nothing here imports a vendor. Every model call in the whole of `vault` goes
through `service.answering`, which is the only module in this backend that builds
a client, and which imports its SDK inside the function that needs it -- so
importing any tool in this package, pure or generating, still pulls in no SDK and
`manage.py check` on a keyless checkout still needs none installed.

What that leaves as the honest boundary, and it is worth stating plainly: a
module in `vault/tools/` runs against Postgres and returns the same answer every
time. A module in `vault/tools/generating/` costs money, needs a key, can fail
because somebody else's service is down, and may answer differently twice. Those
are different enough to be worth a directory.

**Pairs, deliberately.** `scanning.py` narrows the field of candidates with a
queryset; `generating/identity.py` is what then asks about them. `pyramid.py`
plans an itinerary over a tree and makes no call, which is what lets the status
endpoint be safe to open; the step it plans is generating work. Each pair is one
feature split at the point where the money starts.
"""

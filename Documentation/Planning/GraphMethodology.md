# Graph Methodology — operators, typed data, and evaluation

**Status: partly implemented, partly roadmap. December 2026.**

This document describes the node-based operator system Palimpsest uses to express
machine-processed queries over the corpus, and the material those queries prepare for further
processing. It records both **what the code does today** and **where the idea is going**, and it
says which is which at every point.

It is written to stand on its own. The concept was first sketched in the test project, which is
now frozen as a reference; nothing here depends on reading that project's notes.

`Documentation/Planning/Search.md` predates this idea. Its vocabulary — *scope*,
*filtering/selection*, *materialisation* — describes the same thing in earlier words: a scope is
the data on a wire, a selection is an operator's parameters, a materialisation is an operator
being evaluated. Read the two together; where they disagree, this document is the later word.

---

## 1. What this is for, and what it is not for

**Graphs are for machine-processed queries.** Deciding what part of the corpus a question should
be answered from, searching inside that part, and preparing the result as material for an LLM
conversation — that is the territory. The flexibility is bought for a reason: search is not a
linear process, different questions want different approaches, and the useful sequence of
operations cannot be fixed in advance.

**Graphs are not a house style for the backend.** The continuation-summary pyramid walk, curation,
manifests, decisions, the WikiData toolbox — these are ordinary code and should stay ordinary
code. A graph earns its keep where a *user or an agent* composes the process, or where a process
genuinely needs branching, fan-in and fan-out. Elsewhere it is ceremony.

When a new retrieval or search feature comes up, the question "should this be a graph?" is worth
asking out loud, and worth asking **the developer** rather than answering alone.

---

## 2. Where the idea comes from

The model is the node graph of a compositing or procedural-geometry application — Nuke, Houdini.
It is not a metaphor borrowed for the documentation; it is the design, and the vocabulary is
meant literally:

- A **graph** is a construction of operators evaluated by a machine.
- **Typed data travels between operators** along the connections.
- An operator knows its inputs, its outputs and its parameters. It does not know its neighbours.
- The graph is **an executable description of a process**, not a picture of a query.

Someone who has built a Nuke script already knows how this is supposed to feel: nodes are small
and dumb, the interesting part is the composition, and the type of what flows on a wire is what
makes a connection legal or illegal.

---

## 3. The intent

This section is the design direction. Most of it is not implemented yet; section 5 says exactly
how far the code has come.

### 3.1 Operators and data are separate concepts

The graph has two fundamentally different components.

**Operators** describe operations to perform. An operator has defined inputs, outputs and
parameters. Its parameters express what the user wants done; its implementation decides how that
is accomplished. **Data** describes the information flowing between operations.

Data types are the contracts between operators. An operator must declare what it accepts and what
it produces. This separation is what buys flexibility without losing discipline: new operators can
be introduced without touching the data model, as long as they respect the contracts.

### 3.2 Constructing a graph is selection and composition

Whoever builds a graph does not need to know how any operator is implemented. They do need to
know what each operator *means*:

- what the available data types represent,
- what an individual operator does,
- which input and output types are compatible,
- what the parameters change,
- how operations combine to reach the intended result.

The UI's job is to make those contracts discoverable. An operator should say what it accepts, what
it produces, and what its parameters mean, at the point where someone is wiring it up.

**The graph should not depend on whether its author is a human or an agent.** An agent may carry
more of the responsibility for choosing and composing operations, but it works inside the same
contracts, and produces the same kind of object.

### 3.3 Evaluation is a separate concern

Constructing a graph describes an intended process. Evaluation runs it. During evaluation, data
flows according to the connections and the operator definitions, and the declared contracts are
respected:

- operators receive data of the kinds they expect,
- operators produce data of the kinds they declare,
- independent branches may be evaluated independently where dependencies permit,
- several branches may converge through operators designed to combine their inputs,
- a result may be distributed into separate branches for further processing.

**The graph structure does not prescribe one execution sequence.** It describes dependencies and
data flow; the evaluator determines a valid order.

### 3.4 Native objects and materialised representations

Palimpsest has native objects: authors, books, sections, segments, content blocks, info records,
findings, questions and answers, conversations. The graph can carry these in more than one
representation — explicit database ids, or Django querysets — and the two have different
properties and different uses.

Some operations need something else entirely: a **textual or structured representation of the
underlying material**. A collection of sections can be materialised into snippets carrying section
paths, titles, summaries and whatever else is relevant. This is what makes it possible to use
search engines and external AI services without requiring them to understand Palimpsest's internal
model.

The representation is not necessarily plain text. It may carry structured fields, identifiers,
descriptive text, image descriptions. JSON is a possible transport, not a defining characteristic.

### 3.5 Provenance and reconstruction

**A materialised snippet must retain enough information to identify the object it came from.**

This matters most when material goes to an external service. The service may return only part of
what it was given, reordered, rewritten or summarised. Palimpsest must still be able to associate
what comes back with the rows it started from.

Encoding and decoding are therefore **domain-aware operations, not generic conversions**. An
encoder knows how to represent one kind of Palimpsest object; the matching decoder knows how to
read the returned material and recover native identities. This also lets several kinds of material
coexist in one package.

### 3.6 Aggregation and distribution

Because material is stamped with its origin, independent branches can be combined and taken apart
again. The pattern:

1. one branch identifies relevant entities,
2. another identifies sections,
3. a third identifies conversations,
4. each materialises its results into stamped snippets,
5. the snippets are combined into a single package,
6. an AI operation selects from the package according to a question,
7. the result is distributed back into type-specific branches,
8. each branch reconstructs its native object identities.

The lists that come out can then be combined or processed further. This supports both **fan-in**
(combining independent streams) and **fan-out** (splitting a combined result), and it avoids
requiring every downstream operation to understand every object type.

### 3.7 Growing the system

New operators may introduce new ways of selecting, searching, materialising, interpreting and
combining. New data representations may be introduced where they earn their place.

**There is no requirement that every operation be a generic conversion between arbitrary types.**
Operations should have explicit semantics and well-defined contracts; where source and target need
different rules, a dedicated operator is better than a general one with a mode switch.

The objective is not to anticipate every possible search process. It is to provide a disciplined
set of building blocks from which more sophisticated processes can be built.

> The graph describes what should happen; the operators define what each operation means;
> evaluation makes it happen.

---

## 4. Where the code stands today

The implementation lives in `Apps/Palimpsest/server/vault/tools/corpus/`:

- `types.py` — the vocabulary as pydantic models. `OperatorNodeAdapter.validate_python` is the
  only door in; a corpus arriving as JSON is validated before anything touches the database.
- `operators.py` — evaluation. One function per `op_kind`, dispatched through `HANDLERS`.
- `search.py` — the search-specific evaluation (Postgres full-text).

New general operator logic belongs in `operators.py`, new retrieval-oriented search evaluation in
`search.py`. The frontend's half of the vocabulary is `Apps/Palimpsest-Web/src/types/corpusquery.ts`,
with the editor in `src/components/corpus/`.

**An operator is a function `DataNode -> DataNode`.** It is read-only: evaluating a graph never
writes to the database. `evaluate(node, input_data)` dispatches on `op_kind` and returns the
result; nothing else is shared between operators.

**Two data representations travel today**, both named in `DataKind`:

- `EntityListsData` — per-kind lists of ids. Serialisable, cheap to union and intersect, and what
  a picking operator produces.
- `QuerysetsData` — per-kind Django querysets. Lazy, and what a search needs as its scope.

`RepresentationOperator` converts between them. **On `QuerysetsData`, `None` and an empty queryset
are different answers**: `None` means "no scope of this kind was given", an empty queryset means
"a scope of this kind, and it is empty". The search operators branch on exactly that difference,
so a conversion that collapses the two silently changes what a search means.

The operator kinds that exist: `picking`, `conversion`, `representation`, `sequence`, `union`,
`intersection`, and three search kinds. `search_fuzzy_search` and `search_semantic_vector`
validate but refuse at evaluation — see section 7.

---

## 5. Today it is a tree; the intent is a graph

The distance between section 3 and section 4, stated plainly so neither is mistaken for the other:

- **It is a tree, not a DAG.** `sequence` chains its children; `union` and `intersection` fan their
  children out from the same input and merge the results. There is no node identity, no way to
  reference one node's output from two places, and no shared evaluation of a common subgraph.
  Fan-out in the sense of 3.6 — distributing a package into type-specific branches — does not
  exist.
- **Nothing is materialised.** There are no snippets, no stamping, no encode or decode operators,
  and so no provenance to reconstruct. Everything on a wire today is ids or querysets.
- **Nothing checks types between operators.** Operators declare `input_types` and `output_type`,
  but evaluation does not verify that what arrived matches what was declared; a mismatch surfaces
  as a `ValueError` from inside an operator, or not at all.
- **Evaluation order is the structural order.** There is no scheduler deciding a valid order from
  dependencies, because a tree has only one.
- **The engine does not complete a graph.** See section 7.

None of this is a defect to fix in a hurry. It is the honest shape of a system that currently
serves one screen — corpus search — and the list is here so that the next step is chosen
deliberately rather than discovered.

---

## 6. One vocabulary, two files

`vault/tools/corpus/types.py` and `Palimpsest-Web/src/types/corpusquery.ts` are two statements of
the same vocabulary. **A kind added, removed or renamed in one is a change in both.**

They have already drifted. As of this writing the frontend declares an `ObjectKind` of `topic`
that the backend does not know, and is missing `segment`, `section_inforecord`,
`segment_inforecord`, `content_inforecord`, `conversation_turn` and `article`. A corpus naming any
of those is valid on one side of the wire and not the other.

The test project is frozen. It is a reference to migrate from, not a third copy to keep in step,
and it should not be edited to match anything here.

---

## 7. Standing rules

**Refuse rather than return nothing.** An operator that is valid, understood and unavailable
raises `NotMigrated`, and the view answers 501 with the reason. An empty result is a claim about
the library — "the corpus contains no match" — and making that claim when the truth is "this
backend cannot run that operator" is a lie the reader has no way to detect. The two unmigrated
search kinds work this way, and anything migrated later should too.

**A missing scope is not the whole library.** The search endpoint answers `{"hits": []}` for an
absent corpus on purpose: searching everything because the reader selected nothing is the one
answer they did not ask for.

**The engine may complete a graph.** Where a graph omits a required intermediate step, the system
is allowed to insert it — conversion and representation are the two that qualify — rather than
rejecting the graph. This is *intended* and currently inconsistent: `merge_querysets` inserts a
representation step silently, while `eval_conversion` refuses and tells the caller to add one.
Picking one behaviour is a known piece of outstanding work.

**Internal code may build small graphs.** An endpoint assembling a graph from request parameters
and handing it to the evaluator is the intended direction, and `vault/views/search.py` is the
worked example: picking, conversion, representation, search, as four steps of a sequence. Where
code calls an `eval_*` function directly — as `section_queryset_from` does — it is a shortcut, and
worth a comment saying so.

**Ask before routing around it.** When new corpus retrieval or search functionality is designed,
raise the question of whether it should be a graph, and let the developer decide.

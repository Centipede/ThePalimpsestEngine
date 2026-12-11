# Dossier: Library Servers, Study Servers, and the Road Out of the Test Project

**Written:** 2026-11-27 · **For:** a design discussion with an agent that cannot read the
test-project or AetherGraph source. **Status:** evidence + analysis, not decisions.

This document exists because the agent discussing the future of this ecosystem can see only
`ThePalimpsestEngine`. The two other bodies of code that matter are:

| Repo | Path (local, not public) | What it is |
|---|---|---|
| Palimpsest (this repo) | `/home/rene/Work/FOSS/ThePalimpsestEngine` | Vue 3 study frontend, public. No backend code. |
| AetherGraph | `/home/rene/Work/FOSS/TheAethergraphEngine` | Rust/Axum + Vue, public. Scan ingestion, hOCR repair, structure rebuilding. |
| BA / "Book Attic" (the test server) | *(private, outside this repo)* | Django 5 + PostgreSQL + Celery, private. The live backend everything runs against. |

Every file reference below is to one of those three trees. Line numbers are from 2026-11-27.

---

## 0. The thesis in one page

The test server (BA) is one Django project with four apps that were never meant to be one
system:

- `testbooks` — the library: books, pages, typography, logical structure, AI-derived
  metadata, facets, findings. ~1650 lines of models, 62 migrations.
- `teststudy` — the student: notes, annotations, conversations, Q&A, quizzes, agents.
- `testscanningroom` — scanning and hOCR work. **Being replaced by AetherGraph.**
- `testlighttable` — domain verticals (Hebrew/Strongs, Kabbalah charts, German newspapers).
  A study-side experiment, not core.

The good news that this dossier mostly delivers: **the library/study split is already
half-built in the test server, by accident.** Every study-side row carries both a hard
foreign key into the library *and* a denormalised text coordinate:

```python
# teststudy/models.py:54 (StudyNoteRef) — and the same block in ConversationRef,
# QuestionAnswerRef, BackgroundQueryJob, PenAnnotation
in_book       = FK(testbooks.Book,      null=True)   # hard link
in_book_mn    = CharField(...)                       # 'Book machine name'
on_page       = FK(testbooks.Page,      null=True)
in_section    = FK(testbooks.LSSection, null=True)
in_section_pf = CharField(...)                       # 'Section full path'
in_block      = FK(testbooks.LSContent, null=True)
in_block_pi   = CharField(...)                       # 'Content block path id'
```

And there is already a repair tool that rebuilds the FKs *from* the text coordinates after a
structure rebuild: `teststudy/management/commands/repair_study_links.py` ("Phase 1: Capture
soft references to books, sections, blocks …", then re-resolves rows whose FKs went NULL).

So the architectural move is not an invention, it is a promotion:

> **Make the soft text coordinate authoritative and the foreign key an optional local
> cache.** Add a server/library component to that coordinate. Everything else —
> federation, re-scan survival, restructure survival — follows from that one change.

The two "miserable problems" (page names, flows) are both *also* identifier problems, which
is why they belong in the same conversation.

---

## 1. What sits on each side of the library/study line

### 1.1 The census

"Writer" = who creates/updates rows today. "Side" = where the row should live after the split.

| Entity | Module | Writer today | Side | Notes |
|---|---|---|---|---|
| `Topic` (ltree tree) | testbooks:186 | staff | **library** | Library classification. See 1.3 — topics will *not* agree across libraries. |
| `Author` | testbooks:202 | staff | **library** | `abbrev` unique per DB (20 chars). |
| `Book` | testbooks:217 | staff | **library** | `machine_name` unique; `abbrev` unique. `by_authors` M2M is current, `by_author`/`by_author1..3` legacy. |
| `Page` | testbooks:271 | staff / ingest | **library** | Three competing page identifiers. See §3. |
| `TSNamedLayout`, `TSContentArea`, `TSBlockElement`, `TSImage`, `TSLine` | 325–397 | ingest only | **library** | Typography: careas, blocks, lines with mm metrics. Never user-written. `TSLine` has a standing "is one row per line realistic?" TODO. |
| `LSFlow` | testbooks:427 | ingest | **library** | To be dissolved. See §4. |
| `LSSection` (ltree) | testbooks:443 | ingest / staff | **library** | Already carries `section_type` and `organization_type` (`flow`\|`section`) — unused by the API. |
| `LSContent` | testbooks:564 | ingest | **library** | The paragraph/image/table block. Carries `search_pg_fts`. |
| `LSSegment` (ltree) | testbooks:644 | ingest **and student** | **both — split it** | Has `owned_by`; `LSContent.get_shared_root_segment()` fetches the layer with `owned_by=None`, `get_my_root_segment(me)` the user's. Already two things in one table. |
| `ParagraphTranslation` | testbooks:681 | machine | **library** | LibreTranslate/Google output per block. |
| `SectionInfoRecord` / `SegmentInfoRecord` / `ContentInfoRecord` | 705 / 763 / 811 | machine (Celery) | **library** | Summaries, named entities, emphases — **and the processing manifests**. No `owned_by` field at all: de facto, AI metadata belongs to the book, not to a study. That silently answers the open question in `DesignRetrospective.md`. |
| `SearchBlock` | testbooks:859 | machine | **library, non-negotiable** | pgvector 768-dim (`all-mpnet-base-v2`) + GIN FTS over partial-paragraph fragments. See 1.4. |
| `EssentialDigest` / `EssentialOutline` | 1150 / 1173 | machine | **library** (but has `owned_by`) | Caption/theme/summaries; outline = paragraph-range groupings. |
| `EssentialApplication` | testbooks:1218 | staff | **library** | Per-book/per-topic switch for digests and outlines. |
| `FacetQuery` | testbooks:1238 | staff | **library** | The configurable axis of study: machine names, symbol, per-language prompts (`query_block`, `query_section_one/few/many`), optional JSON schemas. **This is the "poke staff" entity.** |
| `FacetApplication` | testbooks:1277 | staff | **library** | Binds a facet to a book *or* a topic, with `use_section_one/few/many`, `use_segment_*`, `use_content_all`. Cascade: book-level wins, else topic-level (`cascade_facets_for_book`, :1316). |
| `FoundIdentity` | testbooks:1386 | staff | **either — see 1.5** | Keyed on `wikidata_qid`. The only globally meaningful identifier in the entire system. |
| `FindingContext` | testbooks:1434 | machine + staff | **library** | Per-section cluster of occurrences; `of_identity` is the cross-section join. Has `owned_by`. |
| `FindingOccurrence` | testbooks:1457 | machine + user | **library** | `scope` = section\|segment\|content. Carries name/description/quote/`extracted_data`. Has `owned_by`. Creation route is `create_manual/`, not the CRUD POST. |
| `FindingCandidate` | testbooks:1516 | machine suggests, **staff decides** | **library** | `triage` → `compared` stages; `suggested_by` may be any user, `decided_by` is a verdict-maker. Unique on `(of_identity, of_context)` = the scan's memory. **This is the other "poke staff" entity.** |
| `FindingArticle` | testbooks:1594 | user | **study** (probably) | A written article attached to a `FoundIdentity`. Has `owned_by`, `is_archived`. Cross-side link. |
| `ScriptPreset` / `ScriptRevision` / `ScriptAction` / `ScriptGlobalParameter` | 916–981 | staff | **both** | `Usage` choices include `or-structure`, `or-scan`, `or-process` (OCR → library/AetherGraph) and query actions (→ study). One table, two audiences. |
| `BackgroundTask` / `BackgroundJob` | 1005 / 1096 | machine | **library** | Gather-info pipeline; `gather_info_status`, `match_identity_status` cursors. |
| `OCRWorkBook` / `OCRWorkPage` | 1626 / 1637 | ingest | **library** (retire) | hOCR text, crop rects, carea rects, preprocess recipes. AetherGraph's job now. |
| `Workspace` / `Plate` | testscanningroom:25/68 | ingest | **retire** | Note `Plate.ppageno` is a **CharField** — the scanning side has always used page *names*. |
| `StudyNote`, `StudyNoteRef`, `NoteSearchHitSimple` | teststudy:38/54/76 | user | **study** | Already `owned_by`-filtered in the API. |
| `AnnotationPurpose` | teststudy:93 | staff-ish | **study** | Highlighter pens + colours. Global today, no owner — should become per-study-server (or per-user). |
| `PenAnnotation` | teststudy:119 | user | **study** | `hocr_words` ArrayField + `provided_text` + `matched_text` + range/selection JSON. The most fragile cross-side pointer in the system (§2.4). |
| `Conversation`, `ConversationTurn`, `ConversationRef` | 147/175/200 | user | **study** | Turns store the `query` as an OperatorNode tree. |
| `QuestionAnswer`, `QuestionAnswerRef`, `QAQuiz`, `QAQuizMultipleChoiceTest` | 222–299 | user | **study** | `is_canned` marks library-supplied canned material. |
| `BackgroundQueryAgent`, `BQAAttachedAgent`, `BackgroundQueryJob` | 312/355/365 | user | **study** | Per-section agent jobs; jobs carry the soft coordinate trio. |
| `testlighttable` (Newspaper, Article, ScannedPage, LSWord, HebrewWordForm, StrongsEntry, KabbalahStudyChart…) | 19–229 | user | **study vertical** | Domain-specific, bolted on. Evidence for the "domain agnostic / pluggable" constraint in `CLAUDE.md`, not a counterexample to it. |

### 1.2 The clean conclusion, and the blurred middle

**Clean study side.** Everything in `teststudy` is already per-user: the API filters on
`owned_by=self.request.user` in every viewset (`teststudy/api/views.py:101, 127, 140, 256,
266, 273, 312, 390`), and `LSSectionTreeSerializer` only ever embeds a user's own notes,
conversations and Q&A (`testbooks/api/serializers.py:481–540`). A study server is a near-lift
of `teststudy` plus the Vue app minus the admin screens.

**Clean library side.** Typography, logical structure, search indexes, info records, facets.
No ownership, no per-user anything.

**The blurred middle — this is what the discussion has to settle.** Six library-side tables
carry an `owned_by` column: `LSSegment`, `EssentialDigest`, `EssentialOutline`,
`FindingContext`, `FindingOccurrence`, `FindingArticle`. That column is the unresolved
question from `DesignRetrospective.md` ("Should AI-generated summaries belong to the book
itself, or to a particular study that happens to use the book?") left in the schema as an
option rather than an answer.

A workable rule to argue about:

> A row is **library** if it is *derived from the text and reusable by any reader*
> (summaries, outlines, entity findings, segment layers meant as the book's own).
> A row is **study** if it records *what this reader did or concluded* (notes, highlights,
> conversations, articles, their own segmentations, their own suggested identity links).
>
> Where both are wanted, they are **two rows in two places**, not one row with a nullable
> owner. The library row has no owner by construction; the study row always has one.

Consequences if that rule is adopted:
- `LSSegment` splits: shared segmentation stays (the `owned_by=None` layer already is the
  library's), user layers move to the study server and point at library sections by coordinate.
- `FindingOccurrence.owned_by` / `FindingContext.owned_by` become "which staff member curated
  this", not "whose finding is this". A student's own finding becomes a study-side object that
  *proposes* a library finding — which is exactly what `FindingCandidate.suggested_by`
  already does for identities. Generalise that mechanism rather than inventing a new one.
- `FindingArticle` moves to the study server and points at an identity by Wikidata QID.

### 1.3 Facets and topics will not agree across libraries

`FacetQuery.machine_name_singular/plural` are unique per database and the API already refers
to facets by text, not id (`serializers_findings.py:103`:
`of_facet = CharField(source='of_facet.machine_name_singular')`). Good — but two libraries
will both have a `person` facet with different prompts, different schemas, and a third will
call it `historical_person`.

Same for `Topic` (an ltree tree with an optional `library_code`) and for `Author.abbrev`.

So a study server that mounts 2–3 libraries needs, at minimum:
- to display facets **grouped by library**, never merged silently;
- its own optional alias/mapping layer ("library A's `person` ≈ library B's `historical_person`")
  for the few places where cross-library grouping is actually wanted (notes, articles,
  identity dossiers);
- to treat a facet's *symbol* and *prose_description* as library-supplied display data, cached
  but not authoritative.

Note `FacetApplication` cascades book-level over topic-level. That cascade is per-library and
must stay server-side; a study server should ask the library "which facets are active for this
book" (it already can: `facet_applications_cascaded` is on the book payload) rather than
re-deriving it.

### 1.4 The search index cannot be federated by copying

`SearchBlock` (testbooks:859) holds, per fragment: the text, a Postgres `SearchVectorField`
with a GIN index, and a 768-dim pgvector embedding with an HNSW cosine index. Fragments are
sub-paragraph, deliberately, so that quotes can be exact.

A study server cannot build this without holding the full text of the book — which is
precisely what copyright makes awkward (§6). Therefore:

> **Search must be a federated remote query, not a local index.** The study server fans a
> query out to each mounted library, each library ranks within its own corpus, and the study
> server merges.

That has real consequences the discussion should not skip:
- Scores from different servers are not comparable (different embeddings, different corpora,
  different Postgres FTS configs). Merge by *grouping per library*, or renormalise, or let the
  user pick one library per search. Do not pretend to produce one global ranking.
- The corpus query tree (`src/types/corpusquery.ts`) is a *selection* language over authors,
  books, sections, topics, content and searchblocks, with `picking` steps and
  `search_postgres_fts` / `search_fuzzy_search` / `search_semantic_vector` operators. Its
  `PickedBook`/`PickedSection`/`PickedTopic`/`PickedAuthor` objects already carry text
  identifiers (`machine_name`, `path_full`, `abbrev`, `path`) **alongside** a numeric `id`.
  Dropping or qualifying that `id` makes the whole query tree library-portable. A query that
  spans two libraries then splits into per-library subtrees at the picking step.
- `incl_n_before` / `incl_n_after` (context expansion around a hit) is a library-side
  operation and must stay there.

### 1.5 Identities are the one thing that federates cleanly

`FoundIdentity` is keyed on `wikidata_qid`, plus `llm_wikipedia` (dense summary of the
Wikipedia article) and `llm_corpus` (dense summary of the occurrences linked so far).
`llm_wikipedia` is library-independent. `llm_corpus` is per-corpus by definition.

This suggests a three-layer identity design worth considering:
1. **Global:** the Wikidata QID. Needs no server.
2. **Per-library:** `FindingContext`/`FindingOccurrence`, `llm_corpus`, candidates.
3. **Per-study:** the student's dossier across libraries — their `FindingArticle`, their
   accepted links, their own notes on the person. Joined on the QID.

An identity with no QID (a person who is simply not in Wikidata — common in the kinds of
books this system is for) breaks that. Decide now whether the system mints its own stable
identity URNs for unidentified-but-confirmed entities; if it does, they must be minted
somewhere that both sides accept, which in practice means the library that first confirmed it,
qualified by library id.

---

## 2. How things are identified

### 2.1 The current inventory

| Thing | Identifier(s) today | Scope of uniqueness | Survives re-scan? | Survives restructure? |
|---|---|---|---|---|
| Book | `machine_name` (unique), `abbrev` (unique), `id` | one database | yes | yes |
| Author | `abbrev` (unique), `id` | one database | yes | yes |
| Topic | ltree `path`, `id`, optional `library_code` | one database | yes | n/a |
| Page | `page_number` (int), `path_id` (`p45`, `s1.iv`), `ppageno`, `lpageno`, `id` | one book | **no** (see §3) | n/a |
| Carea | `path_id` (`a2`), `hocr_id` | one page | **no** (re-OCR renumbers) | n/a |
| Block (typographic) | `path_id` (`56.p.0`), `path_full` (ltree), `hocr_id` | one carea / book | **no** | **no** |
| Section | `path_id` (`ch2`, `5.1.3`), `path_full` (ltree, e.g. `4.part1.ch1`), `full_path_coded()` | one book | yes | **no — any reparent rewrites descendants** |
| Content block | `path_id` (`34.p`, `87.img`), `id` | one section | **no** (paragraph renumbering) | partly |
| Segment | `path_id` (`seg7.4.2`) + `coverage_spec` JSON | one section | **no** | **no** |
| Facet | `machine_name_singular` / `_plural` (unique), `id` | one database | yes | yes |
| Identity | `wikidata_qid` | **global** | yes | yes |
| Info record | `(of_section_pf, in_book_mn, kind, source)` via `get_or_create` | one database | — | **no** (keyed on the path!) |

Two things to notice.

**First:** the info records *already* store the soft coordinate (`of_section_pf`,
`in_book_mn`, `of_content_pi`, `in_section_pf`) and `LSSection.get_inforecord()`
(testbooks:552) does `get_or_create(kind=…, source=…, of_section_pf=self.path_full,
in_book_mn=book.machine_name)`. So a section path change does not just orphan study
material — it silently creates *new, empty* info records on the library side and strands the
old ones. Any restructure migration must rewrite `of_section_pf` / `in_section_pf` on
`SectionInfoRecord`, `SegmentInfoRecord`, `ContentInfoRecord`, `EssentialDigest`,
`EssentialOutline`, `FindingContext`, `FindingOccurrence` and `FindingCandidate` as well as
on the study side. That list is the real cost of §4.

**Second:** `path_coded` (from `full_path_coded()`, built out of `number_code` or `path_id`
per ancestor) is a *display* label and is not guaranteed present. It is not an identifier.

### 2.2 What a federated identifier has to look like

Requirements, from the above:
1. A library component. The study server mounts 2–3 libraries; `machine_name` alone collides.
2. Text, not integers. Numeric PKs are recreated by the rebuild commands
   (`build_book_structures*.py`) and are meaningless across servers.
3. Storable in one column *and* embeddable in JSON payloads (the query trees, the
   annotation ranges, the conversation `query` field).
4. Addressable in a URL path, since the whole API is `book/<bookmn>/section/<secpf>/...`.

A canonical string form is the obvious candidate, e.g.

```
pal://<library-id>/<book-machine-name>/<section-path-full>#<block-path-id>
pal://bodleian-hq/clarendon-rebellion/4.part1.ch1#34.p
```

with `<library-id>` issued once per library server and never reused. Whether it is literally a
URI, or a `(library, book, section, block)` tuple serialised as four columns, is a taste call —
but it must be *one* decided shape, because it will appear in roughly thirty places.

### 2.3 Paths are not stable, so add a surrogate

`LSSection.path_full` is an ltree path. It is excellent for querying (ancestors, descendants,
natural-collation ordering) and hopeless as an identity: renaming `ch2` or moving a chapter
under a new part rewrites the path of every descendant.

Two defensible positions:

**(a) Remap on every change.** The edit list from AetherGraph (§5.3) carries old→new path
pairs, and a reconciliation job rewrites every stored coordinate. Simple model, no new
columns, but every single consumer must be in the remap list forever, and a study server that
was offline during the restructure must be able to catch up later.

**(b) Mint a stable surrogate per section (and per content block).** A UUID — or a
library-qualified short id — assigned once at creation and *carried through* restructures.
Paths remain for display and tree queries; pointers use the surrogate. Then a chapter move
costs nothing to any pointer anywhere, and the edit list only has to report renames of things
that genuinely ceased to exist.

**Recommendation:** (b), with (a) as the fallback for material created before the surrogate
existed. And: if the flows migration (§4) is going to rewrite every `path_full` in the
database anyway, that is the cheapest moment in the project's life to mint surrogates. Doing
the flows migration *first* and surrogates *later* means paying the remap cost twice.

### 2.4 The two fragile pointers

- **`PenAnnotation`** (teststudy:119) points at `hocr_words` (an array of hOCR word ids!) plus
  `range_start`/`range_end`/`selection_start`/`selection_end` JSON, with `provided_text` and
  `matched_text` as the human-readable fallback. hOCR word ids do not survive re-OCR, full
  stop. The re-anchor key must be `provided_text`/`matched_text` + fuzzy match
  (`levenshtein-search` is already a frontend dependency). Any re-OCR of a page must mark the
  page's annotations as needing re-anchoring rather than silently keeping dead word ids.
- **`FindingOccurrence.quote`** is "exact words in local context". After an OCR correction the
  quote may no longer appear in the text. That is detectable (substring/fuzzy check) and is a
  cheap, high-value validation pass to run after any re-import.

---

## 3. Miserable problem #1 — page numbers must become page names

### 3.1 How it looks today

**Schema** (`testbooks/models.py:271`) — four columns for one concept:

```python
class Page(models.Model):
    of_book       = FK(Book, related_name='pages')
    path_id       = CharField(max_length=10, null=True, blank=True, db_collation='en-natural',
                              help_text='p45 / s1.iv / s6.p87 = page 45 / page IV in first '
                                        'foreword / section 6, page 87')
    page_number   = IntegerField(help_text='Roadmap: Obsolete!')   # <- not nullable
    ppageno       = CharField(max_length=10, default='-')
    lpageno       = IntegerField(default=-1)
    ...
```

`path_id` is the intended future (and already has `db_collation='en-natural'`, so **natural
sort is already solved** — `p9` before `p10`, `iv` before `v`). `page_number` is marked
obsolete in its own help text but is the only non-nullable one and the one everything uses.

**API** — the field is already *named* right and *filled* wrong:

```python
# testbooks/api/serializers.py:555 (LSSectionTreeSerializer) - identical blocks at
# :207 (LSContentFatSerializer) and :436 (LSSectionFatSerializer)
return {
    "first_page": {"id": first_page.id, "page_name": str(first_page.page_number)} ...
}
```

and the page endpoint takes a `pagename` and immediately casts it:

```python
# testbooks/api/views.py:1444
class BookPageView(APIView):
    def get(self, request, bookmn, pagename):
        book = Book.objects.get(machine_name=bookmn)
        page = book.pages.filter(page_number=int(pagename)).first()
```

The route is `v1/book/<str:bookmn>/page/<str:pagename>/` (`testbooks/api/urls.py`), and the
study API mirrors it for pen annotations:
`book/(?P<bookmn>[^/.]+)/page/(?P<pagename>[^/.]+)/pen-annotation`.

**Files/other systems** — everyone else already uses names:
- AetherGraph: `Page { index: usize, name: String, scan: String, import_order: u32, crop_edges, hints }`
  (`Apps/AetherGraph/src/routes/projects/models.rs:210`). Three *distinct* concepts, cleanly
  separated: `index` (position), `name` (printed page name), `import_order` (scan order).
- Scanning room: `Plate.ppageno` is a **CharField** (`testscanningroom/models.py:76`).
- The AetherGraph→BA importer has to guess, and tries three keys in order
  (`import_book_omnigraph.py:100–125`):
  ```python
  if page_name.isdigit(): page = selected_pages_by_number.get(int(page_name))
  if page is None:        page = selected_pages_by_ppageno.get(page_name)
  if page is None:        page = selected_pages_by_path_id.get(page_name)
  ```
- Study side: `PenAnnotation.on_page_pno` is already a CharField ("Page number / name").

**Frontend** — already clean. It reads `pageinfo.first_page.page_name` as an opaque string
(`ContentBlockView.vue:221`, `SectionDetailView.vue:290`, `TableOfContents.vue:152`) and
`PageInfo.page_name` is typed `string` in `src/types/library.ts:56`.

### 3.2 How hard is it, really?

**Small-to-moderate, and the frontend is already done.** The integer uses cluster in code
that is dying anyway:

| File | `page_number` uses | Fate |
|---|---|---|
| `testbooks/views_ocr.py` | 21 | scanning-room admin — replaced by AetherGraph |
| `testbooks/api/hocr_functions.py` | 14 | ingest — rewritten for the AetherGraph contract |
| `teststudy/views.py` | 12 | legacy Django templates — not migrating |
| `testbooks/api/views.py` | 9 | **real work** |
| `testbooks/api/serializers.py` | 9 | **real work** (mostly the three identical `get_pageinfo`) |
| `testbooks/models.py` | 6 | `page_ranges()`, `pages_ordered()`, `page_before/after()`, `__str__` |
| `testbooks/tools/search_tools.py` | 5 | **real work** |
| management commands | ~13 | migration tooling — must be rewritten regardless |

The actual change list:
1. Decide the canonical column. Recommendation: **adopt AetherGraph's vocabulary** — a
   `name` (printed page name, the identifier, natural-collated) and an `index`/`import_order`
   (position, for ordering and for "page before/after"). That is three concepts, not four, and
   it kills `ppageno`/`lpageno`/`page_number` as a trio. Note that `page_before()`/
   `page_after()` currently do `page_number ± 1`, which already breaks on discontinuous or
   unnumbered pages — ordering must move to the position column.
2. Backfill `path_id`/`name` from `page_number` where empty; keep `page_number` nullable for
   one release as a legacy sort hint, then drop.
3. Fix all three `get_pageinfo` implementations (serializers.py:207, :436, :555) to
   emit the real name. They are byte-identical - collapse them into one helper.
4. Fix `BookPageView` to look up by name; keep the integer fallback for one release.
5. `format_pagenames_as_commalist_of_ranges` already exists next to the numeric version in
   `testbooks/api/utilities.py` — use it for `Book.page_ranges()`.
6. Expose the page name wherever the study side writes `on_page_pno`.

There is no frontend work beyond removing the `content_json?.first_page?.page_number`
fallbacks in `ContentBlockView.vue`. **This is the cheap one. Do it first as a warm-up for the
reconciliation tooling.**

---

## 4. Miserable problem #2 — flows must stop being top-level

### 4.1 How it looks today

**Schema.** `LSFlow` is a per-book container that *owns* a root section:

```python
# testbooks/models.py:427
class LSFlow(models.Model):
    of_book      = FK(Book, related_name="flows")
    name         = CharField(max_length=50)
    properties   = JSONField(default=dict)
    root_section = FK('LSSection', on_delete=SET_NULL, related_name="root_section", null=True)
```

`properties` carries the book's *level vocabulary* — `flow_section_structure` and
`section_default_names` (read at `hocr_functions.py:119–127`, defaulting to
`['part','chapter','section']`). When `LSFlow` dies, that has to land somewhere: on `Book`, or
on the new root section.

Meanwhile `LSSection` **already has the target columns** (testbooks:443, migrations 0022 and
0039):

```python
class SectionType(TextChoices):
    FLOW    = 'flow',    'Flow (Parallel)'
    SECTION = 'section', 'Section (Sequential)'

section_type      = CharField(choices=SectionType.choices, null=True,  # what this node is
                              help_text='Is this instance a flow or a section')
organization_type = CharField(choices=SectionType.choices, null=True,  # what its children are
                              help_text='Will all children be flow or section?')
```

That is exactly the model AetherGraph already specifies and implements:

```rust
// Apps/AetherGraph/src/routes/projects/models.rs:258, 302
pub enum SubsectionType { Sections, Flows }
pub struct Section {
    pub path_id: String, pub kind: SectionKind, pub title: String,
    pub is_linked: bool, pub is_orphaned: bool, pub is_suggested: bool,
    pub headline: Option<SectionHeadline>,
    pub subsection_type: SubsectionType,
    pub subsections: Vec<Section>,
}
```

and `Documentation/Planning/AetherGraph.md` states the rule with a pointing finger:
*"Either/or, no mixing!"* — a parent's children are all sections or all flows.

**So the target design is already written down and already implemented on the AetherGraph
side. The test server has the columns and does not use them.**

**API.** This is where the old shape is load-bearing:

```python
# testbooks/api/views.py:1342
if book.flows.filter(name='main').count() == 0:
    raise APIException(detail=f"Missing 'main' flow. Flows: {book.flows.all()}")
flows = book.flows.filter(name='main') | book.flows.exclude(name='main')
```

The structure endpoint returns `{ flows: [ {name, properties, tree} ] }`
(`LSFLowSerializer`, `serializers.py:583`), and `LSSectionTreeSerializer` (`:457`) exposes
`['id','path_id','path_full','title_text','order_key','level_type','subsections',
'question_answers','conversations','studynotes','pageinfo','info']` — **no `section_type`, no
`organization_type`**. The frontend literally cannot tell a flow from a section today.

**Ingest.** `TSContentArea.containing_flow` is an FK to `LSFlow` (testbooks:346), fed from the
hOCR carea attribute `data-flow-name` (`hocr_functions.py:294–308`). And today:

```python
if flow_name != 'main':   # TODO: Proper processing
    print(f'Skipping CAREA {carea["id"]} flow={flow_name} ...')
```

**Non-main flows are discarded at ingest.** The "infoboxes" flow that
`AetherGraph.md` describes as the whole point does not currently reach the database.

**Frontend.** Mercifully thin — 5 files, ~8 call sites:
`TableOfContents.vue:370,753,808`, `SectionDetailView.vue:935,1081,1136`,
`SectionSelector.vue:83`, and the `Flow` interface at `types/library.ts:91` /
`BookStructure.flows` at `:429`. The dominant idiom is
`structure.flows.find(f => f.name === 'main')`.

### 4.2 The migration shape

1. Mint one root `LSSection` per book (`section_type='section'`, `organization_type` =
   `'flow'` if the book has more than a `main` flow, else `'section'`).
2. Convert each `LSFlow` into a child section with `section_type='flow'`, carrying the flow's
   name as `path_id`/`pure_title`.
3. Reparent each old `root_section`'s children under its new flow-section.
4. Move `LSFlow.properties` (`flow_section_structure`, `section_default_names`) to `Book` or
   to the root section. Decide which; `Book` is the better home because it is book-wide
   vocabulary, not flow-specific.
5. Repoint `TSContentArea.containing_flow` → `LSSection` (rename to something like
   `in_flow_section`), then *stop discarding non-main careas at ingest*.
6. API: return a single `tree`. Keep `flows` for one release as a derived shim
   (`root.children` where `section_type='flow'`), so the Vue app can be migrated separately.
7. Add `section_type` and `organization_type` to `LSSectionTreeSerializer` — the ToC needs them
   to render parallel vs sequential children differently.
8. Frontend: replace `flows.find(name==='main')` with the root tree; teach the ToC to render a
   flow group.

### 4.3 The cost is not the flows, it is the paths

Steps 1–3 insert one or two levels at the top of the tree, which rewrites `path_full` for
**every section in every book**. Everything keyed on `path_full` breaks at once:

- library side: `SectionInfoRecord.of_section_pf`, `SegmentInfoRecord.in_section_pf`,
  `ContentInfoRecord.in_section_pf`, `EssentialDigest.in_section_pf`,
  `EssentialOutline.in_section_pf`, `FindingContext.in_section_pf`,
  `FindingOccurrence.in_section_pf`, `FindingCandidate.in_section_pf`;
- study side: `StudyNoteRef`, `ConversationRef`, `QuestionAnswerRef`, `BackgroundQueryJob`,
  `PenAnnotation` — all via `in_section_pf`;
- plus `TSBlockElement.path_full` (which encodes the section path:
  `main.part1.ch2.p27.a00.par0005`);
- plus any stored query tree with a `PickedSection.path_full` inside it
  (`QuestionAnswer.query`, `ConversationTurn.query`, `Conversation.query_latest`,
  `SearchCorpus` material) — **JSON blobs, not columns.** These are the ones a naive
  `UPDATE` will miss.

Hence the ordering recommendation:

> **(1)** page names (cheap, independent, good rehearsal) →
> **(2)** stable section/block surrogates + the reconciliation & edit-list machinery →
> **(3)** the flows migration, run *through* that machinery as its first real customer →
> **(4)** the library/study server split.
>
> Doing (3) before (2) means hand-writing a one-off path rewriter that touches eight library
> tables, five study tables and four JSON blobs — and then writing the general one anyway.

---

## 5. Where AetherGraph plugs in

### 5.1 Today: ingestion only, offline, trusted, file-based

- Rust/Axum server (`Apps/AetherGraph`, port 8080) with the Vue build embedded via
  `rust-embed`; Vue 3 UI (`Apps/AetherGraph-UI`, dev port 5173); plus `Apps/OcrMicroService`,
  a small Rust bridge so Tesseract can run on a beefier machine.
- A **project is a folder on disk**: config, page scans, `pages/pagedata.json` (the page DB),
  the structure DB (sections + headlines), `pages/hocr/<scan>/original.html` and
  `edited.html`, and OCR inputs from Tesseract/olmOCR/Docling. `AetherGraph.md`: *"All data
  resides on the same computer on which AetherGraph is running."*
- **No authentication anywhere** in AetherGraph or the OCR microservice. It is a desktop tool
  that happens to speak HTTP.
- The hand-off to the library is already real but one-directional and manual:
  `testbooks/management/commands/import_book_omnigraph.py` reads `pages/pagedata.json` and the
  per-page hOCR, derives crop rects, rewrites `ocr_photo`→`ocr_image`, lifts `flow`/`layout`
  out of the carea `title` attribute into `data-flow-name`/`data-layout-name`, and writes
  `OCRWorkPage.crop_l_r_t_b` + `Plate.hocr_initial/hocr_edited`.
  (`build_book_structures_omnigraph.py` does the structure half.)
- `Bindery.md` — the export screen — is **"Status June 9th 2026: Not implemented"**. The
  export half of the round trip does not exist yet.
- There *is* an MCP server: `Apps/AetherGraph/src/mcp/mod.rs`, rmcp Streamable HTTP mounted at
  `/mcp`, sharing `AppState` with the REST handlers. Today it exposes project listing
  (`ProjectSummary`/`ProjectList`) and nothing more. The docstring discipline is already right
  ("`///` comments here are agent-facing; they compile into the tool's output schema").

### 5.2 Tomorrow: the round-trip editor (per Rene, this session)

> *"I want it to become a kind of round-trip editor. It is web-based, so a Django server
> should be able to kick one up, export the necessary parts to it and reimport once editing is
> done. That would require a very hardened import-export regimen, but it can be done without
> serious loss. Staff must then reconcile metadata and AI data afterwards if not done
> automatically."*

That answers the "which side does AetherGraph live on" question: **library side, invoked as a
service, not a separate workflow.** It is a repair bay the librarian drives into, not a second
system the student has to know about.

What that requires that does not exist today:

| Need | Status | Note |
|---|---|---|
| A bounded **export** (this book, these pages, these sections) | missing (`Bindery.md`) | Partial exports are the hard case: a section tree is global to the book, so exporting "chapter 7" still means exporting enough structure to place it. |
| An **editing session / lease** | missing | AetherGraph is single-project, single-user, no auth. A Django-spawned instance needs a session id, an owner, a lifetime, and a way to be told "you are done". |
| A **lock or conflict policy** on the exported range | missing | Either the library freezes the exported pages/sections until re-import, or the re-import must detect concurrent library changes. Freezing is far simpler and matches a one-librarian-at-a-time reality. |
| **Provenance** in the project folder | missing | Library id, book machine_name, export id, exported range, schema version, and a checksum of what was handed out — so a re-import can refuse a project that came from somewhere else or was exported from a different schema. |
| A **versioned interchange contract** | de facto only | The AetherGraph project folder *is* the format; promote it to a documented, versioned contract with a schema version field, because both sides already read and write it. |
| **Auth between Django and AetherGraph** | none | At minimum a one-time session token in the URL handed to staff, and binding the instance to one project. |
| The **edit list** | missing | §5.3 — this is the centrepiece. |

A design note worth arguing about: **keep AetherGraph blind to study material.** It should
never see notes, annotations, conversations or facets. It reports *what changed*; only the
library server knows what that invalidates, and only the study servers know what it strands.
That keeps the blast-radius logic in one place and keeps the student's private material out of
the editing path entirely.

### 5.3 The edit list

> *"AetherGraph must also produce 'edit lists' that Palimpsest can use for checking what has
> changed, e.g. renaming of sections or reorganisation of chapters."*

This is also already in AetherGraph's own roadmap: *"a well-tested import/export toolset …
must be able to construct a change list for all editions made that influences existing
AI-generated metadata and study material existing."* (`TheAethergraphEngine/README.md`), and
Palimpsest's: *"Re-import must not change anything not touched. LLM-generated information must
not be lost because a book changes section machine names."*

**The key realisation: the invalidation mechanism already exists.** Every info record carries a
processing manifest whose `completed` lists are explicitly binary flags
(`testbooks/models.py:705`):

```python
class PMCompleted(BaseModel):
    """
    Binary completion flags. A name present here means that work is done and must not be
    redone; absent means nothing about it is trusted, so a re-run discards any leftovers
    and regenerates.
    """
    facets: List[str]          # machine_name_plural
    facet_contexts: List[str]
    essentials: List[str]      # 'digest' / 'outline'
```

So "invalidate the AI data for this section" is already implemented as "remove names from
`completed`", and the background runner will redo exactly those. The edit list's job is to
decide *which names to remove where*. Nothing new has to be invented to act on it.

**A minimal event vocabulary.** Each event carries before/after identifiers; the reconciler
maps event class → blast radius:

| Event | AI-metadata effect | Pointer effect |
|---|---|---|
| page renamed | none | remap `on_page_pno`, `Page.name`, any page-keyed refs |
| page inserted / removed / reordered | none directly | page refs; section first/last page caches |
| page re-cropped | none | none |
| page re-OCRed | block-level events follow | `PenAnnotation.hocr_words` dead → mark page's annotations for re-anchoring |
| block text changed | drop that block's `digest` + `facets`; drop parent section's `facet_contexts` + `essentials` | validate `FindingOccurrence.quote` still matches; re-anchor annotations |
| block split / merged | as above, both sides | `in_block_pi` remap is lossy for splits — needs a rule (favour the first? both?) |
| block retyped (`p` → `h2`) | section boundaries may move | structural |
| block moved between careas/flows | section membership changes | structural |
| section created | nothing to invalidate | — |
| section renamed (title only) | cheap; only summaries that quote the title | none |
| section re-`path_id`'d or moved | **none** | pure remap, fully automatable given old→new |
| section deleted | — | **orphans study material. Do not delete refs** — mark them orphaned. Precedent exists: `Section.is_orphaned` in AetherGraph, `Headline.is_orphaned`. |
| section kind changed (section ↔ flow) | none | may change the organisation rule for siblings |
| carea flow/layout reassigned | section membership | structural |

**And the reconciler already has an ancestor.** `repair_study_links.py` is the pattern: phase 1
captures soft references from live FKs, phase 2 re-resolves the rows whose FKs went NULL
(`Book.objects.get(machine_name=ref.in_book_mn)` →
`book.sections.get(path_full=ref.in_section_pf)`). Generalise it into: (a) apply the edit
list's remaps to every stored coordinate, library and study; (b) invalidate manifests;
(c) produce a **staff reconciliation queue** of everything it could not decide — deleted
sections with notes attached, ambiguous block splits, quotes that no longer match,
annotations that failed to re-anchor.

That queue is the "staff must then reconcile" step, and it should look like
`FindingCandidateOverview` does today: a list of proposals with evidence, a human verdict, and
a memory of what was already decided so nothing is asked twice.

**The study-server wrinkle:** a study server may be offline when a library restructures. So
the edit list cannot be a one-shot broadcast — it has to be a **durable, ordered, replayable
log per book**, with a sequence number the study server records ("I am caught up to edit 412
for `bodleian-hq/clarendon-rebellion`"). That is a small design, but it has to be designed in,
not bolted on.

### 5.4 Three different MCP ambitions, do not conflate them

1. **AetherGraph MCP** (exists, embryonic): an agent *drives the editor* — fix this hOCR,
   detect these careas, build this structure. Belongs in the Rust binary. Trusted-local.
2. **Library MCP** (doesn't exist): an agent *reads the book* — structure, text, summaries,
   findings. Belongs on the library server, under the same loan/copyright rules as any other
   read. This is the "make Claude see the book" ambition.
3. **Study MCP** (doesn't exist): an agent *works with my study* — my notes, my conversations,
   my articles, across libraries. Belongs on the study server and must never hand a library's
   full text to a third party without the library's terms allowing it.

---

## 6. Copyright

### 6.1 What exists today: nothing

A grep for `copyright`, `license`, `public_domain`, `rights` across the BA codebase returns
only vendored Docling types. There is:
- no rights/licence field on `Book` (there is a `physical_properties` JSONField that could
  hold one, and `published` for date reasoning);
- no concept of a loan, a seat, a semester, or an expiry;
- no per-book access control — **any authenticated user can read any book's full text**;
- no audit trail of who read what;
- `ALLOWED_HOSTS = ['*']` and a VPN as the actual security boundary
  (`DesignRetrospective.md`: *"Today I simply connect through a VPN … That is acceptable for a
  prototype, but it is clearly not the long-term solution."*).

For one user and their own scans, that is coherent — the photocopy analogy holds, and it is
why it has been fine so far. For a library server serving a class, it is the whole problem.

### 6.2 What actually crosses the wire

Worth being concrete, because the exposure differs sharply by payload:

| Payload | Served today | Exposure |
|---|---|---|
| Book metadata, topics, authors | yes | negligible |
| Section tree, titles | yes | low |
| **Full paragraph text** (`LSContent.content_text` / `content_json`) | yes, per section | **this is the book** |
| Search snippets + `incl_n_before/after` context | yes | substantial in aggregate |
| `FindingOccurrence.quote` | yes | short quotes |
| AI summaries, digests, outlines, entity lists | yes | derived work, not the text |
| Page scan images | **not in the Vue app** — only a legacy Django route (`book/<id>/page/<n>/rawimage/`); the frontend only ever loads book *thumbnails* | the facsimile; highest exposure |
| Vector embeddings | never served | derived; not reconstructable into the text in practice |

That table suggests a genuinely useful design lever: **the library can grade what it lends.**
A library server could serve structure + summaries + short quotes to anyone with a reader
account, and full paragraph text or page images only under a loan. The study server's own
features degrade gracefully — the ToC, summaries, findings, identity dossiers and notes all
work on metadata; only reading and quoting need the text.

### 6.3 A plan worth discussing (not legal advice — this needs a lawyer before it is public)

1. **Put the obligation where the scan is.** The library server operator holds the physical
   books, performs the scan, and asserts the rights. Record it: a per-book rights record
   (status: own-copy / public domain / licensed / unknown; jurisdiction; who asserted it;
   when). Make it required to publish a book to readers. This is as much about giving the
   operator a place to be honest as about enforcement.
2. **Loans, not accounts.** A library grants a study server (or a user on it) a *loan*: a book
   set, a tier (metadata / text / facsimile), an expiry, and a seat count. The school case
   Rene describes — one library server, one study server, books loaned per semester — is
   exactly this. Loans expire; expiry is the mechanism that makes "lending" more than a word.
3. **No redistribution by construction.** The study server caches what it must to be usable
   (structure, summaries, the student's own excerpts in their notes) and is contractually and
   technically barred from re-serving a library's text to a third party. "The student's quotes
   in their own notes" is the one copy that must survive loan expiry — which is itself a
   decision to take deliberately.
4. **Audit.** Per-loan read logging on the library side. Dull, and the only thing that makes a
   takedown or an audit answerable.
5. **Keep the personal case first-class.** One person, one machine, their own scans, no loans,
   no logging. The federation design must not make the single-user case worse; it is the case
   that works today and the one that proves the system.
6. **Decide where AI inference happens.** Sending paragraph text to a third-party LLM is a
   disclosure, and today it is invisible — `FacetQuery` prompts run against OpenAI/Llama with
   no record of what left the building. A library that lends copyrighted text needs a policy
   (and probably a per-book flag) for "may this book's text be sent to which providers".
   This is arguably more urgent than the federation work, because it is already happening.

---

## 7. Auth and trust between servers

### 7.1 What exists

- **One Django user table.** DRF `TokenAuthentication`, default permission
  `IsAuthenticated` (`service/settings.py:242`).
- **One privilege bit.** `is_staff`. The login endpoint returns exactly
  `{'token': …, 'is_staff': …}` (`testbooks/api/auth.py`), and `IsAdminUser` guards ~20 write
  actions across `testbooks/api/views.py` (facet CRUD, candidate verdicts, maintenance jobs,
  identity dossier builds). The frontend mirrors it: `useAuth.ts` stores
  `palimpsest_token` + `palimpsest_is_staff` in `localStorage`, and 59 references across 17
  files branch on `isStaff`.
- **Per-user data scoping on the study side**, consistently: every `teststudy` viewset filters
  `owned_by=self.request.user`.
- **CORS is already anticipated**: `corsheaders` is installed with an explicit
  `CORS_ALLOWED_ORIGINS` allowlist (`settings.py:211`) naming the dev hosts.
- **The frontend assumes a single origin.** 61 hardcoded `/testbooks/api/...` and
  `/teststudy/api/...` URLs across 27 files, and `vite.config.ts` proxies `/testbooks`,
  `/teststudy` and `/media` to one `TESTSERVER_HOST:TESTSERVER_PORT`.
- **Nothing else.** No tenant/instance/server concept anywhere. No per-book ACL. No
  service-to-service auth, API keys, signed requests or shared secrets. AetherGraph and the
  OCR microservice have no auth at all. `ALLOWED_HOSTS = ['*']`.

### 7.2 What federation needs, and the one real fork in the road

**Fork: does the browser talk to library servers directly, or only to its own study server?**

*Option A — study server as sole origin (recommended).* The browser holds one token for its
study server; the study server holds one credential per mounted library and proxies/caches
library reads.
- One token in `localStorage`, no CORS, no per-library login UI.
- The 61 hardcoded URLs become `/api/library/<library-id>/...` — a mechanical change, and
  arguably the right one anyway (they should go through the per-module API layer in
  `src/api/`, which already exists and is well-factored: `http.ts` owns pagination and error
  shaping, the modules own URLs).
- The study server can cache structure, which makes a 2–3 library ToC fast.
- Copyright logging and loan enforcement have one natural choke point.
- Cost: the study server streams text, so it needs the bandwidth and becomes a privacy-relevant
  intermediary (it sees every query).

*Option B — browser talks to each library.* Needs CORS per library, a token per library in the
client, per-library login flows, and `is_staff` becomes per-library (a student is staff on
their own study server and a mere reader on three libraries — which is the real shape of
Rene's model). More moving parts in the least trustworthy place.

Either way, these are needed:
- **Server identity.** A library id (stable, never reused) and a keypair, so a study server can
  verify who it is talking to and an edit list can be attributed.
- **Loan grants** as described in §6.3 — the authorization primitive the system currently lacks
  entirely.
- **Role per relationship, not per user.** Today `is_staff` is global. After the split there
  are at least four roles: study-server owner (full rights over their own notes), library
  reader, library curator (facets, candidates, gather jobs), library operator (rights,
  loans, ingestion). `FindingCandidate` already encodes the reader/curator distinction
  correctly — anyone may `suggest`, only a curator may `decide`. Generalise that.
- **An AetherGraph session token**, for §5.2.

---

## 8. Migration inventory — what already exists to build on

In `testbooks/management/commands/`:

| Command | What it does | Relevance |
|---|---|---|
| `import_book_omnigraph.py` | Imports an AetherGraph project: `pages/pagedata.json` crops + per-page hOCR into `OCRWorkPage`/`Plate` | the import half of the round trip, in embryo |
| `build_book_structures_omnigraph.py` | Builds LS/TS structures from an AetherGraph project | ditto |
| `build_book_structures.py`, `build_books_structures.py`, `build_book_searchblocks.py`, `build_inforecords_searchblocks.py` | rebuild structure / search indexes | the rebuild path any restructure goes through |
| `export_books.py` / `import_books.py` (+ `ImpExp*Serializer` in `api/serializers_various.py`) | whole-book JSON export/import | **the embryo of library→library transfer**, which is how a librarian would publish a book to another library |
| `clean_book_data.py`, `repair_books_various.py`, `repair_inforecords_various.py` | repair passes | prior art for the reconciler |
| `temporary_*.py` (7 of them: entity→findings, summaries→essentials, manifests, scope backfill, book authors, searchblock language, facet contexts) | one-shot data conversions | **the house style for migrations: a named, throwaway command per conversion.** Follow it. |
| `ensure_identity_scan_schedule.py` | Celery beat schedule for identity scanning | — |

And `teststudy/management/commands/repair_study_links.py` — the reconciler's direct ancestor,
discussed in §5.3.

Also note: 62 migrations on `testbooks`, several named `findings_phase1..9`. Multi-phase
migrations with explicit backfills are already the established practice here
(`derive_finding_scope` at models.py:1495 exists precisely so that a backfill and the live
writers cannot drift apart). The flows migration should be written the same way.

---

## 9. Open questions the discussion has to answer

Ordered by how much else depends on them.

1. **Stable surrogates or path remapping?** (§2.3) Everything in §4 and §5.3 changes shape
   depending on the answer, and the flows migration is the cheap moment to mint surrogates.
2. **Is AI-derived metadata library-owned or study-owned?** (§1.2) The schema currently says
   "library" for info records and "either" for essentials/findings/segments. Pick one rule and
   remove the ambiguity, or the split cannot be mechanical.
3. **Does a student's finding become a library finding, or stay theirs?** The
   `FindingCandidate` suggest/decide pattern is the obvious generalisation — confirm it.
4. **Sole-origin study server, or browser-to-many-libraries?** (§7.2)
5. **What is the lending unit, and what are the tiers?** (§6.3) Metadata / text / facsimile is
   a proposal, not a decision.
6. **How do facets and topics reconcile across libraries?** (§1.3) Grouped by library and never
   merged is the safe default; an alias layer is the useful one.
7. **Unidentified entities:** does the system mint identity URNs where Wikidata has nothing?
   (§1.5)
8. **May a book's text be sent to an LLM provider, and which?** (§6.3 item 6) Already live,
   already unrecorded.
9. **Partial export scope for AetherGraph:** can a librarian edit chapter 7 alone, or is the
   unit always the whole book? (§5.2) Whole-book is much simpler and probably good enough.
10. **Lock or merge** during an AetherGraph editing session? (§5.2) Freezing is simpler and
    matches reality.
11. **Does the study server keep the student's quotes after a loan expires?** (§6.3 item 3)

---

## 10. Suggested sequencing

Not a schedule — an ordering argument.

1. **Page names.** (§3) Cheap, independent, the frontend is already string-based, and it is a
   rehearsal for touching every page-keyed pointer.
2. **Stable identifiers + the reconciliation/edit-list machinery.** (§2.3, §5.3) The manifest
   invalidation mechanism already exists; the remapper has an ancestor in
   `repair_study_links.py`. Build the general tool before the migration that needs it.
3. **AetherGraph round trip:** Bindery export, provenance + versioned contract, session
   lease, edit list emission. (§5.2) First real customer of (2).
4. **Flows migration,** run through (2)/(3) rather than as a bespoke script. (§4) Stop
   discarding non-main careas at ingest in the same pass.
5. **The server split:** extract `teststudy` + the Vue app as the study server; make the soft
   coordinate authoritative; add library ids, loans, and per-relationship roles. (§1, §7)
6. **Copyright machinery** in parallel with (5) — rights records and loans are prerequisites
   for a library server being publishable at all, and the LLM-disclosure policy is overdue
   independently.

Throughout: `testlighttable` and `testscanningroom` do not migrate. They are, respectively, a
study-side vertical to re-grow as a plugin and a system AetherGraph replaces.

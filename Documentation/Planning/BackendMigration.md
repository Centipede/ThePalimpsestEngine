# Backend Migration — bringing the server into this repository

**Status: in progress. December 2026.** The stack, the library app (`vault`) and the study app
(`study`) are built and tested; phase B has been through its read-only pass and write access is the
step in hand. Phases A and C, the frontend URL sweep and the deletion of `vault/compat.py` are
still ahead. The build sequence in section 10 says where the line is.

This document is the working brief for migrating the Palimpsest backend into this repository.
It supersedes the "Backend Lock" constraint, which assumed the backend would stay external
indefinitely. Read it before touching anything under `Apps/Palimpsest`.

It is written to be picked up cold. Where a decision has already been made, it says so and gives
the reason, so the reason does not have to be rediscovered. Where something is known to bite, it
says that too.

---

## 1. Why this is happening, and the constraints

Palimpsest becomes a **household-specific service** — PostgreSQL + Django + Vue, possibly mobile
clients later. **Copyright law is what caps it**, not scaling: household yes, multi-user no. Even
in a teaching setting, the restrictions do not permit sharing summaries and study material to the
degree this system produces them. No sharing features, no multi-tenancy.

Consequences that follow directly from that:

- **Library and study are not two servers.** That idea is retired. It only ever made sense as a
  sharing architecture, and sharing is the one thing Palimpsest must not encourage. The URLs
  unify under one host.
- **A Rust gateway was considered and dropped.** `Documentation/Planning/Architecture.md` raises
  Rust conditionally ("if Django/DRF/PostgreSQL cannot provide sufficient performance"). That
  condition has not been tested, let alone met. Django serves the API. If the question is revisited,
  nothing here forecloses it.
- The old docker stack **keeps running** and is not modified. Only the endpoints that current
  frontend functionality actually needs get migrated.

Naming decided: the Django project package is **`service`**; the library app is **`vault`**
(replacing `testbooks`); the study app is **`study`** (replacing `teststudy`). Nothing is called
"test" anything.

### The non-negotiable constraint

**The Vue frontend is in daily production use by one person.** Every step must leave it working, and
every step must be revertible in one line. The frontend's own `README.md` and `.env.local` are the
switch; no `.vue` file, store, composable or test changes in the first milestone.

---

## 2. The three database phases

This is the spine of the whole migration. One Django codebase, one environment variable, three
phases.

| | `PALIMPSEST_DB_MODE` | Database | Migrations | Purpose |
|---|---|---|---|---|
| **A** | `own` | New Docker Postgres, empty | Run normally | Build and test the stack safely. Seeded from a JSON dump. |
| **B** | `shared` | **The old production Postgres** | **Blocked entirely** | Live production data. Both Djangos run against one database. |
| **C** | `own` | New Docker Postgres, restored from a production `pg_dump` | Run normally | The old stack is retired. |

Phase C needs **no code change at all** — restore the dump into the new volume, set the mode back
to `own`. Phase B is what makes the whole approach work, and it is also the only genuinely dangerous
part of this plan.

### What makes phase B possible

Verified against the old project's migrations: there are **no `db_table` overrides anywhere** and the
app labels are plain `testbooks` / `teststudy`. So the live tables are exactly:

```
testbooks_author   testbooks_book   testbooks_topic
testbooks_book_topics   testbooks_book_by_authors
```

If the new `vault` models declare those as their `db_table`, **the same code serves a fresh empty
database and the live production one.** Clean Python names, legacy table names.

```python
class Book(models.Model):
    ...
    topics     = models.ManyToManyField(Topic,  blank=True, related_name='books',
                                        db_table='testbooks_book_topics')
    by_authors = models.ManyToManyField(Author, blank=True, related_name='books_authored',
                                        db_table='testbooks_book_by_authors')

    class Meta:
        # The production database still belongs to the old Django too. Keeping its table
        # names is what lets this app read live data during the transition. Renamed to
        # vault_* with AlterModelTable once the old stack is retired - see phase C.
        db_table = 'testbooks_book'
```

`managed` stays `True` throughout, so phases A and C get real migrations. Phase B is protected by a
router, **not** by `managed = False` and **not** by an env-dependent `Meta` — the latter would make
`makemigrations` emit different output depending on the environment it ran in, which is its own
disaster.

**Column compatibility is verified.** The new `Book` is a strict column *subset* of
`testbooks_book`, and every column it omits (`by_author1_id`, `by_author2_id`, `by_author3_id`,
`link_sr_workspace_id`) is nullable. So reads, updates **and inserts** all work against the live
table. There is no omitted-but-required column.

### Phase B safety — three independent layers

The other end of that connection is a production database holding a hand-curated library. One layer
is not enough.

1. **A `migrate` command that refuses.** `service/management/commands/migrate.py` subclasses
   Django's `migrate` and raises `CommandError` whenever `PALIMPSEST_DB_MODE == 'shared'` —
   regardless of flags, because `--fake` is exactly what someone reaches for to make the error go
   away and is the most damaging option available. Django resolves management commands by scanning
   `INSTALLED_APPS` in reverse, and `service` is listed after `django.contrib.*`, so this shadows
   the built-in. (`service` carries no models; it is installed only so the command is found.)

   > **Do not use a database router's `allow_migrate()` for this.** It was the first thing tried
   > here, and it is actively dangerous. Returning `False` does not prevent a migration: Django
   > skips the schema operations but **still writes the row to `django_migrations`**. Verified on an
   > empty database — every migration printed `Applying ... OK`, and exactly one table existed
   > afterwards (`django_migrations` itself). A later `migrate` in `own` mode then died with
   > `relation "django_content_type" does not exist`, because the recorded history never happened.
   > Against production it would have inserted a `vault.0001_initial` row: both a write to a
   > database we are only a guest in, and precisely the corruption phase C depends on avoiding.
   > The router turns the one unrecoverable mistake into the *default* behaviour.
2. **The entrypoint skips `migrate`** in shared mode, and prints why.
3. **A read-only Postgres role for the first confidence pass.** `SELECT` only. The strongest
   available guarantee that looking cannot break anything.

> **Hard rule: never try to force `migrate` against the production database.**
> `migrate vault --fake` would mark the app applied and corrupt the migration state that phase C
> depends on. The guard above refuses it; do not route around the guard.

Two expected, temporary consequences of the read-only role — neither is a bug:

- **Django's admin cannot log in** (it writes `django_session`). Use the old server's admin during
  the read-only pass.
- `updateBook()` PATCH (`src/stores/library.ts:182`) returns 500. That it fails *confirms* the role
  is read-only.

When confidence is there, grant write. Not a hand-written table list — it is 26 library tables
and 8 study ones now, and such a list goes stale the first time a model arrives — so grant on
`ALL TABLES IN SCHEMA public` plus a matching `ALTER DEFAULT PRIVILEGES`. Three things have to be
true together and `Apps/Palimpsest/README.md` has the SQL: the grant, a matching grant on **all
sequences**, and `ALTER ROLE ... RESET default_transaction_read_only`. Miss the sequences and
every read and every `UPDATE` still works while the first `INSERT` answers 500 about a sequence
privilege; leave the read-only transaction setting on and every write fails with a message about
the transaction rather than the privilege, which reads as "the grant did not work".

**Do not grant DDL.** No `CREATE`, no `ALTER`, no ownership. This role writes rows into tables the
old Django owns and defines, and that asymmetry is the safety model of the whole phase.

### Reaching that database from inside the container

The old Postgres is published on the host; the API is in a container, so `localhost` is wrong by one
network namespace. `docker-compose.yml` defines **`palimpsest-host`** as an alias for the host
gateway on the `api` service, and `POSTGRES_HOST=palimpsest-host` then works on Linux and Docker
Desktop alike.

The alias is deliberately **not** named `host.docker.internal`, which is the usual cross-platform
recipe. Docker Desktop injects that name itself, and its gateway address varies with Desktop's
subnet; adding our own entry for it would put two `/etc/hosts` lines under one name whose values can
disagree — a macOS-only bug, found by whoever is unluckiest. A distinct name shadows nothing, and an
existing `postgres.env` on a Mac keeps working unchanged.

The endpoint lives in `docker/env/postgres.production.env` (selected by `PALIMPSEST_ENV=production`),
not in the base layer — see section 7 for why the layers are split by lifetime and audience.

Three failures that look alike from the outside, when the host is Linux:

| Symptom | Cause |
|---|---|
| `dbwait` exit 1 | no alias (DNS failure, reads as "nothing listening"), **or** the port published on `127.0.0.1` — unreachable from another namespace whatever the host and port say |
| `dbwait` exit 2 | reached it, login refused: role, password, database name, or a `pg_hba.conf` line narrowed to a subnet that excludes the bridge's `172.x.x.x` |
| `dbwait` exit 3 | connected and authenticated, cannot read — a missing `GRANT`, or the live schema is not what these models describe (risk 9) |

Check `HostIp` with `docker inspect` before anything else. And note that publishing on `0.0.0.0`
exposes the database to the LAN, with Docker's rules sitting ahead of the chains `ufw` manages — so
`ufw deny` on that port commonly does nothing. Verify from another machine, not from the host.

### Phase B also requires freezing the old side

Nothing here assumes the old Django stops writing — that is the point. But a **schema** change on
the old side (a new NOT NULL column without a default on `testbooks_book`) would break inserts from
the new Django. Freeze old-side migrations for the duration of phase B.

### Changing the schema anyway — the procedure, decided December 2026

The freeze is not absolute, and the `migrate` guard's own error message says what the exception
looks like: *"If you genuinely need to change the schema, do it from the old project."* That is the
route, and `BackgroundJob.stopped_reason` (§14) is the first thing to take it.

**The old project applies the DDL; this repository mirrors it.** In that order, and the order is the
whole of the risk:

1. Add the field in the old project, `makemigrations`, `migrate`. It owns the schema, so its
   migrations go on describing the production database — which is the invariant a hand-written
   `ALTER TABLE` would quietly cost, and the reason that alternative was declined.
2. Only then add the field and its migration here. Nothing about the guard changes: shared mode
   still refuses to migrate, and the mirror exists so that a fresh own-mode database and a phase-C
   restore describe the same table.

> **A mirror that lands first breaks every read of that model.** Django names every field in its
> `SELECT`, so a model declaring a column the table does not have raises `ProgrammingError` on the
> simplest query — not on the new column, on all of them. Verified against production with
> `stopped_reason`: 1551 job rows, and `BackgroundJob.objects.first()` raising *column
> testbooks_backgroundjob.stopped_reason does not exist*. In a deployment that means
> `active_background_task/` answers 500 and the section info pane goes dark. **Do not deploy the
> mirror until the DDL is applied.**

`manage.py vault_schema_check` is the gate between the two steps, and it already reports exactly
this: *columns a model declares, absent from the table*. It is three read-only SELECTs against
`information_schema`, so it is safe to run against production, and it exits non-zero while the pair
is half-done.

Nullable only, and still no NOT NULL without a default — the reason the freeze exists in the first
place is unchanged by this door being opened.

### The end state

Once the old Django is switched off for good, one `migrations.AlterModelTable` per model renames
everything to `vault_*` in a single step with no data movement. Write it then, not before.

**This project's migrations are squashed to a single initial migration before the final transfer**
(decided December 2026). That is what makes phase C's "no code change at all" true: a restored
production dump already holds every column these models describe, so a migration graph that replayed
the history would try to add columns that are there. One initial migration describing the end state
meets the restored schema as an equal. It also means the intermediate migrations here are
disposable — a second reason schema work belongs in the old project while phase B lasts.

---

## 3. Keeping the frontend untouched: rewrite the prefix in the proxy

The frontend holds **66 hardcoded `/testbooks/api/v1/...` and `/teststudy/api/v1/...` strings across
29 files**, only 6 of them centralised in `src/api/*.ts`. The other 60 are inline in stores,
composables, views and components, and 5 are baked into test assertions. Rewriting them now would be
a 29-file diff landed into a production app, for no functional gain.

**All 50 unique URL literals map by pure prefix substitution.** Every one is
`/testbooks/api/v1/<rest>` or `/teststudy/api/v1/<rest>`, with no exceptions — no path needs
reordering, none carries the version segment elsewhere. So a prefix rewrite in the **proxy layer** is
sufficient, and Django never needs to know the legacy scheme existed.

```
Browser         →  /testbooks/api/v1/book/
Vite dev proxy  →  rewrite → /api/vault/book/  →  new Django
  (or nginx)    →  rewrite → /api/vault/book/  →  new Django
Django urls.py  →  path('api/vault/', include('vault.urls'))   ← the ONLY mount
```

Why this beats mounting the legacy paths inside Django:

- One URL tree. No duplicated DRF `api-root`, no instance-namespace juggling, no risk of `reverse()`
  resolving to a legacy path.
- **No legacy URL appears anywhere under `server/`.** The new backend is born clean and cannot grow
  a dependency on the legacy *URL* scheme. (The legacy *table* names do appear, in `vault/models/`
  and its initial migration — deliberately, and that is what makes phase B possible. So
  `grep -r testbooks server/` is not zero; `grep -rn 'testbooks/api' server/` is.)
- The shim lives in the same two files that already encode "which server am I talking to" —
  `vite.config.ts` and `nginx.conf`. The switch and the shim are the *same mechanism*, so they are
  deleted together.
- It forces the canonical scheme to be the real one from day 0. With a double mount you can build
  and test something that only works on the legacy path and never notice.

### Canonical URL scheme

`/api/vault/...` and `/api/study/...`. **No `/v1/` segment** — dropped deliberately: this is a fluid
single-household project, the API changes anyway, and the version segment has never earned its keep.
Resource names stay **singular** (`author`, `topic`, `book`) to match what the frontend already
sends.

### The switch

`Apps/Palimpsest-Web/vite.config.ts`, proxy block only:

- `const which = process.env.API_SERVER ?? env.API_SERVER ?? 'old'`. `loadEnv` reads only `.env*`
  files, never `process.env`; reading both gives a file default *and* a per-invocation override, so
  `API_SERVER=new npm run dev` works with zero file edits and plain `npm run dev` is always the old
  server.
- `/testbooks` → new target **with** `rewrite: p => p.replace(/^\/testbooks\/api\/v1/, '/api/vault')`,
  applied **only when `which === 'new'`**. Against the old server there must be no rewrite.
- `/teststudy` → the same, to `/api/study`.
- `/api` → new target, no rewrite. Lets you curl canonical routes through the dev server, and means
  the eventual frontend sweep needs no further config change.
- **`/admin` is deliberately NOT proxied.** The Vue router owns `/admin` plus four child
  routes (`facets`, `facets/:id`, `findings`, `topic-assignments`), so proxying it would make the
  app's own staff screens unreachable in development. Django's admin is mounted at
  **`/django-admin/`** instead — the Vue app is in production use, so Django's admin is the one
  that moved — and is reached on the stack's own ports.
- **`/media` → always the old server, never flips.** See below.
- `TESTSERVER_HOST`/`TESTSERVER_PORT` keep their current meaning as the fallback, so an existing
  `.env.local` with no `API_SERVER` line behaves **exactly as it does today**. The revert is deleting
  one line.
- Add `"dev:new": "API_SERVER=new vite"` and `"dev:old": "API_SERVER=old vite"` to `package.json`.

nginx side — one `location` per legacy prefix doing `rewrite ... last`, which restarts location
matching and lands in the single `location /api/` block, so proxy directives exist in exactly one
place:

```nginx
location /testbooks/api/v1/ { rewrite ^/testbooks/api/v1/(.*)$ /api/vault/$1 last; }
location /teststudy/api/v1/ { rewrite ^/teststudy/api/v1/(.*)$ /api/study/$1 last; }
```

The kill switch uses the nginx image's own `envsubst` template step: the config is a
`default.conf.template` ending in
`include /etc/nginx/snippets/legacy-aliases-${LEGACY_ALIASES}.conf;`, with two such files —
`legacy-aliases-1.conf` holding the rewrites and `legacy-aliases-0.conf` deliberately empty. So
`LEGACY_ALIASES=0` swaps in nothing, and running the app that way is a **test** that the frontend
sweep is complete: if nothing 404s, the aliases are provably dead.

`NGINX_ENVSUBST_FILTER=^LEGACY_ALIASES$` restricts substitution to that one variable — without the
filter, envsubst would eat nginx's own `$uri`, `$host` and `$1`.

### `/media/` must not flip

`thumbnail_local` points into `/media/`. Flip the whole proxy and every thumbnail 404s, and Study
Home looks broken for a reason that has nothing to do with the migration. Keep `/media` on the old
server permanently; it costs nothing and saves copying the image tree. When the built app needs to
stand alone, do a one-time read-only `rsync` of the old media tree into `Apps/Palimpsest/media/` —
**do not** put a fallback-proxy to the old host into a committed nginx config.

### Two affordances that make progress legible

- **`X-Palimpsest-Backend: vault` response header** (`service/middleware.py`, ~10 lines, plus the
  git SHA from an env var). The old server has no such header, so its presence *is* the flip proof —
  one glance at the Network tab, zero changes to the Vue app. This is the single best affordance in
  the plan.
- **A `501` "not migrated" catch-all** at the end of `vault/urls.py` and `study/urls.py`, returning
  `{"error": "not migrated: <path>"}` instead of Django's HTML 404. Then "how far has the migration
  got" is visible in DevTools instead of indistinguishable from a routing bug.

### If a path ever stops mapping by prefix

Fallback only: a single `urls.py` included twice **with distinct instance namespaces** — never a bare
double `include()`, which registers duplicate URL *names* so `reverse()` resolves to the last one
defined, and DRF's `APIRootView` and any `HyperlinkedRelatedField` would then emit legacy URLs from
the canonical mount.

```python
path('api/vault/',        include(('vault.urls', 'vault'), namespace='vault')),
path('testbooks/api/v1/', include(('vault.urls', 'vault'), namespace='vault-legacy')),
```

---

## 4. Payload compatibility: stub almost nothing

The instinct is to stub missing fields so the payload shape matches. In this codebase that is mostly
wrong, for two verified reasons:

1. **TypeScript never validates these payloads.** Every fetch ends in `await res.json()` (type
   `any`) assigned to `Book[]`. A missing field declared "required" in `types/library.ts` is neither a
   compile error nor a runtime error. "The TS type says required" is **not** a reason to stub.
2. **Almost nothing is read without a guard.**

| Field | Read at runtime? | Guarded? | Verdict |
|---|---|---|---|
| `id`, `machine_name`, `abbrev` | yes | n/a | must be real |
| `title` | `bookGrouping.ts:102` `a.title.localeCompare(...)` | **unguarded** | must be real, non-blank |
| `published` | yes | `if (!value) return ''` | real |
| `thumbnail_url` / `thumbnail_local` | `BookListView.vue:335`, `SearchHitItem.vue:118` | `\|\|` chain | real |
| `by_author` | `stores/library.ts:38` | `\|\| null` | **real — required** |
| `by_authors` | yes | `Array.isArray` | real |
| `topics` | `BookListView.vue:152,265` | `?.`, `Array.isArray` | real |
| `authors`, `organizations`, `physical_properties` | **never** | — | real columns; come along free |
| `facet_applications_cascaded` | 3 sites: `bookFacets.ts:22`, `useFacetExpectations.ts:40`, `SectionDetailView.vue:687` | **all three `?? []`** | the one stub candidate |
| `facet_applications` (on `Book` *and* `Topic`) | **never, anywhere** | — | omit, no stub |
| `page_ranges`, `link_sr_workspace` | never — **not even in the TS type** | — | omit, no stub |
| `question_answers`, `conversations`, `studynotes` | optional in TS | — | omit; they belong to `study` |
| `by_author1/2/3` | `bookGrouping.ts:70`, `SectionDetailView.vue:829-831` | `typeof` / `if` | **change the frontend** — see below |

`published` **is** a real `DateField(null=True)` in production (model and migration agree), so no
decision is needed there. The `value.slice(0, 4)` fallback in `publishedYear()` is defensive frontend
code, not evidence of dirty data.

### Drop `by_author1/2/3` from the frontend first

This is the one place to edit the Vue app rather than stub the backend, and the reason is sequencing:

> **A frontend change that only *deletes reads* of legacy fields is backward-compatible with the old
> server.** The old server keeps sending `by_author1/2/3`; the frontend simply stops looking. So it
> can land first, bake in daily production use for a week, and then the new serializer has nothing to
> stub.

Four mechanical files, all deletions:

- `src/types/library.ts:36-38` — drop three lines, and the "quartet" sentence from the `by_authors`
  docstring at 40-43.
- `src/utils/bookGrouping.ts:62-76` — `bookAuthorIds` fallback becomes `[book.by_author]`. **Keep**
  the `typeof id === 'number' && id > 0` filter and the dedupe `Set`; both are still load-bearing.
- `src/components/SectionDetailView.vue:829-831` — drop three `if` lines.
- `src/utils/bookGrouping.test.ts:18-20, 44-57` — fixture fields, and two tests get rewritten.

Not carrying `by_author1/2/3` into `vault` is the point of a rewrite; `by_authors` is the real
relation and the frontend already prefers it.

### Quarantine every compatibility lie in one file

`server/vault/compat.py` holds, and is the **only** place that holds:

- `ConstantListField`, now used for **`articles` on `FoundIdentity`** — `FindingArticle` is deferred
  by decision, not missing by accident, and the frontend types it `any[]` but never reads it.
- a note on **`SearchBlock.of_qa`**, which is not a stub but a *silently incomplete answer*: the
  column exists in production and this model does not carry it, so search blocks derived from a
  reader's own questions are invisible to corpus search. `QuestionAnswer` now exists in `study`
  and that is **not** a reason to add the column back — decided December 2026. The dependency
  arrow points one way, `study` to `vault`, and a foreign key from a library table into a reader's
  table is what entangled the two apps in the first place. Reaching that material again wants the
  study side *asking* the library for the blocks it owns, not a column pointing back over the
  boundary.
- `NotMigratedView`, the `501` catch-all, and `NotMigratedReasonView`, which carries a reason for the
  twelve buttons that need a model or the worker — six on the library side, six on the study side.
  **A catch-all switches `APPEND_SLASH` off for its whole prefix**, because Django appends the slash
  by noticing that a path did not resolve, and a catch-all makes everything resolve. That cost one
  screen: `stores/annotations.ts` asks for `annotation/purpose` without the slash — the app's only
  unslashed call — and got a 501 whose message said nothing about the cause. `NotMigratedView` now
  answers the redirect itself, for both prefixes, and refuses an unsafe method with a reason naming
  the slash rather than issuing a 301 that would silently drop the body.
- a module docstring listing exactly what each stub stands in for and what will replace it.

**Gone from it, because the real thing arrived:** the constant `facet_applications_cascaded` (now the
real cascade in `serializers/library.py`), `FacetQueryStubView` (now the real viewset), and
`study_references()` (now `vault/studyrefs.py`, reporting the reader's real notes, conversations and
questions).

**Deleting that one file is the end of the migration.** The file *is* the TODO list — far better than
TODO comments scattered across the serializers and views, which outlive their truth.

> One trap, found by a test. `ConstantListField.get_attribute` must return `[]`, not `None`. DRF's
> `Serializer.to_representation` checks the attribute for `None` and emits `null` **without calling
> the field's own `to_representation`** — so a field that returns `None` there serializes as `null`,
> which is the one value this field exists not to be.

### The `/facet-query/` 404 — settled, and the stub is gone

`BookListView.vue:347` calls `facetsStore.fetchFacetQueries()` on Study Home mount. On the new server
that 404s. The store catches it (`stores/facets.ts:44-52`) into its **own** `error`, and
`BookListView`'s `showError` reads the **library** store's error (`:229`) — so the screen still
renders correctly. You get a console line and no facet chips.

That was the reasoning while facets were not migrated, and the four-line stub did the job. **Both
are now obsolete:** `FacetQuery` and `FacetApplication` are migrated, `/facet-query/` is a real
viewset with the staff editor's full payload, and `?stats=1` on the detail gives the two counts.
`FacetQueryStubView` has been deleted. The warning it carried — *do not create a model to solve a
console line* — was right at the time and is recorded here because the next stub will face it again.

### Serializer and viewset discipline

- **Explicit `fields = [...]`, never `'__all__'`.** `__all__` is exactly why the old payload grew to
  23 fields and why "we dropped a model" became a frontend-visible event.
- **No `ordering` in `Book.Meta`.** The old `Meta.ordering = ['by_author__abbrev', 'abbrev']` forces
  a LEFT JOIN on *every* `Book` query and surprises `.values_list().distinct()`. Put it on the
  viewset: `.order_by('by_author__abbrev', 'published', 'abbrev')` with `select_related('by_author')`
  and `prefetch_related('topics', 'by_authors')`. Same payload order, clean model.
- **Pagination**: set `DEFAULT_PAGINATION_CLASS = 'rest_framework.pagination.LimitOffsetPagination'`
  and leave `PAGE_SIZE` unset. With `default_limit = None`, `paginate_queryset` returns `None` when
  no `limit` param is present, yielding a **bare JSON array** — the old contract, which
  `stores/library.ts` depends on (it assigns `await res.json()` straight to `this.books`), and which
  `readPage` in `src/api/http.ts` already handles both ways.
- **`BookViewSet.lookup_field = 'machine_name'`**, `lookup_url_kwarg = 'bookmn'`,
  `lookup_value_regex = r'[-\w]+'`. The frontend calls `/book/<machine_name>/`, never by pk. Default
  DRF routing gives pk lookup and `BookDetailView` 404s instantly.
- Keep `ModelViewSet`, not read-only, so `updateBook()`'s PATCH keeps working.
- **Verify the old server's permission posture rather than guessing**: curl an old library endpoint
  with no token. If it 401s, use `IsAuthenticated`; if it 200s, reads need `AllowAny`.

### `?tree=1` on topics — two specifics

- It must return **root topics only**, with children nested. `stores/library.ts:53-74` treats
  `state.topics` as roots and recurses; return all topics flat-with-children and every node is
  visited once per ancestor, so `flattenedTopics` duplicates massively. **This does not error** — it
  is caught only by comparing response lengths.
- `django_ltree`'s `TreeModel` derives ancestry from the `path` label-path, not a `parent` FK, so
  `parent` must be computed. **Do not** write a recursive serializer calling `.children()` per node —
  that is N queries on every Study Home load. Fetch all topics in one query and assemble the tree in
  Python keyed on `path`; about 15 lines, O(1) queries.

### No custom user model

An empty `AbstractUser` subclass is normally the right day-0 insurance. **The shared-database
requirement kills it.** The production database has `auth_user` with the real account and
`authtoken_token` rows keyed to `auth_user.id`. A custom user model means a new table, so in phase B
it would find no users and **every existing token would stop working** — losing the single best proof
that phase B is correct.

So: the default `django.contrib.auth` user. Nothing in the `vault` slice references a user anyway.
Phase C is the moment to reconsider.

Keep the indirection, though, so that reconsideration stays cheap:

- **In model field declarations: `settings.AUTH_USER_MODEL`** (a string — `get_user_model()` at
  import time causes app-loading order problems).
- **In views, serializers, management commands and tests: `get_user_model()`**, never
  `from django.contrib.auth.models import User`.

---

## 5. Layout

```
Apps/Palimpsest/
├── docker-compose.yml           # name: palimpsest  <- see risk 7
├── .env.example                 # Compose interpolation ONLY (ports, project name)
├── .dockerignore
├── README.md                    # the runbook: up / down / seed / flip / revert
├── docker/
│   ├── Dockerfile.api
│   ├── entrypoint.sh
│   ├── config/
│   │   ├── nginx.conf
│   │   └── snippets/
│   │       ├── proxy.conf             shared proxy_set_header + timeouts
│   │       └── legacy-aliases.conf    the two rewrites, separately deletable
│   └── env/
│       ├── postgres.env.example
│       └── django.env.example
├── server/                      # bind-mounted to /app
│   ├── manage.py
│   ├── requirements.in
│   ├── requirements.txt         # committed, hash-pinned
│   ├── service/
│   │   ├── settings.py
│   │   ├── env.py               strict env readers
│   │   ├── management/commands/migrate.py   the phase-B migration guard
│   │   ├── middleware.py        X-Palimpsest-Backend stamp
│   │   ├── urls.py
│   │   ├── wsgi.py / asgi.py
│   │   └── gunicorn.conf.py
│   ├── vault/
│   │   ├── models/              library pages structure inforecords essentials
│   │   │                        facets findings background search + defaults
│   │   ├── admin/               one module per subject, same split as models
│   │   ├── tools/               the pure logic — NO model client imports here
│   │   │                        trees paths languages manifests quotes curation
│   │   │                        decisions pyramid essentials wikidata corpus/
│   │   ├── serializers/         library structure essentials facets findings
│   │   │                        background
│   │   ├── views/               library structure facets findings identities
│   │   │                        candidates maintenance search lookups filters
│   │   ├── urls.py              every route, in one place
│   │   ├── pagination.py        opt-in paging with a ceiling
│   │   ├── auth.py              token issuing
│   │   ├── compat.py            every stub, nothing else; delete at the end
│   │   ├── migrations/          0001_initial, 0002_structure_and_findings
│   │   ├── management/commands/ vault_schema_check, make_dummy_library
│   │   └── tests/               factories.py + one module per subject
│   └── study/
│       ├── models/              notes annotations conversations questions
│       │                        + references.py, the shared soft coordinate
│       ├── admin/               one module per subject, same split as models
│       ├── serializers/         notes questions conversations annotations
│       │                        + references.py, the one nested-write mixin
│       ├── views/               one module per subject
│       ├── urls.py              every route, in one place
│       ├── migrations/          0001_initial
│       └── tests/               factories.py + one module per subject
├── web/
│   └── index.html               committed SPA shell — outside static/ by necessity
├── static/                      gitignored, Vite output (already in .gitignore)
├── media/                       gitignored
└── seed/                        gitignored — reserved for the owner's own data
```

`.gitignore` additions (the root file already has `/Apps/Palimpsest/static`):

```
/Apps/Palimpsest/.env
/Apps/Palimpsest/docker/env/*.env
/Apps/Palimpsest/media/
/Apps/Palimpsest/seed/
```

Commit `seed/.gitkeep`. **The seed JSON must never be committed** — it is the owner's private
collection, and copyright is the stated reason this system is single-tenant.

### Two env mechanisms, do not conflate them

`Apps/Palimpsest/.env` is read by **Docker Compose** for `${VAR}` interpolation in
`docker-compose.yml`. `docker/env/*.env` are passed to containers via `env_file:`. Different
mechanisms. The API's database endpoint (`POSTGRES_HOST` and `POSTGRES_PORT`) belongs in
`docker/env/postgres.env`; values in the root `.env` are not passed through unless explicitly
referenced by Compose.

**Do not install `python-dotenv` and do not load any `.env` inside Django.** In the old project,
`.env` was loaded with `override=True` and silently beat the compose `env_file` values — a genuinely
costly bug. Compose is the single source of container environment.

### `web/index.html`

The build emits **no html of its own**: `rollupOptions.input` replaces the default html input, so
the output is only `palimpsest-web.js`, `palimpsest-web.css`, `shoelace.js`, `shoelace.css` and
`logos/`. Copy `Apps/Palimpsest-Web/index.html` and swap the dev-only `/src/main.ts` script for:

```html
<link rel="stylesheet" href="/shoelace.css">
<link rel="stylesheet" href="/palimpsest-web.css">
<script type="module" src="/shoelace.js"></script>
<script type="module" src="/palimpsest-web.js"></script>
```

Keep `<div id="app">` (`main.ts` mounts `#app`) and keep the inline pre-paint theme script
**verbatim** — it is why there is no light-theme flash, and it carries a "keep in sync with
`src/stores/theme.ts`" note that must survive the copy. Also fix the already-broken
`href="/public/favicon.svg"`; `Apps/Palimpsest-Web/public/` contains only `logos/`.

It lives **outside `static/`** because `vite.config.ts` sets `emptyOutDir: true` on
`outDir: '../Palimpsest/static'` — every frontend build wipes that directory. Nothing hand-written
may ever live there.

No asset-base-path problem with Shoelace: `src/shoelace.ts:41` calls
`setBasePath('https://cdn.jsdelivr.net/npm/@shoelace-style/shoelace@2.20.1/dist')`, so its icons come
from the CDN.

---

## 6. nginx

```nginx
server {
    listen 80;
    server_name _;
    client_max_body_size 64m;

    # --- the SPA at / ---------------------------------------------------
    location / {
        root /srv/static;              # Vite build output
        try_files $uri @shell;
        add_header Cache-Control "no-cache";
    }
    location @shell {
        root /srv/shell;               # the committed web/index.html
        try_files /index.html =404;
    }

    # --- Django ---------------------------------------------------------
    location /api/  { include /etc/nginx/snippets/proxy.conf; proxy_pass http://api_upstream; }
    # A mistyped /api without the slash would otherwise fall through to @shell
    # and answer 200 with the whole app.
    location = /api { return 404; }

    # /django-admin/, NOT /admin/ -- the Vue router owns /admin.
    location /django-admin/ { include /etc/nginx/snippets/proxy.conf; proxy_pass http://api_upstream; }

    location /django-static/ { alias /srv/django-static/; access_log off; expires 1h; }
    location /media/         { alias /srv/media/; access_log off; }

    # Delete this include, and the file it names, with the frontend's URLs.
    include /etc/nginx/snippets/legacy-aliases-${LEGACY_ALIASES}.conf;
}
```

**The two-root trick is the non-obvious part.** The SPA must be served at `/` — the router is
`createWebHistory()` with no base, and `/logos/palimpsest-menu-icon.svg` is referenced at the site
root in `NavBar.vue:7`, `StudyHome.vue:12` and `StudyWorkspaceView.vue:71`. But `index.html` and the
build output are two *different* directories, because `emptyOutDir` would wipe the shell if it lived
in `static/`, and a single `root` cannot cover both. The named-location `@shell` fallback does both
jobs at once: nginx tries the real file in `/srv/static` first (so `/palimpsest-web.js`,
`/shoelace.css`, `/logos/*` resolve from the build), and anything that is not a file falls through to
the shell — which is simultaneously the SPA deep-link fallback.

**`STATIC_URL = '/django-static/'` is load-bearing.** Django's `collectstatic` output (admin CSS, DRF
browsable-API assets) must not be reachable from `/`, where the Vue build lives — and must not be
`/static/` either, since `Apps/Palimpsest/static/` *is* the Vue build directory and the name
collision would be permanently confusing. nginx serves it via `alias` from a shared named volume,
mounted read-only. Django never serves it and `whitenoise` is unnecessary.

`snippets/proxy.conf`:

```nginx
proxy_set_header Host              $host;
proxy_set_header X-Real-IP         $remote_addr;
proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_http_version 1.1;
proxy_connect_timeout 75s;
proxy_send_timeout    600s;
proxy_read_timeout    600s;   # LLM endpoints are slow and synchronous
```

Milestone 1 has no slow endpoints, but set 600s now — the lesson from the old stack is already paid
for, and `study` will need it.

Minor: `location /api/` is a prefix match and beats `location /`, so there is no shadowing. But a
mistyped `/api` without the trailing slash falls through to `@shell` and returns the SPA with a 200.
Add `location = /api { return 404; }` if that matters.

---

## 7. docker-compose

### Ports — "old + 100"

The old stack occupies 19197, 20301, 20302, 5672, 15672, 5555.

| Service | Host | Container |
|---|---|---|
| nginx (`web`) | **19297** | 80 |
| Django (`api`) | **20401** | 8000 |
| Postgres (`db`) | **20402** | 5432 |

All three live in `Apps/Palimpsest/.env` as `WEB_PORT` / `API_PORT` / `DB_PORT` and interpolate into
`docker-compose.yml`. Publishing the Django port keeps "is it nginx or is it Django?" a five-second
question. Postgres is published per the decision that the environment is safe.

No rabbitmq, no flower, no celery. Nothing in the old code's request path ever dispatched a task —
`grep` for `.delay(` / `apply_async` across the old apps returns **zero** hits. The worker only
polled DB rows for background enrichment, which is not in this milestone.

> **Amended, December 2026.** That paragraph is about what *this* compose file needs, and the second
> sentence is about the old request path. Neither says the old stack had no celery, and it did: a
> celery worker with a Beat schedule, in the old service repo's `tasks.py`, where Beat woke a
> periodic task that polled the job table. The bookkeeping was always in the two tables, which is the
> property §14 inherits. Read as "the old stack had no celery", this paragraph makes that design look
> simpler than it was.

### Services

**`db`** — `image: pgvector/pgvector:pg17` used directly (no one-line wrapper Dockerfile like the old
stack had). Volume `palimpsest-pgdata:/var/lib/postgresql/data`. Healthcheck:

```yaml
test: ["CMD-SHELL", "pg_isready -U \"$$POSTGRES_USER\" -d \"$$POSTGRES_DB\""]
interval: 5s
timeout: 5s
retries: 20
start_period: 20s
```

Note the `$$` escaping — Compose interpolates `$` itself, and a single `$` makes the healthcheck
silently test the wrong user. The old stack had **no healthchecks at all**, only start-order
`depends_on`.

**Put `db` in a Compose profile** (`--profile own-db`). In phase B the database is not in this compose
file at all, and this stops an unused empty Postgres sitting there during the transition.

**`api`** — builds `docker/Dockerfile.api`; `env_file` both env files; mounts `./server:/app`,
`palimpsest-djangostatic:/srv/django-static`, `./media:/srv/media`, `./seed:/srv/seed:ro`;
`depends_on: {db: {condition: service_healthy}}`.

**`web`** — `nginx:1.27-alpine`; mounts the config and snippets read-only, `../Palimpsest/static:/srv/static:ro`,
`./web:/srv/shell:ro`, the django-static volume read-only, and `./media:/srv/media:ro`.

**`runner`** — added December 2026, and the one service with no image of its own: it reuses
`palimpsest-api` with `command: ["python", "manage.py", "run_jobs"]` and
`PALIMPSEST_ROLE: runner`, which makes the shared entrypoint skip `migrate` and `collectstatic`.
Same `env_file` layers and `extra_hosts` as `api`, plus the `runstate` volume for the heartbeat,
which `api` mounts read-only. See §14, where all of it is reasoned about.

Give built services explicit `image:` names, so nothing depends on the compose project directory name
the way the old stack's worker service did (it relied on an implicitly-named image tag with
`pull_policy: never`).

`STATIC_ROOT` goes in the named volume `palimpsest-djangostatic`, not `./server/collected-static`, so
`collectstatic` does not pollute the bind-mounted source tree.

### Entrypoint

The old stack had none — it installed `netcat-openbsd` as if one were planned, then never wrote it.

**Two roles since December 2026.** The runner container runs this same image, and must take the
database wait and nothing after it: two containers running `migrate` means two concurrent migrates
on a cold start, and `collectstatic --clear` would wipe the volume nginx is serving from. A guard on
`PALIMPSEST_ROLE` (default `api`) does it, so the api's path through the file is unchanged and the
boot sequence does not exist in two files to drift apart.

```sh
#!/bin/sh
set -eu

# Bounded wait. Belt and braces alongside condition: service_healthy - the Postgres
# image's first boot runs initdb, briefly accepts connections, then restarts, and
# service_healthy can hand you that window. Fail loudly after ~60s.
#   (a short python psycopg.connect probe; do NOT install postgresql-client into the
#    python image just to get pg_isready)

if [ "${PALIMPSEST_DB_MODE}" = "shared" ]; then
  echo "DB mode 'shared': pointing at the old production database."
  echo "Skipping migrate. This database belongs to the old Django too."
else
  python manage.py migrate --noinput
fi

python manage.py collectstatic --noinput
[ "${DJANGO_DEBUG}" = "0" ] && python manage.py check --deploy --fail-level ERROR
exec "$@"
```

Migrate-on-boot is right for a single-instance personal stack; it is only dangerous with replicas.
Serve mode is one env knob, `DJANGO_SERVE=runserver|gunicorn`, read in the entrypoint — one fewer
file than a `docker-compose.override.yml`.

**Install gunicorn for real and actually use it.** The old project's "gunicorn config present,
gunicorn not installed, `CMD` running `runserver`" is precisely the failure to avoid: a config file
that looks authoritative and has never once executed. `gunicorn` in `requirements.in`,
`gunicorn.conf.py` beside `settings.py`, `DJANGO_SERVE=gunicorn` the default.

---

## 8. Versions and dependency pinning

Python **3.13**, Django **~=6.0.11**, DRF **3.18**, `django-ltree-2`, `psycopg[binary]`, `gunicorn`.

**Django 6.0, not 5.2 LTS and not 6.1**, for two concrete reasons:

- **Production actually runs Django 6.0.8.** Its committed `requirements.txt` pins 5.2.7, but the old
  Dockerfile copies only `requirements.in` and runs `pip-compile` *at build time* — so the lockfile
  is decorative. Migration `0060_book_by_authors.py` is stamped "Generated by Django 6.0.8". In phase
  B both Djangos share one schema, so matching the major version removes a whole class of question.
  **Worth knowing: the old project's pins do not describe the old project.**
- `django-ltree-2`, which `Topic` needs for its ltree `path`, declares support through **6.0 only**.
  6.1 is released but unsupported by that package.

### The rule: the Docker build never resolves dependencies

```dockerfile
FROM python:3.13-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY server/requirements.txt /tmp/requirements.txt
RUN pip install --require-hashes -r /tmp/requirements.txt
COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["gunicorn", "-c", "service/gunicorn.conf.py", "service.wsgi:application"]
```

Three things make this reproducible where the old one was not:

1. **`requirements.txt` is committed**, generated by `pip-compile --generate-hashes requirements.in`.
   The build copies only `requirements.txt` and fails loudly if it is missing, rather than silently
   re-resolving. Regenerate with
   `docker compose run --rm --no-deps api pip-compile --generate-hashes requirements.in`, so the host
   needs no Python toolchain and the output lands in the bind mount.
2. **`--require-hashes`** makes pip refuse anything not fully pinned with a hash — turning "a
   transitive dep got yanked" from a mystery into a build error.
3. **`psycopg[binary]`**, not `psycopg2`. No `libpq-dev`, no `gcc`, **no `apt-get` layer at all**. The
   old Dockerfile used eleven separate `apt-get install` layers and never cleaned the apt lists.

Pin the base image by tag and add the `@sha256:` digest with a comment on refreshing it — one line,
and it is where "updated, but not at any cost" actually lands.

`requirements.in` stays deliberately short: Django, DRF, django-ltree-2, psycopg[binary], gunicorn,
pip-tools. **Nothing else** — no celery, no OCR, no LLM SDKs, no `python-dotenv`.

**Amended, December 2026: `openai` and `markdown` are in.** The two corpus study endpoints ask a
language model, which is the one thing that cannot be done without an SDK; `markdown` renders the
answer server-side, because a stored conversation re-read later should not depend on the frontend's
renderer of the day. Both are reached from one module and nowhere else — later in the same month
that module moved to `service/answering.py`, see §14 — and the `vault/tools/` boundary grep is
unaffected. Still no celery, no OCR, no worker, and no second
provider SDK.

### pgvector stays dormant, but provably present

Enable the extension with stock Django —
`django.contrib.postgres.operations.CreateExtension('vector')` in the initial migration — and add
**no** vector fields. This needs no `pgvector` Python package, and the migration would fail on a
non-pgvector image, so the capability is proven present while staying genuinely dormant. For `ltree`, do **not** add a `CreateExtension('ltree')` of your own: `django_ltree` ships its own
`0001_create_extension` migration that does it. What is needed instead is an explicit dependency on
it, which `makemigrations` cannot infer — `dependencies = [("django_ltree", "0001_create_extension")]`
— because otherwise the ordering is unspecified and a fresh database can try to create the ltree
column before the extension exists.

### Settings bugs from the old project, not to be repeated

- `DEBUG` parsed properly: `os.environ.get("DEBUG", "0").lower() in ("1", "true", "yes")`. The old
  code was `not not os.environ.get("DEBUG", False)`, so **`DEBUG=0` was truthy**.
- `ALLOWED_HOSTS` and `CSRF_TRUSTED_ORIGINS` from env, not a hardcoded `['*']`.
- `SECRET_KEY` from env, no fallback, hard failure when absent and not `DEBUG`.
- **No committed secrets.** The old `testbooks/api/constants.py` holds live-looking OpenAI and
  Anthropic API keys. Not copied here — **and they should be rotated.**

  Where they go instead, settled December 2026: `docker/env/django.secrets.env`, one layer of the
  stack each service reads — base, then `$PALIMPSEST_ENV`, then secrets, then local, later winning
  and **only the base required**. The layering is in `docker-compose.yml` with `required: false`,
  so an absent layer is not an error and a fresh checkout runs with no keys at all. The split is by
  lifetime and audience rather than by subject: the base file is the one that gets copied, read and
  pasted into an issue, which is exactly how a key in it eventually leaves the building.

  `server/service/providers.py` is the **only** thing that reads a key. Everything else asks
  `providers.has('anthropic')`, so a key cannot be logged or serialized by accident, and moving a
  provider to a secrets manager later is one module. Absent is a normal answer and nothing falls
  back. A key of whitespace counts as absent — asserted, because "configured, with a blank
  credential" is the worst answer the module could give, and `ANTHROPIC_API_KEY=` is what the
  example file ships with.

  `manage.py env_report` answers "did my key arrive?" from inside the container, where the merged
  result is the only thing that exists. It prints the last four characters and never the key.

  The `web` service deliberately has no `env_file`: nginx renders its configuration through
  `envsubst`, so its environment is a candidate for appearing in a served file, and
  `NGINX_ENVSUBST_FILTER` is the only thing stopping that. A secrets layer there would put a key one
  typo in a filter regex away from being public.

---

## 9. Filling the database — and why there is no seeder

**Decision (December 2026): `import_old_library` is deleted, not kept.** It worked, and it is
gone anyway, because of what it could never do.

It imported authors, topics and books from three JSON files curled off the old API. That is the
part a payload can describe. It cannot describe the rest: **no whole-book dump exists on the old
side.** Its own `export_books` management command covers books, pages and hOCR and never touches
the logical structure, so there is no file anywhere — and no endpoint — from which the sections,
content blocks, segments, info records, findings or essentials could be reconstructed. A seeder
that fills three tables out of twenty-eight is not a seeding path; it is a thing that makes the
database look populated while the screens that matter stay empty.

So the work splits in two, and the two halves have nothing to do with each other.

### Dummy data, which is this repository's business

```
docker compose exec api python manage.py make_dummy_library [--books N] [--wipe]
```

A small synthetic library: a topic tree, two books, nested sections wired through
`LSContent → TSBlockElement → TSContentArea → Page` so that `pageinfo` resolves, a root segment
per section, processing manifests, digests and outlines, one facet applied per book, one identity
shared between them, and a candidate awaiting review. Enough that every screen renders.

It calls `vault/tests/factories.py`, the same builders the endpoint tests use. One set rather
than two, deliberately: a fixture that drifts from reality then breaks a test, instead of quietly
making the development database unlike anything real.

Two refusals, both first thing and both on purpose:

- **`PALIMPSEST_DB_MODE=shared` is refused outright**, in the manner of the `migrate` override in
  §2 and for the same reason — this command writes, and in shared mode that database is
  production.
- **A database that already holds books is refused** unless `--wipe` is passed. The builders use
  fixed machine names, so the alternative is an `IntegrityError` from somewhere in the middle of
  a build — and the planners keep real test data in these volumes.

### Real data, which is the owner's

The `seed/` folder stays, gitignored, as the place that work will put its files. Nothing in this
repository reads it. Getting the owner's collection across is its own piece of work, the owner
drives it, and it happens when the model set is complete — not before, because until then there
is nothing stable to load into. **The seed data must never be committed**: it is the owner's
private collection, and copyright is the stated reason this system is single-tenant.

## 10. Build sequence

Each phase has a gate. Phases 1–2 are safe against the old server and can bake in production use
before any backend exists.

| # | Phase | Gate |
|---|---|---|
| **0** | Docs: retire the Backend Lock in `CLAUDE.md` / `AGENTS.md`; `.gitignore` additions | nothing to test |
| **1** | Drop `by_author1/2/3` reads from the frontend (4 files) | `npm test` green, `npm run build` clean, **and a week of daily use against the old server** with author grouping verified. The only phase touching production behaviour, so the longest bake. |
| **2** | The switch plumbing: `vite.config.ts` + `package.json` | plain `npm run dev` behaves **exactly** as before; `API_SERVER=new npm run dev` fails to connect — the correct failure |
| **3** | Infrastructure skeleton, no app code | all three services healthy; `/django-admin/` serves a styled login page; `createsuperuser` and admin login work (**this is where you fight `CSRF_TRUSTED_ORIGINS`**); `down && up` idempotent |
| **4** | SPA shell through nginx (`web/index.html` + `npm run build`) | `/` renders the login screen, theme resolved pre-paint, nav logo loads; `/study` deep link returns the shell, not a 404 — proving `@shell`. Login fails; expected. |
| **5** | Models and migrations (+ `admin/`) | `migrate` clean on a **dropped volume** (proves the extension and collation ordering); `\dx` shows `ltree` and `vector`; **`vault_schema_check` reports no absent table and no absent column** — the check that makes phase B possible |
| **6** | Auth: `authtoken`, `ObtainTokenWithStaff` → `{token, is_staff}` | `/api/vault/auth/` returns both keys; then `/testbooks/api/v1/auth/` returns the same — **first proof the rewrite works** |
| **7** | Serializers, viewsets, pagination, ordering, middleware, `compat.py` | all four endpoints answer on both paths; `/topic/?tree=1` returns **roots only** |
| **7b** | `tools/`, then `serializers/`, `views/`, `urls.py` — the rest of the library API | `manage.py test vault service` green; **the two `assertNumQueries` gates hold and do not move when the fixture grows**; the LLM-boundary grep returns nothing but the docstring stating the rule; every one of the six 501 routes answers with its own reason |
| **8** | Dummy data (`make_dummy_library`) | the own database fills; `/django-admin/` opens every registered model; the command **refuses** with `PALIMPSEST_DB_MODE=shared`, and refuses a non-empty database without `--wipe`. There is no seeder — see §9 |
| **9** | Payload parity against the diff harness below | diff empty modulo the documented exclusions, **and the `machine_name` ordering list byte-identical** |
| **10** | Flip, live (phase A) | the §11 checklist end to end, including the revert |
| **11** | **Phase B**: read-only role against production | §11 phase-B checklist |
| **12** | The `study` app: 8 models, the serializers, the viewsets, the one nested route, the six 501s, and retiring `study_references()` | `manage.py test study` green; the table of contents reports real notes at **19 queries** and still 19 on a bigger book; `vault_schema_check` names the seven absent tables and nothing else. See §13 |
| **13** | **Phase B, write**: grant write and sequences, release `default_transaction_read_only` | §11 phase-B-write checklist |

Phase 5's `\dt` check is now `manage.py vault_schema_check`, which does the same comparison for
every table at once and works in shared mode too — see §12.

Phase 7b found three defects by running, all of them the kind a payload diff cannot see:

1. The table of contents cost **one extra query per chapter**, because the tree serializer walked
   `ancestors()` for each section's coded path. The structure view now resolves the whole book's
   coded paths with `paths.coded_path_map` in one query. Caught by the query-count gate.
2. The section payload cost **two extra queries per paragraph**, from `.first()` on each block's
   digest and outline — `first()` adds a slice, which makes Django ignore a prefetch cache. The
   serializer now reads `.all()` and the view prefetches both relations.
3. `ConstantListField` serialized as `null` rather than `[]` — see §4.

The first two are why the gates assert an **exact** number and then assert it again against a larger
fixture. An inequality would not have caught either: going from a constant to one-per-section still
satisfies "fewer than fifty".

**Later, not this milestone:** sweep the remaining ~62 strings into one module, fix the 5 test
assertions, set `LEGACY_ALIASES=0`, confirm nothing 404s, then delete
`docker/config/snippets/legacy-aliases-1.conf`, the `replace()` in `vite.config.ts`, and
`vault/compat.py` in one commit.

---

## 11. Verification

### Payload parity — the most valuable single check

```sh
OLD=http://<old-host>:19197 ; NEW=http://localhost:19297
DROP='del(.page_ranges, .link_sr_workspace, .facet_applications,
          .by_author1, .by_author2, .by_author3,
          .question_answers, .conversations, .studynotes)'

for ep in author/ book/ 'topic/?tree=1'; do
  curl -s -H "Authorization: Token $OLD_T" "$OLD/testbooks/api/v1/$ep" | jq -S "map($DROP)" > /tmp/old.json
  curl -s -H "Authorization: Token $NEW_T" "$NEW/testbooks/api/v1/$ep" | jq -S "map($DROP)" > /tmp/new.json
  echo "== $ep"; diff /tmp/old.json /tmp/new.json | head -40
done
```

- [ ] Differences confined to the deliberate exclusion list.
- [ ] `jq -r '.[].machine_name'` on both book lists diffs to nothing. The list is unpaginated, so
      **order is part of the contract.**
- [ ] `jq 'length'` on `topic/?tree=1` identical — catches the roots-only mistake.
- [ ] Canonical and legacy paths return byte-identical bodies on the new server.
- [ ] `curl -i` on the new server shows `X-Palimpsest-Backend: vault`; the old server shows no such
      header.

Extend the harness to the endpoints phase 7b added — the ones with flags are the ones worth
diffing, because the flags are where a key goes missing:

- [ ] `/book/<mn>/structure/?tree_depth=5&qas=1&conversations=1&studynotes=1&ref_title=1&pageinfo=1&path_coded=1&pm=1`
- [ ] `/book/<mn>/section/<pf>/?sec_info=essentials,findings,pm&cont_info=essentials,findings,emphasis,pm&path_coded=1&pageinfo=1&ancestors=1`
- [ ] `/book/<mn>/section/<pf>/info/`, and the facet, identity and candidate lists.
- [ ] `jq 'length'` on the section list inside `/structure/` identical old vs new — the roots-only
      class of mistake, one level up.

Differences confined to: the three study-reference keys, `articles`, and the documented omissions.

### Query counts — the property a payload diff cannot see

Asserted in `vault/tests/test_api_structure.py`, and the two numbers are exact on purpose.

- [ ] `/structure/?tree_depth=5&pageinfo=1&pm=1&path_coded=1` is **13 queries**, and still 13 for a
      book with three times the chapters.
- [ ] The full section payload is **26 queries**, and still 26 when the chapter has three times the
      paragraphs or four times the findings.

If either number has to change, the question to answer first is whether it grew with the size of
the fixture. If it did, that is the regression, not the number.

### Schema agreement

The gate that makes phase B possible, and the one thing here that can quietly be wrong. See risk 9.

- [ ] `manage.py vault_schema_check` reports **no absent table, no absent column and no
      nullability disagreement**, in own mode and in shared mode.
- [ ] Its "in the database, in no model" list holds only the seven documented omissions:
      `book.by_author1/2/3_id`, `book.link_sr_workspace_id`, `page.link_sr_plate_id`,
      `page.ocr_rawimage`, `searchblock.of_qa_id`. Each is accounted for in `vault/models/`.
- [ ] `\d` on one `path_id` column shows collation `en-natural`, and `\dx` shows `ltree` and
      `vector`.

### Cold start

Note that `manage.py test` creates and migrates a database from scratch, so a green test run is
already a cold-start proof of the migration ordering — the collation before the tables, and the
vector column round-tripping. Do the volume drop anyway, for the entrypoint:

- [ ] `docker compose down -v && docker compose --profile own-db up --build`. **This destroys
      whatever the planners put in the volume** — check before running it.
- [ ] Logs in order: DB wait → `migrate` applying `0001_initial` then
      `0002_structure_and_findings` → `collectstatic` → gunicorn.
- [ ] `/django-admin/` login page, styled, login works.
- [ ] `make_dummy_library` fills it, and every registered model opens in the admin.
- [ ] **The old stack is still reachable on 19197 — run this, do not assume it.**
- [ ] `psql -h localhost -p 20402 …  -c '\dt'` from the host lists the `testbooks_*` tables.

### The flip (phase A)

- [ ] **First, log out.** `localStorage.palimpsest_token` holds an old-server token, and
      `src/router/router.ts` guards on token *presence*, not validity — so you land on `/study`
      believing you are logged in, and every call 401s. **This will be your first confusing failure
      if you skip it.**
- [ ] `API_SERVER=new npm run dev`; log in with the new superuser.
- [ ] Network tab: `/testbooks/api/v1/book/` → 200 with `X-Palimpsest-Backend: vault`. **The flip
      proof.**
- [ ] Study Home populates. Group by author → real names, not "Unknown". Group by topic → the real
      hierarchy, proving the ltree paths survived. Sort by published and title, both directions.
      Topic and author filters narrow the list. The text filter matches title, abbrev, machine name
      and year.
- [ ] Thumbnails render — proving `/media` stayed on the old server.
- [ ] Click a book → `/study/<machine_name>` loads.
- [ ] No `facet-query` console error (the `compat.py` stub).
- [ ] Section views fail with a legible `501 {"error": "not migrated: …"}` — **expected**, and the
      migration-progress indicator rather than a mystery.

### The revert

- [ ] `Ctrl-C`, plain `npm run dev`, log out, log back in with the old credentials.
- [ ] `X-Palimpsest-Backend` **absent**. Sections, findings, study notes, conversations and search all
      work as before.
- [ ] `git diff main --stat` on the frontend shows **only** `vite.config.ts`, `package.json` and the
      four phase-1 files. Zero `.vue` store/composable churn. **This is the "minimal change" proof.**
- [ ] `git revert` of the phase-2 commit alone restores the prior `vite.config.ts`, and
      `npm run dev` still works.

### Built deployment

- [ ] `npm run build`, reload `http://localhost:19297/` — the new stack serves the SPA against itself,
      no Vite involved. Same checklist as the flip.
- [ ] Navigate to `/study/<machine_name>`, press F5. The page returns — proving `@shell`.
- [ ] `static/` contains no `index.html`, and `web/index.html` survived the build.

### Phase B — live production data, read-only first

- [ ] Create a **`SELECT`-only** role on the old Postgres for the new Django.
- [ ] Point `docker/env/postgres.env` at the database endpoint reachable from the API container
      with that role. On Docker Desktop, a host-published database uses `host.docker.internal`
      and its host-published port, not `localhost`; set `PALIMPSEST_DB_MODE=shared` in
      `docker/env/django.env`; bring up **without** `--profile own-db`.
- [ ] The entrypoint prints the "skipping migrate" message.
- [ ] `docker compose exec api python manage.py migrate` — confirm it **refuses** with a
      `CommandError` naming `PALIMPSEST_DB_MODE=shared`, and that
      `manage.py migrate --fake` refuses identically. Then confirm **nothing was created**:
      `SELECT count(*) FROM information_schema.tables WHERE table_schema='public'` against a
      database it has never touched must still be 0. A no-op that *looks* successful is the
      failure mode here, so test the table count, not the exit code.
- [ ] `curl -H "Authorization: Token $EXISTING_OLD_TOKEN" .../api/vault/book/` with a token **already
      issued by the old server** returns the real library. This proves the shared
      `auth_user`/`authtoken_token` tables work — i.e. that skipping the custom user model was right.
- [ ] Payload parity harness again, old vs new, against the **same** database: same books, same ids,
      same count.
- [ ] Flip the frontend and confirm Study Home shows the real library. **Do not** clear
      `localStorage` this time — the token working is the test.
- [ ] The old server on 19197 is unaffected throughout.
- [ ] `updateBook()` PATCH returns 500 — expected; it confirms the role really is read-only.
- [ ] With the study app in place, a note list reads back the owner's real notes, and creating one
      returns 500 — the same confirmation from the other side of the API.

### Phase B — granting write

The SQL is in `Apps/Palimpsest/README.md`. These are the things to check after running it, in the
order that distinguishes the three ways it goes wrong.

- [ ] `SHOW default_transaction_read_only` as that role is `off`. Until it is, every write fails
      with a message about the transaction and nothing about privileges, which reads as a failed
      grant and sends you back to the `GRANT` statements.
- [ ] `PATCH /api/vault/book/<mn>/` returns 200. That is `UPDATE` only, and it passes **without**
      any sequence grant — so it is not sufficient on its own.
- [ ] `POST /api/study/study-notes/` with `{"title": "..."}` returns 201. This is the one that
      needs the sequences, because an `INSERT` is the only statement that touches one. A 500
      naming `permission denied for sequence teststudy_studynote_id_seq` means step 3 of the SQL
      was skipped.
- [ ] The note comes back from `GET /api/study/study-notes/` **owned by the account that made it**,
      and a second account does not see it. In shared mode that is the production `auth_user` table
      doing the scoping, which is the thing worth proving once.
- [ ] `PATCH` the note's title, then confirm its references are untouched. The nested-reference
      contract (absent means leave alone, `[]` means delete) is tested in `study/tests`, but this
      is the first time it runs against rows somebody cares about.
- [ ] Delete the note, and confirm its references went with it and the book did not.
- [ ] Django admin login works at `/django-admin/` — it writes `django_session`, so this is the
      second thing the grant unblocks.
- [ ] `manage.py migrate` **still refuses**, and so does `--fake`. Granting write changes nothing
      about DDL, and this is the one guard now standing between this backend and the schema.
- [ ] `manage.py vault_schema_check` still reports no disagreement, and its "tables no model names"
      list still holds exactly the seven study tables of §13 and nothing new.
- [ ] The old server on 19197 is unaffected throughout, and its own study screens still work on the
      same rows.

---

## 12. Risks — the ones that will actually bite

1. **Phase B points at production.** The three safety layers (the `migrate` override, the entrypoint
   skip, the read-only role) are not optional and the read-only pass comes first. The one
   unrecoverable mistake is `migrate --fake` against that database: it corrupts the migration state
   phase C depends on. The real hazard is a *silent* fake-apply rather than a loud one — see the
   warning in section 2 about `allow_migrate()`, which was tried here and produced exactly that.
   **Test any such guard by table count, never by exit code.**
2. **Stale token after the flip.** Highest-probability first failure; see the flip checklist. Longer
   term, have `apiFetch` call `logout()` on a 401, or namespace the `localStorage` key per backend.
3. **`CSRF_TRUSTED_ORIGINS` and the admin.** Django admin login behind a reverse proxy on a
   non-standard port fails with "CSRF verification failed" until this holds the exact scheme+host+port
   the browser used. Django's admin is not proxied by the Vite dev server, so the origins that matter are `http://localhost:19297` (through nginx) and `http://localhost:20401` (direct). The single
   most common first-hour failure of this exact setup.
4. **Explicit-PK inserts leave the sequence at 1.** Silent until the first record created without
   one. It was the deleted seeder's job to reset the sequences; whatever eventually loads the
   owner's real data inherits that job, and inherits this failure mode with it.
5. **ltree label characters.** A label may hold only word characters, so one hyphen or space in a
   path aborts a load mid-flight — and `LSSection.path` is **globally unique**, not unique per
   book, so a fixture or an ingest that writes a human-readable root works for exactly one book
   and then collides. Production numbers its roots `0`, `1`, `2` … across the whole table. See the
   module docstring of `vault/models/structure.py`: the `path` column and the `path_full` column
   do not even look alike.
6. **`?tree=1` returning all topics instead of roots only.** Does not error — silently produces a
   topic list with every node repeated once per ancestor. Caught only by comparing lengths.
7. **Compose project-name collision.** Without an explicit `name:`, Compose derives the project name
   from the directory. If the old stack's directory is also called something that collides, the two
   stacks share container and volume namespaces. Set `name: palimpsest` at the top of
   `docker-compose.yml`. **Port separation does not protect you from this.**
8. **Bind-mount UID mismatch.** Running as a non-root user with `./server:/app` is fine on Docker
   Desktop for Mac and breaks on Linux. Either `--build-arg UID=$(id -u)` or accept root in this
   household stack — but decide deliberately, because the symptom (`collectstatic` permission denied)
   appears at entrypoint step 4 and looks like a Django problem.
9. **Production schema drift is invisible until it bites — settled, December 2026.** The suspicion
   was `Topic.library_code`, which `0043_findings_phase1.py` created NOT NULL while the model
   source said `null=True`. It is **not** drifted: `0048` made it nullable afterwards. The lesson
   stands even though the example dissolved, because reading only one migration is exactly how
   that wrong conclusion was reached — `LSSection.path_id` and `LSContent.path_id` look like
   `varchar(10)` if you read `0024_collation.py` and stop, and `0027` widens both to 50.

   So: the end state was derived by replaying all 63 of the old migrations, then **compared
   column for column against both live databases at once** — production and a fresh own-mode one,
   via `information_schema.columns`. The two agree on every table, column, type, length,
   nullability and collation; the only differences are the seven columns listed as deliberate
   omissions in `vault/models/`. That comparison needed both databases up, which shared mode
   cannot give you, so it is now a command instead:

   ```
   docker compose exec api python manage.py vault_schema_check
   ```

   Read-only, three SELECTs, safe in shared mode, and it reads table names out of the app registry
   so it survives the phase-C rename to `vault_*` without an edit. Run it after touching any field.
10. **Phase C inherits index names from before two renames, and Django does not know.** Production's
    indexes on tables this app also has are identical in definition and **different in name** in
    five places, because Postgres keeps an index's name through `ALTER TABLE ... RENAME`:

    | production | what this app generates | why |
    |---|---|---|
    | `testbooks_uniqueentity_pkey` | `testbooks_foundidentity_pkey` | `UniqueEntity → FoundIdentity` (old `0043`) |
    | `testbooks_findingcontext_is_facet_id_…` | `…_of_facet_id_…` | `is_facet → of_facet` (old `0046`) |
    | `testbooks_foundidentity_is_facet_id_…` | `…_of_facet_id_…` | same |
    | `testbooks_findingoccurrence_of_candidate_id_…` | `…_of_context_id_…` | `of_candidate → of_context` (old `0049`) |
    | `testbooks_facetquery_machine_name_*_uniq` | `…_key` | Postgres named ours, Django named theirs |

    Harmless in shared mode and harmless for reads and writes forever: Django finds an index by
    introspecting the columns, not by name. It bites exactly once — the first time a migration here
    tries to **drop or alter** one of those five, after a phase-C `pg_dump` restore, because the
    name it goes looking for is not the name that is there. The GIN and HNSW index names, which
    matter more often, do agree: they are spelled out explicitly in the models rather than left to
    be derived.
11. **`--require-hashes` is strict by design.** The first `pip-compile` run will likely need
    `--allow-unsafe` for `pip`/`setuptools`, and any dep without a wheel for the platform fails hard.
    That strictness is the feature — expect a fight on the first run rather than at 2am later.
12. **`title` is the one unguarded read** (`bookGrouping.ts:102`). Non-nullable, non-blank, enforced on
    import.
13. **The aliases outliving their welcome.** Mitigated structurally by the `LEGACY_ALIASES=0` kill
    switch, which makes "is the sweep complete?" runnable rather than an opinion, and by keeping all
    stubs in `vault/compat.py` — so the end of the migration is three file deletions in one commit.
14. **`django-ltree-2` is a small, quiet package** and the reason Django is pinned to 6.0. If it
    misbehaves, the fallback is a self-FK `parent` plus a materialised `path` `CharField` — **but note
    that in phase B the live `testbooks_topic.path` is a real `ltree` column, so that fallback is only
    available from phase C.** Settle this early; it affects `0001_initial`.
15. **`emptyOutDir: true` wipes `Apps/Palimpsest/static`** on every frontend build. Nothing
    hand-written may ever live there — hence `web/`.
16. **The old backend's filesystem path and hostname must never be written into this repository** —
    not in a comment, a doc, or a commit message. Use `<old-host>` placeholders; `.env` is gitignored.
17. **The sequence grant, which is the write phase's one quiet failure.** Every `SELECT` and every
    `UPDATE` works without it; only an `INSERT` touches a sequence. So a half-granted role passes the
    whole read checklist, passes `PATCH /book/<mn>/`, and then answers 500 on the first note anybody
    writes, with a message about a sequence that looks nothing like a privilege problem with a table.
    `default_transaction_read_only` is the same class of mistake one layer up: it outranks every
    grant and fails with a message about the transaction. Test an `INSERT` specifically — see the
    phase-B-write checklist in §11.
18. **A `Prefetch` object handed to two querysets.** `vault/studyrefs.py` builds the same three
    prefetches for the book and for its sections, and builds them **twice** rather than once and
    shared, because Django rewrites a `Prefetch` in place while resolving it. Sharing one appears to
    work on a small fixture and goes wrong where it is hard to see. The builder is a function for
    exactly this reason; call it again rather than reusing its result.

---

## 13. The study app

Landed December 2026, after phase B's read-only pass. It is the last of the old server's API that
the Vue app needs: `study/urls.py` had been a 501 catch-all, so every `/teststudy/api/v1/...` path
the app sent answered 501, and that surface is almost entirely writes — which is why it waited for
write access.

### What was carried, and the scope rule that decided it

**Only endpoints the Vue app actually calls.** The rest of the old server's API — pen annotations, a
note's saved search hits, and on the library side `book/<mn>/page/<name>/`, `search/`, `search-ai/`,
the three sentence endpoints and the Wikipedia and Wiktionary lookups — belonged to a C++/Qt iPad
client whose future is open. Checked against the Vue source, that rule turned out to cost `vault`
nothing: those nine library endpoints have **zero call sites** in the app.

Eight models: `StudyNote`, `StudyNoteRef`, `AnnotationPurpose`, `Conversation`, `ConversationTurn`,
`ConversationRef`, `QuestionAnswer`, `QuestionAnswerRef`. Every one has an endpoint behind it;
nothing was carried on spec.

**Seven of the old app's fifteen are deliberately absent**, and `study/models/__init__.py` gives the
reason for each. In summary: `PenAnnotation` anchored a highlight to a range of hOCR word ids, which
do not survive a re-OCR, so the anchor is unmaintainable by construction and the replacement will
key on the quoted text (`vault/tools/curation.py` already locates a fragment allowing for small
edits); `NoteSearchHitSimple` is unlikely to survive in that shape; the two quiz models and the
three `BackgroundQuery*` models need a language model or the worker and had no API even on the old
server.

**Nothing was thrown away.** In shared mode this backend issues no DDL at all, so those seven tables
keep every row — they are simply not described from here. When the modern anchoring arrives, and
when the agents and quizzes are revisited, those tables are the source material to adapt. A
by-product worth keeping: `vault_schema_check` now reports **tables in the database that no model
names**, with the prefixes derived from the models' own `db_table` values, so the decision is
re-stated by a command on every run instead of living only in a docstring.

### Three things that are design, not transcription

- **The soft coordinate is the durable half.** Every reference into the library is nullable and
  `SET_NULL`: deleting a book empties the foreign keys and leaves `in_book_mn` / `in_section_pf` /
  `in_block_pi` intact, which is what a reconciler re-resolves from. Asserted in
  `study/tests/test_models.py`, because turning one of them into a `CASCADE` is a one-word edit that
  no payload diff would catch. See `FutureArchitectureDossier.md` section 0.
- **`references` absent and `references: []` mean different things.** Absent means "do not touch
  them", which is what a PATCH of a title sends; `[]` means "there are none now", and deletes them.
  Reading a missing key as an empty list would drop a reader's references every time they renamed a
  note. The reconciliation — update what came back with an id, create what came back without, delete
  what did not come back — is one mixin in `study/serializers/references.py` rather than the old
  server's three identical copies.
- **`owned_by` is read-only on all three owned resources.** The old server's `'__all__'` serializers
  let a client hand its own note to another account. The key is still served, so the payload is
  unchanged; only the write is gone.

### The six 501s

`ask/corpus/`, `converse/corpus/`, `conversation/<id>/turns/`, `conversation/<pk>/condense_context/`,
and the two `conversation-turn/<pk>/summarize_*` actions. Each carries its own reason, in the manner
of the library's six: a reader who presses "condense" learns that condensing needs a model, not that
the endpoint is missing.

**All six are implemented as of December 2026, and none is a placeholder any more.** They are the
only model calls in this backend, and every one of them goes through the single module that names
a provider — `study/tools/answering.py` when these six were built, `service/answering.py` from later
the same month, when the library needed it too (§14). With no key configured each answers the same 501, with the
same sentence, so a fresh checkout behaves exactly as it did — and in all six the key is checked
*before* the request is judged, because with no key nothing can be answered whatever the request
said.

`ask/corpus/` and `converse/corpus/` are where the graph methodology lands: the request body is an
operator graph, the engine completes it where the dialog left the steps out, and the result is
materialised into stamped snippets before a model sees it. See
`Documentation/Planning/GraphMethodology.md`, sections 5 and 7.

The other four are `study/views/conversations.py`, with their prompts in `study/tools/summaries.py`
— carried over close to word for word, because the difference between a telegram-style caption and
a paraphrase is the whole reason a caption is generated at all. Three decisions in them are worth
knowing:

- **Continuing a conversation replays the whole of it** — material, every turn in order, then the
  new question — which is what makes an answer follow from what came before, and why condensing a
  context exists at all.
- **A turn carries the conversation's graph forward rather than re-running it.** Re-evaluating could
  answer from a library that changed under the conversation; a reader who wants different material
  starts a new one.
- **A caption writer that gets an answer in the wrong shape saves nothing and answers 502.** The
  request was fine and this backend was fine; a half-written caption would leave the reader unable
  to tell by eye which field was the model's and which was their own.

**No test may reach a provider.** `study/tests/provider.py` is how: the configured state is set
through the real setting rather than inherited from the machine, and a mixin makes building a client
raise, so a test that forgets to stub an answer fails instead of quietly spending a request. That
rule was written after a key arrived in the container and a 501 test started answering 200 — which
means a real request had been sent.

### One frontend defect found on the way, and fixed

`src/components/studynotes/SectionNoteView.vue` filtered the note list with `in_book_mc=` — a typo
for `in_book_mn`. DRF ignores an unknown query parameter, so the filter had never applied and that
view listed every note the reader owns rather than the ones on the book in front of them. The old
server behaved the same way, so it was not a regression; the backend implements `in_book_mn` and
`in_section_pf`, as the old one did, and nothing was bent to accommodate the typo.

Fixed on the frontend rather than worked around here, and the query string is now built with
`URLSearchParams` — `machine_name` was being interpolated raw while `path_full` was encoded, which
is the same bug waiting for the first awkward name.

That fix leans on a property the server has to keep, so it is now asserted:
**both halves of the coordinate must match on the same reference.** One `filter(book, section)` call
spans a single reference row; `filter(book).filter(section)` would let each lookup find its own row
and report a note as belonging to a section it says nothing about. The two read identically until a
note has two references, so `test_both_halves_have_to_match_on_the_same_reference` builds exactly
that note — right book with the wrong chapter, right chapter in the wrong book — and was confirmed
to fail against the chained version.

### What it retired

`study_references()` in `vault/compat.py`, which answered the three keys on `Book` and on every
section with `null` or `[]`. They now report real material, through `vault/studyrefs.py` — the only
place `vault` reaches into `study`, and it does so with function-local imports so the module-level
dependency arrow still points one way.

The cost is bounded and asserted: the full table of contents with the three study flags is **19
queries**, 13 for the tree plus three prefetches for the book and three for the sections, and the
test asserts 19 again on a book with three times the chapters. Serializing those keys without the
view's prefetches is one query per section per kind, and a two-chapter fixture would not show it.

---

## 14. The runner

Planned December 2026. **Steps 1 to 4 and step 6 of the build order below were built the same
month**, and this section has been amended where the design met the code rather than rewritten
afterwards: the loop, its watchdogs and its container are in
`Apps/Palimpsest/server/service/runner/`, the two slice sources that give it something to do are in
`vault/runner/`, and identity scanning runs end to end. **Step 5 began on 27 December 2026**:
`section_essentials` is the first of the six gather-info phases and is walked by the runner, so a
gather run that asks for section essentials is now done rather than queued. The other five are the
bulk of the generating code and are still queued, which the source reports once per phase.

Each heading below says, where it matters, what the design said and what building it changed. Two
things changed enough to be worth reading before the surrounding prose: the progress fingerprint is
**per goal** rather than one tuple (failure mode 4), and a slice has **three outcomes** rather than
two, because the identity scan deliberately consumes nothing on some ticks (the same heading) — and
the first gather-info phase then needed the same third outcome, which is in step 5.

### First, a correction to §7

§7 says "No rabbitmq, no flower, no celery" about what *this* compose file needs, and that stands.
The sentence after it — that nothing in the old code's request path dispatched a task, zero `.delay(`
and `apply_async` hits — is also true, and it is **not** the same claim as "the old stack had no
celery". It did: a celery worker with a Beat schedule, in `tasks.py` of the old service repo. Beat
woke a periodic task that polled `testbooks_backgroundjob`; the request path never enqueued
anything. Both halves matter, and reading the first as the second is what makes the old design look
simpler than it was.

So the bookkeeping was always in the two tables, and that is the property this migration inherits.

**And it was four periodic tasks, not one.** `run_gather_info_record_jobs` is the one this section
was written around, but `testbooks/tasks.py` also had `run_match_identity_jobs` and
`run_translation_jobs`, and `teststudy/tasks.py` had `check_for_background_queries`. Of those:

  * **Identity scanning is a live second tenant**, and the design below had to grow for it. It is
    the best fit of the four — it was *already* a bounded slice round-robined on `last_sliced_at`,
    which "Slices, not run the job to the end" cites as its own precedent — but it is also where
    both of this section's corrections come from.
  * **The study background queries are retired.** `study/models/__init__.py` records
    `BackgroundQueryAgent`, `BQAAttachedAgent` and `BackgroundQueryJob` as not migrated, so there
    is nothing for a fourth slice source to poll.
  * **Translation is out of scope**, and not merely unbuilt: there is no `libre` module in this
    backend, no frontend button, and `run_translation_jobs` was not a slice at all — it translated
    a whole section to completion with no cursor, which the slice deadline would kill mid-section
    with nothing to resume from. The `TRANSLATE` goal exists in the model; if it is ever wanted,
    it needs cutting into slices first, not a runner change.

The priority between them was implicit in the old stack and is explicit here — see "Priority, and
the yielding that Beat gave for free" below.

### The queue is the job table, so there is nothing to dispatch

Celery, and every framework shaped like it, solves *dispatch*: a request says "do this later" and a
broker carries the message. Nothing here has ever dispatched. `BackgroundTask` / `BackgroundJob` is
already durable, already inspectable in the admin, already survives a crash, and is already what
`active_background_task/` reports from. A broker beside it would be a second place to ask what the
system is doing, with the honest answer still only in the rows.

Django 6.0, which this is pinned to, does ship `django.tasks` — but with backends meant for
development and testing and **no worker**. Adopting it would mean writing the runner anyway, and
gaining a dispatch API that this design does not use. The scheduler packages (`django-crontab`,
`django-apscheduler`, `django-q2`) solve the half of the problem that the next heading removes.

**Decision: a plain polling loop in a container of its own. No broker, no scheduler, no second image.**

### No clock, so no overlap

A scheduler fires on a clock whether or not the last firing finished, which is where "it ticks every
20 seconds and a tick takes 90" comes from. A loop has no clock:

```
forever:
    did_work = one_slice()
    if not did_work:
        sleep(IDLE_SECONDS)
```

While there is work it never sleeps, so nothing can stack up and there is no overlap to guard
against. It sleeps only when idle — which is exactly the case where latency from pressing the
button to seeing the job picked up matters, and exactly the case where there is nothing to collide
with. The poll is one indexed query, so `IDLE_SECONDS = 20` is conservative and 5 would cost
nothing.

`LISTEN`/`NOTIFY` would make a new job start instantly rather than within one idle period. Not worth
the connection handling for a button a human presses and then walks away from. Recorded so it is not
rediscovered as an idea.

### Priority, and the yielding that Beat gave for free

One loop has to choose between the tenants, and the old stack's choice was mostly implicit: three
periodic tasks, one worker at `--concurrency=1`, whoever's tick came up. Only half of it was
written down, and that half is the important one — a guard at the top of `run_match_identity_jobs`
that returned early while **any** unfinished gather-info or translate job existed, with the comment
that a background hunch must never delay the work someone asked for and is waiting on.

So priority is data here. `PALIMPSEST_RUNNER_SOURCES` is an ordered list of dotted paths, highest
first, and a source may additionally declare `yields_to`: not "after you" but "not while you have
anything outstanding at all". The distinction matters because a slice is a model call long — an
identity scan that takes one slice between two gather-info phases still delays the gather by that
call. The order is gather-info first, identity scanning last, with scanning yielding to it.

`service` owns the loop and the registry, and resolves those paths at startup; it imports neither
app. That is also why the runner lives in `service` rather than `vault`: `vault` may not import
`study`, so a runner owned by `vault` could never host a study tenant without breaking the one-way
arrow, while one owned by `service` imports neither and asks for its sources by name.

### Slices, not "run the job to the end"

The loop could take one job and run it to completion. It takes a slice instead, and all four
reasons are already in the models:

- `BackgroundTask.last_sliced_at` exists to round-robin fairly, so a long book does not starve an
  identity scan.
- A stop or a container restart lands between slices rather than mid-chapter.
- The pyramid phase recomputes its itinerary from the live tree every tick by design — `PyramidWalk`
  deliberately keeps no cursor, because the tree can change under a run.
- `MAX_STEP_ATTEMPTS` bounds retries per step *per run*, which needs a tick to count against.

And slices are what make the info pane show movement rather than a frozen pane for twenty minutes.

### A process, not a thread

Not a thread inside gunicorn. `service/gunicorn.conf.py` runs several workers and recycles them, so
an in-process thread means N runners racing over one job table and a job dying mid-call on every
recycle. A separate service in `docker-compose.yml`, from the same `palimpsest-api` image with a
different `command:`, costs one stanza — and gives `docker compose stop runner` as the off switch,
which is the control that matters when each slice spends money.

```yaml
  runner:
    image: palimpsest-api        # same image, different command
    command: ["python", "manage.py", "run_jobs"]
    restart: unless-stopped
    environment:
      PALIMPSEST_ROLE: runner    # skips migrate and collectstatic; see below
    stop_grace_period: 90s       # long enough to finish a slice and let go
    # env_file, extra_hosts and the ./server mount exactly as `api`
    volumes:
      - ./server:/app
      - ./media:/srv/media
      - runstate:/srv/run        # the heartbeat; see below
```

**Built December 2026, and four things the stanza above did not foresee.**

*A management command is the normal container command for a Django worker.* `qcluster`, `rqworker`
and `process_tasks` are all exactly this, and celery is the odd one out in shipping a binary of its
own; `manage.py` has already loaded settings, applications and connections, which a bare script
would have to reproduce with `django.setup()`. So `service/management/commands/run_jobs.py` is the
entry point and is deliberately thin — everything testable lives in `service/runner/`.

*The runner is PID 1, and the kernel does not apply a signal's default action to PID 1 unless a
handler is installed.* `entrypoint.sh` ends in `exec "$@"`, `BaseCommand` installs no handlers, so
`docker compose stop runner` — the off switch this heading calls the control that matters — would
have been ignored for the whole grace period and then become a SIGKILL mid-slice. **The fix is in
the Python, not the shell**: the loop installs a SIGTERM handler that sets a flag, finishes the
slice, releases the lock and exits 0. The `exec` is right and must stay; a shell left as PID 1
would swallow the signal instead. Measured: `docker compose stop runner` returns in under a second.
Also why the loop sleeps in one-second pieces rather than one call — under PEP 475 a handler that
only sets a flag does not interrupt `time.sleep`, so a whole idle period would outlast Docker's
default ten-second grace.

*The shared entrypoint had to learn there are two roles.* It runs `migrate` and
`collectstatic --clear`, and a second container doing both means two concurrent migrates on a cold
start and a `--clear` against the volume nginx is serving. `PALIMPSEST_ROLE` (default `api`) guards
it: the runner takes the `dbwait` half and skips the rest. A guard rather than a second entrypoint,
so the boot sequence does not exist twice and drift once — and the api's path through the file is
unchanged.

*And `/srv/run` has to exist in the image, owned by `app`.* Docker seeds an empty named volume from
the image's own directory, ownership included; with no such directory behind it the volume is
created owned by root and the first heartbeat fails with `Permission denied`. It is in the same
`mkdir -p`/`chown` as `/srv/django-static` and `/srv/media` for exactly that reason.

### Exactly one runner, and the trap in enforcing it

Two runners over one job table would double every model call. `pg_try_advisory_lock(<key>)` at the
top of the loop makes "exactly one" an assertion rather than a convention, free, with Postgres
already there and no table of its own.

> **A session-level advisory lock dies with its connection, silently.** Django reconnects
> transparently, so a dropped connection leaves the loop running with no lock and no error anywhere.
> Re-assert and verify the lock **every tick** — cheap — and exit when it is not held, rather than
> taking it once at startup and trusting it for the life of the process.

**As built, the order of those two words matters.** `assert_sole_runner()` *asks* `pg_locks` whether
this backend still holds the lock, and only tries to take it when it does not. Trying
unconditionally would be wrong in a way that looks right: the same session may take the same key
many times, each acquisition needing its own release, and balancing that count across a reconnect is
a counting problem with a silent wrong answer at the end of it. Asking first makes the tick
idempotent, and makes a re-acquisition mid-life *visible* — it is logged as a warning, because
between the dropped connection and that tick the lock was held by nobody.

Two int4 keys, `(20401, 1)`, rather than one int8, so the `pg_locks` query can compare against the
pair directly instead of shifting a bigint apart. A second runner exits 3 and names the lock; that
is verified against a real database in `service/tests/test_runner_loop.py` and in the container.

### Resilience: four failure modes, four different answers

`restart: unless-stopped` only answers the first of them.

**1. The process crashes.** Docker restarts it; the cursors are durable; the next tick resumes. This
one is genuinely free, and it is the only one that is.

**2. The process hangs.** A socket read with no timeout, a deadlock, an infinite loop inside a
slice. Docker sees a container that is up and does nothing. Two parts:

- *A slice deadline.* `signal.alarm(SLICE_BUDGET_SECONDS)` at the start of a slice, cancelled on
  return. The loop is single-threaded and is the main thread, which is the only place `SIGALRM` can
  be handled — it fits this design and would not fit a threaded one. A handler that raises
  propagates out of a blocked syscall (PEP 475), so it reaches the network reads too. The raise
  counts against `MAX_STEP_ATTEMPTS` like any other failure.
- *A heartbeat.* One `write` of a timestamp per tick to `/srv/run/runner.heartbeat`, with the
  container's own healthcheck reading its mtime.

> **Docker does not restart an unhealthy container.** Only Swarm acts on a healthcheck. So the
> healthcheck is for the human and for the API's report, and **the recovery is the process killing
> itself**: if the loop finds its own heartbeat stale — which a wedged tick cannot write — it exits
> non-zero and `restart: unless-stopped` does the rest. A watchdog that depends on the thing it
> watches to act on its finding is not a watchdog.

Mount `runstate` into `api` read-only, and `/api/health/` can report when the runner last ticked.
That is the one place a person will look.

**3. A slice that always raises.** Already solved: `MAX_STEP_ATTEMPTS = 3` skips the step for this
run and leaves the manifest flag unset, so a later run picks it up again.

**4. A slice that never raises and never progresses.** The expensive one, and the one the loop above
makes *worse* than a hang: a slice that reports work done spins with no sleep, burning a model call
per iteration for as long as nobody is watching. Nothing in the current code guards it.

The guard is a **progress fingerprint**: a cheap tuple taken before and after each slice. A slice
that claims work with the fingerprint unchanged is a no-progress tick; after three consecutive ones
on the same subject, record that it was given up on — **not** `stopped_at`, which only means the
slice was released; see "What the pane must be able to say" below — log why, and move on.

> **The pyramid phase breaks a naive fingerprint.** A down step writes a digest and changes nothing
> in the cursor — the itinerary shrinks in the live tree, which is exactly the design. So the
> fingerprint must carry a term the pyramid moves: the identity of `PyramidWalk.for_root(...)
> .report()["next_step"]`. Without it the watchdog stops the pyramid phase on its third step, every
> time, and the symptom looks like a stuck job rather than a wrong watchdog.

**Amended December 2026: there is no single fingerprint tuple, because there is more than one
tenant.** The design named one — phase, `len(remaining_facets)`, `len(remaining_blocks)`,
`sum(pyramid_attempts.values())` — and every term in it is gather-info's. Not one of them moves when
an identity scan does a slice: `build_dossier` moves only the task's phase, and `compare` moves only
the candidate verdicts. That is the pyramid trap again, same shape, second tenant — the watchdog
would abandon **every** scan on its third slice, and the symptom would again look like a stuck job.

So the fingerprint is a method on the subject, and each goal supplies its own terms:

  * *gather-info job*: phase, the two cursor lengths, the attempt total, the pyramid's next step,
    and — added when the first phase was actually walked — whether the job is finished.
    `section_essentials` keeps no cursor and is the last phase of most plans, so the slice that
    does its work advances nothing the first five terms can see: the phase name stays put and
    `advance_phase` finishes the job instead. Nothing is abandoned for it, because a finished job
    is filtered out of the poll and never gets a second slice, so no strike can follow the first.
    The term is there because a fingerprint blind to a phase's most productive slice is the shape
    of both mistakes this heading records, and because it costs nothing.
  * *match-identity task*: `phase`, `frontier.radius`, `frontier.exhausted`, the sum of
    `len(remaining_context_ids)` across its unfinished jobs, and the count of candidates still at
    `TRIAGE`/`PENDING` — that last term is what a compare slice moves and nothing else does.

A fingerprint that cannot be taken at all (it raised) counts as neither progress nor stillness.
Guessing either way is worse than not knowing, so the strike is simply not recorded.

**And a slice has three outcomes, not two.** `one_slice()` returning a boolean was enough for a
pipeline whose slices either progress or raise. `_slice_match_identity` has paths that deliberately
consume nothing and ask again next tick: a model refusal during triage leaves the whole batch on the
cursor, because dropping it would silently lose a chapter. **Under Beat those paths waited an
interval; under a loop that only sleeps when idle they would spin immediately, having already paid
for a call.** The clock this design removes was doing load-bearing work for the scan, which is the
one place removing it is not free. Hence `DEFERRED` beside `WORKED` and `NOTHING`: work exists,
nothing was consumed, so the loop sleeps *and* records no strike. The slice source also stamps a
`retry_not_before` in its own status JSON, so one sick identity does not re-ask every idle period —
a key, not a column.

**5. A crash loop.** Job crashes the runner, Docker restarts, same job, same crash. Count resumes
per job and stop a job that has been resumed more than three times. See the storage note below.

**6. A spend ceiling.** The honest dead-man switch for the actual risk, which is money rather than
time: a cap on model calls per hour, from the environment, enforced in the loop and logged when it
bites. Held in process memory, which means a crash loop resets it — stated rather than solved, and
the reason 5 is on this list.

### The watchdog gets no new table

**Except the one it got.** `stopped_reason` is a column, and §2 now records how a column is added
during phase B: from the old project, which owns the schema, with a mirrored migration here. That
route was opened deliberately and for this field; it is not a general licence, and everything below
still holds for the rest of the watchdog's bookkeeping.

Phase B blocks all DDL from *this* side, so until phase C **no model can be added for any of this**.
That is not a restriction to work around; it shapes the design:

- The heartbeat is a file on a volume, not a row. It wants no transaction, no migration and no
  schema.
- The resume count and the no-progress count go into the existing `gather_info_status` JSON, whose
  real shape `BackgroundJob.JobGatherInfoStatus` already documents. Adding a key is not DDL.

  > **As built, only the resume count is in the JSON.** The no-progress strikes are in process
  > memory — a bounded map from subject key to strike count, the least recently touched forgotten
  > first — because they are only ever read three ticks apart by the process that wrote them, and
  > writing a row for each would put a transaction in the middle of the guard against a job that is
  > already misbehaving. The cost is that a restart forgets them, so a no-progress job gets three
  > more slices after a restart. That is the right trade while the strikes are cheap and the
  > restarts are rare, and it is a counter, not a decision: `stopped_reason` is still durable.
- Before writing an unknown key there, confirm the old worker's own pydantic model ignores extras
  rather than rejecting them — pydantic v2 ignores by default, but the old model may set
  `extra="forbid"`. It only matters if the old worker is ever booted against the shared database
  again. **Moot, December 2026**: the old worker is switched off for good once this runner does the
  work, with no period in which both walk the same tables, so nothing of ours will ever be read by
  its models. Left here as a closed question rather than deleted, because "did anyone check?" is
  exactly the thing that gets asked twice.

### What the pane must be able to say — and the column that lets it

**`stopped_at` does not mean "abandoned", and the sentence above that said to set it was wrong.**
The frontend has carried the real meaning all along: `utils/backgroundJobs.ts` reads
started-and-stopped as *"a thread picked the job up and released it again without finishing: more
work remains, but nothing is running"*. Stopping is simply what releasing a slice does. So a job
waiting for its next slice and a job the runner has given up on carry **the same two timestamps**,
and no arrangement of them can tell the two apart.

That makes the reason field load-bearing rather than decorative: it is not an annotation on a stop,
it is the only way the state can be expressed at all.

**Decided, December 2026: `BackgroundJob.stopped_reason`.** A nullable `CharField` with a slug
vocabulary, null for every ordinary release and on every row the old worker left behind — so null
reads as "nothing claims this job was given up on", which is also the honest answer for the old
rows. Two values, because only two things stop a *job*: `no_progress` and `resume_limit`. A step
that exhausts `MAX_STEP_ATTEMPTS` is skipped rather than fatal, and the slice deadline and the spend
ceiling act on the process, not the job. Django does not enforce choices in the database, so adding
a value later is a model-only change — which is the whole reason it is a slug and not an integer.

The pane gains a fifth job state, `abandoned`, derived from the reason rather than from timestamps,
with its own glyph and `describeStopReason()` to say the slug in words. An unknown slug is shown as
itself: the server owns that vocabulary, and a reason the frontend has not heard of must still reach
the screen.

A key in the status JSON was the alternative, and it was declined. The runner is going to be the only
writer of that JSON, and burying a durable fact about a job inside the cursor it walks confuses the
record with the bookmark.

**And an abandoned identity scan is not a `stopped_reason` at all.** That column is on
`BackgroundJob`, and it is the right place for a gather-info job. A match-identity slice is
attributed to the **task**: its triage batch deliberately spans several sections, filling one
Decisions call from as many jobs as it takes, because the dossier travels once and the questions are
cheap. So there is no one job to blame, and no job was given up on either — the task simply stopped
asking. The runner parks it instead: `phase = 'dormant'` with a `note` saying why, which is exactly
what `TaskMatchIdentity.note` already documents itself as ("why a dormant task went dormant"). No new
column, no migration, and nothing that phase B forbids. `stopped_reason` keeps its two slugs and its
one meaning.

The consequence for the pane is in §14's own list of what it must be able to say: a parked scan
reports through the task's phase and note, not through a fifth job state, so
`BackgroundTaskSerializer` has to carry `match_identity_status` and the task's phase and note — it
sends neither today — and the frontend's `BackgroundTask.goal` union (`'translate' | 'gather-info'`)
has to learn `'match-identity'`. That is step 6 of the build order.

### Build order

The three steps planned, with the four actually taken in December 2026 against them. The order
changed: the loop went first, because the start endpoints write rows for a runner and it was worth
having the runner to write them for.

1. **DONE — where the runner lives.** `service/management/commands/run_jobs.py` over
   `service/runner/`, with slice sources registered by dotted path. See "A process, not a thread"
   for the three things the container cost that the stanza there did not foresee.
2. **DONE — the loop**, with the watchdogs above and no slice sources at all: an empty registry is
   the honest state of this backend, and the loop says so once at startup and then idles. Proves
   the lock, the heartbeat, the signal handling and the fairness with nothing at stake.
   `run_jobs --self-test` runs it against three demonstration subjects — one that progresses, one
   that claims work and moves nothing, one that defers — so the watchdogs can be watched working in
   the container. Those subjects are registered by no settings file and are reachable only through
   that flag.
3. **DONE — the compose stanza and `runstate`**, with `/api/health/` reporting the last tick.
   A report and never a verdict: a stack with no runner is a healthy stack, and `web` is gated on
   `api` being healthy, so a missing heartbeat must not take the site down when somebody stops the
   runner to save money.
4. **DONE — the start endpoints, all four.** `start_gather_info` and `start_essentials_pyramid`
   turn the posted `GatherOptions` into a task with its `needs` and `estimated_phases` and fan out
   one job per section; `start_scan` and `rebuild_dossier` seed or wake the one match-identity task
   for an identity. Rows nothing reads yet, which is harmless and fully testable without a model.
   The pure halves they needed are `vault/tools/scheduling.py` (phase planning, task and job
   creation) and `vault/tools/scanning.py` (the candidate queryset, the task, the frontier) — both
   model-free, like everything else in `vault/tools/`.
5. **DONE — the phases, one at a time**, behind the loop. The manifests mean a partial pipeline is honest:
   a section whose blocks are summarised but not clustered reports exactly that.
   `vault/runner/gather.py` carries a `PHASES` mapping of phase name to the function that walks one
   slice of it, and `next_subject()` offers only jobs whose phase is a key of it. A job at a phase
   that is not there sits **queued**, which is what it is. Offering it and failing it would spend
   three attempts and then advance it past work nobody did, which reads in the pane as a finished
   section that is not finished. Each phase goes in by adding one function and one key.

   **One of six, 27 December 2026: `section_essentials`.** One call per section writing both the
   digest and the outline, in `vault/tools/generating/essentials.py` beside the pure
   `vault/tools/essentials.py` that already held the part which decides what is no longer true. Two
   things had to come with it, and both are general rather than this phase's:

   * **The manifest learned to set a flag.** `vault/tools/manifests.py` read and cleared, and said
     in its own docstring that the write half would land beside the readers when something here
     finally generated. `update_manifest` and its typed wrappers are that arrival. The behaviour
     that matters is the one the old server already had: called with **no flag named** it records a
     failure in the log and touches nothing, which is how a phase reports a bad call without
     claiming the work.
   * **A phase function answers three things, not two.** `finished` and `not_finished` were enough
     while a slice could only progress or raise; they are not enough for a slice that asks a model,
     because a refusal is neither. The old `phase_section_essentials` returned `finished` for it and
     leaned on the unset flag to make a later run redo the work — which advances the job past a
     section nobody summarised, the exact reading this step refuses to produce. So `deferred` maps
     to `Outcome.DEFERRED`: the job keeps its phase, the loop sleeps, and the watchdog records no
     strike. Identity scanning needed that outcome first, for the same reason and by a different
     route; the gather side needing it too is what makes it the contract rather than an exception.

   The phase keeps **no cursor**, deliberately: one call writes both records, so there is nothing a
   bookmark could point at, and the slice is therefore either the whole phase or none of it. That is
   also what put a sixth term in the fingerprint — see failure mode 4.

   **And one bug the first live gather found, which no test had reason to reach.** A gather run
   replaces whatever was already running over a subtree — and a slice is a model call long, so
   pressing the button again deletes the job the runner is holding. The job's own writes went
   through `save()`, and a bare `save()` whose UPDATE matches no row **falls through to an
   INSERT**: the deleted job came back, as a job of a task that had been deleted with it, and
   Postgres refused it on the foreign key. The loop survived it exactly as designed — logged,
   declined to call it work, carried on — but the row would have been resurrected had the task
   still existed, which is the quieter half of the same bug. `save(update_fields=...)` is not the
   fix: Django raises `NotUpdated` from inside its own `atomic(savepoint=False)`, which marks any
   surrounding transaction for rollback, so the recoverable error is not recoverable. The grip,
   the release, the phase advance and `give_up` now write through the queryset, where an UPDATE
   matching no row is simply an update of nothing. A slice whose job vanishes *before* the call
   reports NOTHING; one whose job vanishes *during* it reports WORKED, because the records it
   wrote are the durable half and the job row was only the bookkeeping.

   **Two of six, the same day: `blocks_summarize`.** Five blocks to a call, and the first phase with
   a cursor — which is why it is a phase at all rather than part of the one before: a chapter of a
   hundred paragraphs is twenty calls and a slice has to be able to stop between them.
   `remaining_blocks` holds path_ids rather than primary keys, because a person reads that cursor in
   the pane and `1.p` says where the runner is while `48213` says nothing. The two pure helpers this
   step listed as outstanding came with it, in `manifests.py` where it said they belonged:
   `filter_pending`, one batch read for any number of targets, and `pending_block_path_ids` over it.

   **A failed batch is consumed like a successful one**, and that is where a cursored phase parts
   company with `section_essentials`. The tool records the failure against every block it was about
   and sets no flag, so a later run asks again — failure mode 3 applied to a batch instead of a
   step. Deferring instead would retry the same sick batch once an idle period for ever: dropping it
   bounds the spend by the work rather than by the clock. `deferred` stays what it is for, a phase
   whose call is indivisible.

   The rolling context — the previous block's summary, which is what keeps paragraph digests from
   reading like five unrelated notes — is read from that block's `EssentialDigest` rather than
   carried in the job's JSON, so a restart mid-chapter continues with the context the last batch
   actually produced.

   **Three of six: `blocks_find_facets`, the phase with two cursors.** `remaining_facets` outside,
   `remaining_blocks` inside, nested rather than crossed: a block done for people may still be owed
   for places, so the inner cursor is re-seeded per facet from that facet's own flags. The facets
   come from the task's `needs`, not from the book's active facets — what was asked for is what gets
   done, and a run started for people must not quietly also buy a pass for places. A facet named in
   a task and since deleted is dropped with a warning, because the alternative is a job that can
   never finish.

   Three things are wrapped around the facet's own query, each because the answer was worse without
   it: the **sibling exclusions**, which give a finding that is not an instance of this facet
   somewhere else to go (the old hardcoded extraction got that for free by asking for people, times,
   places and works in one schema); the **non-finding filter**, because models answer "no time
   period found" as though it were a finding, in English over a Danish book, and such a row reaches
   the reader as an entity of that name; and **quote verification** through the already-migrated
   `vault/tools/quotes.py`, because a finding whose quote is not in the block it was filed against
   was either invented or misfiled. The offsets of the quotes that survive are kept, so the reader
   highlights the passage instead of searching for it again.

   **Every block in the batch is flagged, including the ones that yielded nothing.** The query ran
   over all of them and a paragraph that mentions nobody is done. Flagging only the productive ones
   re-asks the barren ones on every run for ever, which is this pipeline's most expensive mistake.

   The regeneration rule that comes with it is `vault/tools/findings.py`: findings on a block whose
   facet flag is not set are the debris of a half-finished run and are deleted before new ones land,
   **except anything a person made** — an occurrence carrying `extracted_data['manual']`. That
   exemption is two queries rather than one `.exclude(extracted_data__manual=True)`, for the
   NULL-safety reason that is by now this section's refrain: a row whose `extracted_data` is NULL or
   simply lacks the key makes the lookup NULL, `NOT NULL` is NULL rather than true, and the row falls
   out of the queryset and is never deleted. A context left holding nothing is deleted with it;
   `of_context` is SET_NULL, so a mention on a block this run is not touching keeps both itself and
   its entity.

   **One thing the live run turned up, for the owner rather than the code.** The library holds 383
   block-level findings and 92 block manifests: the old worker's facet passes largely predate the
   manifest, so by the rule above those findings are *untrusted* and a gather run over a section
   that already has them will delete and regenerate them — losing their clustering, and any identity
   candidates hanging off those contexts. The old worker would have done the same thing; it is not a
   regression. But it means the first library-wide facet run is a decision, not a formality, and the
   per-facet filter is what makes it survivable: a run for one facet leaves the others alone.

   **Four of six: `section_cluster_findings`**, which turns those mentions into entities. The facet
   cursor again and no inner one: every unclustered mention of the facet in the section goes in one
   call, because deciding that two differently described mentions are the same person is exactly the
   judgement that needs to see them together. A section with a hundred mentions is one large call
   rather than twenty small wrong ones.

   Two details are load-bearing, and both were already right in the old implementation:

   * **The mentions are listed under opaque ids** — `M1`, `M14` — and the prompt list and the lookup
     table are built from one dict so they cannot drift. A bare ordinal invites the model to decide
     for itself whether the list is 0-based, and it was observed deciding differently within a
     single answer, which files a mention under the wrong entity *silently*, because the index is
     still in range.
   * **The flag goes on only when the facet is settled**: nothing left unclustered, and every block
     of the section already done for that facet. Flagging while blocks are still owed would skip
     clustering on the next run and strand those blocks' findings unclustered for ever — which is
     precisely the failure a binary flag has to avoid. It is tracked in `facet_contexts` rather than
     `facets` because clustering and section-level extraction are different work on the same facet,
     and conflating them makes one skip the other.

   The resolving happens before any row is written, in the pure `resolve_clusters`: a cluster that
   turns out to hold nothing must not leave a context behind, because the API serialises such a
   context as a real entity and the reader gets a chip that opens onto no mentions. What the answer
   got wrong — unknown ids, a mention claimed twice, an empty cluster, a mention left out — is
   recorded in the manifest as processing errors rather than raised, because none of it spoils the
   clusters that did resolve, and an unclustered mention keeps `of_context` NULL, which is what this
   phase's own query filters on.

   **Five of six: `section_find_facets`**, the findings a paragraph cannot hold. "What is this
   section mainly about" has no answer in any one paragraph, and the facet machinery asks it in
   three sizes — **one** central finding, **a few**, or **many** tag-like ones — with which of the
   three being a property of the facet's *application* to the book, because the same facet is worth
   one answer in a novel and twenty in a reference work.

   Two passes, as the old server had them, and the division is the point: a prose analysis first,
   where the model may reason at length, then a structured pass that turns that prose into rows
   against the facet's stored schema. Asking for prose and structure in one call gets worse prose,
   because a schema is an instruction to be brief.

   **One facet per slice, and the slice is therefore two calls or four.** The manifest flag for this
   phase means "every enabled variant of this facet ran without error", so splitting a facet's
   variants across slices would make that flag a claim nobody checked. Zero findings from a variant
   is a *completed* variant — a chapter may genuinely contain none — but a variant that failed
   leaves the flag off, or a half-failed facet becomes indistinguishable from one that had nothing
   to report and nothing ever retries it.

   **The stored schemas had to be normalised, and this is the one thing here that is new rather than
   carried.** The old path went through langchain's `with_structured_output`, which enforced
   nothing; `answering.answer_object` goes through the provider's strict JSON-schema mode, which is
   narrower than the JSON Schema these were written in, in three ways that each cost a live call to
   find:

   * **Every object must list every key in `required`** and set `additionalProperties: false`.
   * **Every array must declare `items`.** `times.schema_section_one` writes `interval_years` as a
     tuple — `prefixItems: [integer, integer]` for `[1450, 1650]` — and strict mode has no
     `prefixItems`, so after the unknown keyword goes the inner array declares nothing and the call
     is **refused outright**. A homogeneous tuple collapses to an array of that type, which says the
     same thing minus the length; a mixed one collapses to strings, with a warning naming the field.
   * **An unknown keyword is refused, not ignored.** `format: date` on a string is enough to fail
     the call. Only the strict subset survives `STRICT_KEYWORDS`; the rest constrain *values*, which
     strict mode does not police and the prompt asks for in words anyway.

   `strict_schema` walks a stored schema and fixes all three, recursing through nested objects,
   array items and `anyOf` branches. A field the model cannot fill comes back empty, which is the
   same bargain the essentials phase already makes.

   **A correction, and the reason it is worth writing down.** This section first recorded that no
   facet application in the live library enables a section variant, and that the phase therefore had
   nothing to do. That was false, and read off the wrong database: a `docker compose exec api` had
   attached to a live `docker compose run api` test container — the trap this document already
   records — so the query answered from the empty local database. The History topic enables
   `times` and `places` as *one* and `people`, `events` and `institutions` as *few*, with real
   schemas for each. **A reading from `exec api` taken while a test run is alive is worth nothing**,
   and the cost of believing one here was a false claim in a planning document and in a commit
   message.

   Verified live on `pol-rus1/main.del2.kap2`, a Danish history book: five facets, fourteen section
   findings, `interval_years` coming back as `[[900, 999], [800, 899]]` — the tuple shape that
   needed the collapse, holding exactly what the chapter says. The first run of it is also what
   found the bug, and the manifest behaved as designed: `times` failed its structured pass, kept its
   flag off, recorded the provider's own complaint in the log, and left the other four flagged.

   **Six of six: `section_essentials_pyramid`**, and with it step 5 is done. The planner half was
   migrated in November and is what the status endpoint already answered from; what landed now is
   the ascent-context rendering, which is pure and went beside it in `vault/tools/pyramid.py`, and
   the two calls, which went in `vault/tools/generating/pyramid.py`. A down step is the ordinary
   essentials call with the ascent text added, so it is dispatched rather than written again; an up
   step is this module's own.

   **One step per slice, and the phase keeps no itinerary.** The walk is rebuilt from the live tree
   every slice and asked one question — what is the next step still needed? — which is what lets it
   survive its task being replaced, notice sections added or moved underneath it, and get the
   prerequisite right without a second place to get it wrong: a section's up step simply cannot be
   the first needed step until everything in its subtree is settled or abandoned.

   What the job does carry is `pyramid_attempts`, and the one decision worth recording is that it is
   written **before** the call, not after. A slice killed mid-call — by the deadline, by a restart,
   by the machine — must still have counted its attempt, or a step that always times out is retried
   without limit. That is the expensive shape of the bug rather than the visible one.

   Three rules came across unchanged because each was already paid for: a section with no text of
   its own has no down step at all (there is nothing to write a representation *from* — only the up
   step that synthesises its children); an absorb that had to work around a child with no
   representation writes its record but **not** its flag, because a parent with no summary is worse
   for search and for the ascent than one built from most of its children, and the unset flag is
   what gets it repaired later; and a vacuous child — no text, no children — is not a gap, because
   it can never acquire a representation and would otherwise hold its parent's flag hostage for
   ever.

   `run_pyramid_step` never raises, which is the whole reason it is a function. It re-raises
   `BaseException` and only `BaseException`: the slice deadline is not a failure of the step and
   must not spend one of its three attempts. That is the §14 rule applied in the one place where
   catching broadly is still correct.

   Verified live on `pol-rus1/main.del2.kap2`, whose report said one step remained: the up step
   synthesised its three absorbed subsections into a Danish subtree representation, kept `own_*`
   exactly as the down step left it, and set the `absorbed` flag.

   **Queued was right and silent was not.** The first person to press the button on the finished
   runner got a task, eight jobs and a log holding one line: "advisory lock taken". Nothing was
   wrong and nothing said so. A truth nobody can find is not much better than a lie, so the source
   now says once per phase, in the log, how many jobs are waiting at a phase it cannot walk and
   why; the task serializer sends `implemented_phases`; and the pane turns the two into a sentence.
   Once per phase and not once a tick — a line every twenty seconds would be worse than the silence
   it replaces.
   **And one button that is not a phase.** The facet editor's "Populate using LLM" drafts a facet's
   four queries — one for a paragraph, three for a section at different sizes — in every language
   the library holds, from the facet's prose description. It is the only endpoint in `vault` that
   asks a model **inside the request**, and it may because there is nothing to queue: the records it
   writes are the facet's own fields and the person who pressed the button is watching them appear.
   It is a `populate` action on the viewset now rather than the 501 it used to be, which leaves the
   per-block gather as the last stand-in — kept deliberately, since the pipeline gathers over six
   phases at three levels and a synchronous button that does one block of it no longer earns its
   place.

   One behaviour is deliberately **not** the old server's. The old `populate` asked for all four
   queries whenever *any* of them was missing for a language, and wrote all four back — so one gap
   silently replaced a prompt somebody had tuned by hand. This asks only for the fields that are
   empty. A button whose whole purpose is to be pressed early and often has to be safe to press
   twice.

   Three answers, because the three cases differ: **400** when there is no prose to draft from (the
   editor can fix that), **503** when there is no provider at all (not the facet's fault), and
   **502** when every language failed — rather than 200 with an unchanged facet, which reads as a
   button that does nothing. A language that fails while another succeeds is reported in
   `populate_errors` beside the facet, so a partial result is visible rather than silent.

6. **DONE — identity scanning**, end to end: `vault/tools/generating/identity.py` holds the four
   generating tools, `vault/runner/matching.py` the slice source, and the two corrections this
   section records are in it — the per-goal fingerprint and the deferral backoff. The pane was
   taught the second goal in the same step, and teaching it found a third thing: see below.

The step-1 idea of booting the old worker once against a scratch task, to watch
`active_background_task/` report a known-good write, was **not** done: as of December 2026 the old
project is to be left alone entirely. The reporting half is covered by the endpoint's own tests
instead, which is weaker evidence and is recorded as such.

**A bug inherited and not reproduced.** `create_gather_info_task` replaces whatever was already
running over the subtree, and the old code did that by deleting *every* task with a job in those
sections. A match-identity task has one job per section it is triaging — so a gather run over a book
deleted the identity scans over that book, taking the frontier and the dormancy with them, which is
the opposite of what `TaskMatchIdentity` is designed for. The port filters the replacement to
`goal=GATHER_INFO`. There is a test named for it.

**The decision §5 forced is taken: the answering module moved below both apps.** `vault/tools/`
holds pure logic and imports no model client, and `study/tools/answering.py` could not be imported
from `vault` — the arrow points the other way. Of the two options, a shared module under `service/`
or a second vault package allowed a client, the first won on one argument: the alternative is two
modules that both know what an SDK is, and the rule worth keeping is that exactly one does. So
`study/tools/answering.py` became **`service/answering.py`**, by `git mv`, with every importer
rewritten to `from service import answering`. The mock targets in the study tests did not change —
they name the importing module's attribute, `study.views.conversations.answering`, which is still
what is patched.

Two things came with it, both in `service/answering.py`:

  * `answer_object`, a general JSON-schema answer. `answer_fields` is now a string-typed wrapper
    over it, so the study side is unchanged, and the comparison step gets its booleans and numbers
    as booleans and numbers rather than as strings to parse.
  * `decide`, over the provider's decisions API: a batch of predicate questions against one cached
    subject. This is what makes triage affordable — the dossier travels once and up to fifty
    questions ride on it — and it returns `(answered, unanswered)`, because a refused question is
    **not** a zero. It raises `ProviderUnavailable` when the installed SDK has no such API, which
    keeps a version skew out of the money path.

The vault side of the generating half is `vault/tools/generating/`, a sub-package beside the pure
ones, exactly as `vault/tools/__init__.py` predicted in November. The boundary grep still comes back
clean: nothing in there imports a vendor, because everything goes through `service.answering`.
`wikipedia.py` joins `wikidata.py` as a named outbound exemption — an identity's article, fetched as
plain text for its dossier. The old code fetched it with `verify=False`; that is not carried over,
and the docstring says so.

### The two slice sources, and why they are not the same shape

`service/runner/` is the host and knows nothing about jobs; `vault/runner/` is the tenant side. The
loop's interface is shaped the way it is because the two subjects are **different kinds of row**:

  * **`gather.GatherInfoJob` is a job** — one section, one phase, its own cursor. Giving up on it is
    `BackgroundJob.stopped_reason`, which is the column §14 added for exactly this.
  * **`matching.IdentityScan` is a task.** A triage batch deliberately spans several of its jobs,
    filling one call from as many sections as it takes, because the dossier travels once. So there
    is no one job a slice belongs to; progress is the task's, and so is abandonment — `give_up`
    parks it `dormant` with a note, and touches no job's `stopped_reason`. The abandoned-scan case
    under "What the pane must be able to say" is therefore not a `stopped_reason` at all.

Three details of the scan source are worth having written down, because each is a bug avoided:

  * **Its fingerprint has five terms**, and the fifth is the count of candidates still waiting at
    triage. Without it a slice that *compares* moves nothing the tuple can see, and every scan is
    abandoned on its third slice — the pyramid trap in a second tenant, which is why failure mode 4
    was rewritten.
  * **`retry_not_before`** is a key in the task's own JSON, set when a slice consumed nothing. Under
    Beat a refused triage call waited an interval; a loop that only sleeps when idle would ask again
    at once, having already paid for the call. `DEFERRED` keeps the loop from spinning on this tick;
    the key keeps it from asking again on every idle period after. It is stored as a **string**
    rather than a datetime, because the poll compares it as text inside the JSON column and pydantic
    renders UTC as `...Z` where Python renders `...+00:00` — two spellings of one instant, compared
    lexicographically, is an off-by-an-unaccountable-amount waiting to happen.
  * **A context left undecided stays on its job's cursor.** Only the questions that came back
    answered are drained. Dropping the rest would lose a chapter silently, which is the one failure
    here nobody would notice.

**The pane, and the ordering bug a second goal exposed.** `active_background_task/` answers with
the newest job in a section, and it ordered by `-started_at` — which in Postgres puts NULLs
**first**. A scan's jobs are never started individually, so the moment a scan existed over a book,
every section in it reported the idle scan instead of the gather-info run actually working there.
Now: unfinished first, then started descending with nulls last.

What the pane needed beyond that is small, and it is all about the two goals being different shapes.
The task serializer sends `identity_name` (a scan has no title, and "match-identity" over a list of
chapters says nothing about who is being looked for), `match_identity` and `last_sliced_at`; the job
serializer sends `match_identity_status`. `describeScan()` turns the phase into a sentence and
prefers the runner's own note to anything it would say itself, because that note is why a scan
parked and is written for a person to read. The scan rows drop the phase, facet and block columns —
a scan has no values for any of them — and show instead how many of that chapter's unidentified
mentions are still owed an answer, with **`?` for a chapter nobody has opened yet**: the cursor is
seeded lazily, so "not counted" and "none left" are different answers and the panel says so.

**Two bugs the first live scan found, and neither was reachable from a test.** The scan over
`Oleg the Wise` ran on 26 December 2026 against the shared database: dossier from Wikipedia and the
corpus, 42 contexts triaged across five sections in three calls, every one of them correctly
rejected — Khazars, Magyars, Pechenegs, East Slavs, Igor — and then dormant with its note. It cost
about five seconds of model time and found the two things below.

  * **`.exclude()` on a JSON key the row does not have drops the row.** `retry_not_before` was added
    to the payload the same week, so the live task had no such key; the lookup is SQL NULL, `NOT
    NULL` is NULL rather than true, and Postgres filtered the task out. The runner idled beside a
    queued scan and logged nothing, because as far as it could see there was nothing to do. Every
    test passed because they all create their task through `set_match_identity_obj`, which always
    writes the key. Both conditions in `next_task()` are now written as what is *wanted*, with the
    absent key spelled out: absent, JSON null, and a value to compare are three states, and only the
    third can be compared. The same trap was on `phase`, where a task with an empty payload would
    have vanished the same way.
  * **The fingerprint needed two more terms**, and the live log is the argument. A triage batch that
    rejects everything is this thing's most productive slice — 26 contexts judged, 26 rows written —
    and it moved *nothing* in the five-term tuple: the phase and frontier stand still, a rejection is
    not waiting at triage, and the cursor reads 0 before (the section had not been opened, so its
    cursor was null) and 0 after (the job is finished and no longer counted). The watchdog struck on
    every single triage slice and missed abandoning the scan only because an `expand` slice happened
    to fall between each pair and reset the count. The count of candidate rows of any kind, and the
    number of jobs finished, are now terms six and seven.

One smaller thing came with them: the provider SDK and its HTTP stack set their own loggers to
DEBUG, and `root` cannot hold them back — a logger's own level decides whether a record exists at
all, and root's handler then emits whatever arrives. Unpinned, one model call wrote a dozen lines
including the response's `Set-Cookie` header, and the runner makes a call a second. They are pinned
to WARNING in `settings.LOGGING`.

**And one bug the container found that no test would have.** A fresh runner read the heartbeat left
on the named volume by the *previous* runner, found it older than the staleness window, and exited 4
before writing anything — and so did every process the restart policy put in its place, each logging
that a tick hung when no tick had run. The file outlives the process by design, because the api
container reads it to answer `/api/health/`, so the first tick now **claims** it before any later
tick judges it. Two tests name it; the watchdog is unchanged from the second tick on.

### A note on the reason strings — now done

`NEEDS_MODEL` and `NEEDS_WORKER` in `vault/urls.py` describe what a feature needs at *runtime* —
accurate for the person pressing the button, and misleading as a to-do list: both families also need
generating code that does not exist. Compare the study six, where the 501 is raised at runtime by
`ProviderUnavailable` and a key genuinely is the whole of what is missing. Amend the strings as each
library route gains its implementation, so that a 501 from `vault` keeps meaning "not built" and
never comes to mean "no key".

**Done, December 2026, and the count in this section was wrong.** It said "the two `NEEDS_WORKER`
routes"; there were **five** 501s in `vault/urls.py`, under **three** reasons, and four of them were
waiting on the runner rather than on a model in the request:

  * `section/.../job/start_gather_info` and `.../start_essentials_pyramid` (`NEEDS_WORKER`)
  * `found-identity/<pk>/start_scan/` (`NEEDS_SCAN`) and `.../rebuild_dossier/` (`NEEDS_MODEL`) —
    the second of these only *looked* like a model route: queuing a rebuild is setting a phase.

All four are implemented. `NEEDS_WORKER` and `NEEDS_SCAN` are gone, and what is left under
`NEEDS_MODEL` is the two routes that need a model **in the request**: the facet editor's "draft
these prompts" button and the per-block `run_gather_info`, which the old server ran synchronously.
Both generate records and hand them straight back; there is nothing to queue and nobody to queue it
for.

One deliberate refusal survives inside an implemented route. `rebuild_dossier` took
`{"inline": true}` on the old server and built the dossier in the request; here that body answers
501 and says why, rather than being quietly ignored. Answering "queued" to somebody who asked for
the blocking path would be the wrong kind of compatible.

### Verification

Ticked where it is done. The automated ones are `service/tests/test_runner_loop.py`,
`test_runner_parts.py` and `test_health.py`; the container ones were run by hand in December 2026
against the local `own` database.

- [x] Two runners started at once: the second exits, naming the lock. *(Both: a test against a real
      database, and two containers — the second exits 3 and prints the key.)*
- [x] A slice stubbed to return "did work" and change nothing: the job is stopped after three ticks,
      not spun on. *(Test, and visible in `run_jobs --self-test`.)*
- [x] A pyramid-shaped subject of at least three steps — cursor unmoved, next step moving: **not**
      stopped by the previous guard.
- [x] Idle: one heartbeat per tick and nothing else. Asserted at two queries for the first tick (the
      lock check and the lock) and no model calls.
- [x] A deferred slice sleeps rather than asking again at once, and earns no strike. *(The money
      path; test, and visible in the self-test.)*
- [x] `docker compose stop runner`: the handler fires, the slice finishes, the lock is released,
      exit 0 — in under a second rather than at the end of the grace period.
- [x] `/api/health/` reports the last tick, and reports a runner-less stack as healthy.
- [x] A starting runner is not killed by the heartbeat the last one left. *Two tests, and the
      container that found it.*
- [x] A scan slice that only compares, or only builds a dossier, moves the fingerprint. *Three
      tests, one per path, in `vault/tests/test_runner_sources.py`.*
- [x] A refused triage call keeps its whole batch, defers, and is then left alone for a while.
- [x] A question left undecided stays on its cursor; only the answered ones are drained.
- [x] Giving up on a scan parks the task and touches no job's `stopped_reason`, and the parked task
      can still be woken by `start_scan`.
- [x] A scan queued over a book does not hide the gather-info run working in a section of it.
- [x] A scan row written before `retry_not_before` existed is still offered, and so is one whose
      payload has no `phase` at all.
- [x] A job the process keeps dying on is abandoned rather than resumed for ever. *Seen live, not
      only in a test: five runner starts over one `section_essentials` job took its resume count
      past `PALIMPSEST_RUNNER_MAX_RESUMES`, and the job was stopped with `resume_limit` while the
      runner carried on with the rest of the task. Failure mode 5, in the wild, for the cost of
      nothing — the job is abandoned before the call, not after it.*
- [x] A triage batch that rejects every context moves the fingerprint. *(The live scan's bug.)*
- [x] A gather-info job at an unbuilt phase is reported, once per phase, in the log and in the
      pane — and left queued, unstarted and unretried.
- [x] **A real scan, end to end, against real data**: dossier, three triage batches, frontier
      exhausted, dormant with its note — and every rejection correct on inspection.
- [x] The pane shows a scan by the name of who it is looking for, a parked one with the runner's
      words, and a gather-info run exactly as before. *(`SectionAdminInfoPanel.dom.test.ts`.)*
- [x] `docker compose kill runner` mid-slice, then restart: the job resumes on the same cursor, and
      no record is written twice. *Done against the shared database on 27 December 2026, on a real
      `section_essentials` slice. The kill leaves the job holding its grip — started, not stopped,
      which the pane reads as running — with no digest, no outline and no manifest flag, because
      none of them is written until the call returns. The restart redoes the one call and the
      records land once: `update_or_create` is what makes "resume" and "redo" the same thing for a
      phase that has no cursor to resume on.*
- [x] A slice that sleeps past `SLICE_BUDGET_SECONDS`: the alarm fires and the loop carries on.
      *Both: `SliceDeadlineTests` against a real one-second budget, and a one-off runner container
      with `PALIMPSEST_RUNNER_SLICE_BUDGET_SECONDS=3` against a call that takes ten. The original
      wording said "the attempt is counted"; for `section_essentials` there is nothing to count it
      against — `MAX_STEP_ATTEMPTS` is the pyramid's per-step counter — so what is asserted instead
      is that the job keeps its phase, lets go of its grip, claims no flag, and is tried again on
      the next tick.*

      **And the first live firing of the alarm found what the tests could not.** It came back as a
      *deferral*: `SliceTimeout` derived from `Exception`, and every generating tool wraps its model
      call in `except Exception` to turn a provider failure into a retryable message — by contract,
      which is what makes `DEFERRED` work at all. So the alarm was caught by exactly the code it
      exists to interrupt, the loop's own `except SliceTimeout` was never reached, and a slice that
      always times out would have repeated for ever, one truncated call per idle period, with
      nothing but an INFO line per tick to show for it. It now derives from **`BaseException`**,
      beside `KeyboardInterrupt`, which is what it is: a control-flow signal, not a failure of the
      work. That fixes every present and future tool at once instead of asking each to know about
      the runner — and it is why `gather.run()` releases the grip under `except BaseException`,
      since a narrow catch there would leave the job reading as running for ever.
- [ ] The connection dropped under the runner (restart the database in `own` mode): the loop exits
      rather than continuing unlocked. *The tick-by-tick re-assertion is built and unit-tested; the
      pull-the-plug run is not done.*
- [ ] A scan of at least four slices (dossier, triage, compare, expand) is not abandoned. *Step 6.*
- [ ] A triage that returns a refusal does not re-ask within an idle period, and loses no context.
      *Step 6.*
- [ ] A scan started while a gather-info job is unfinished does not take a slice until it finishes.
      *The yielding is built and unit-tested with stub sources; the real pairing waits on step 6.*
- [ ] A dormant task costs nothing: no model call, no row written, one poll per idle period.
      *Step 6.*

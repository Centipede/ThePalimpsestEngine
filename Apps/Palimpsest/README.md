# Apps/Palimpsest — the backend stack

PostgreSQL + Django + nginx. nginx serves the Vue build from `static/`; Django
serves the API at `/api/vault/` and `/api/study/`.

The plan this implements, including the reasoning and the traps, is
[`Documentation/Planning/BackendMigration.md`](../../Documentation/Planning/BackendMigration.md).
**Read it before changing anything here.** What follows is only the runbook.

## Layout

| Path | What it is |
|---|---|
| `docker-compose.yml` | the stack; project name `palimpsest` |
| `docker/` | Dockerfiles, entrypoint, nginx config, env examples |
| `server/` | the Django source root, bind-mounted to `/app` |
| `server/service/` | project package: settings, urls, db router, middleware |
| `server/vault/` | the library app: the books, their structure, and what has been found in them |
| `server/vault/models/` | 26 models, mapped onto the live `testbooks_*` tables |
| `server/vault/tools/` | the pure logic. **Nothing here imports a model client** |
| `server/vault/serializers/` | the payloads, with explicit field lists throughout |
| `server/vault/views/` | the endpoints, grouped by what they serve |
| `server/vault/urls.py` | every route, in one place |
| `server/vault/compat.py` | every compatibility stub, and nothing else |
| `server/vault/studyrefs.py` | the only place the library reaches into the study side |
| `server/study/` | the study app: notes, questions, conversations, and the palette |
| `server/study/models/` | 8 models, mapped onto the live `teststudy_*` tables. Seven of the old app's fifteen are deliberately absent — the package docstring says why each |
| `web/index.html` | the SPA shell nginx serves. **Not** in `static/` — see below |
| `static/` | Vite build output, gitignored, wiped by every frontend build |
| `media/`, `seed/` | gitignored: uploads, and the library dump |

`web/index.html` lives outside `static/` because the frontend build sets
`emptyOutDir: true` on that directory. Nothing hand-written survives there.

## First run

```sh
cp .env.example .env
cp docker/env/postgres.env.example docker/env/postgres.env
cp docker/env/django.env.example   docker/env/django.env
```

Then edit the two files in `docker/env/`:

* `postgres.env` — set `POSTGRES_PASSWORD`. Do it **before first boot**: initdb
  bakes it into the volume, and changing it later is more than a file edit.
* `django.env` — set `DJANGO_SECRET_KEY`. There is no default and no fallback
  outside debug, so the container will refuse to boot without one:

  ```sh
  python3 -c "import secrets; print(secrets.token_urlsafe(50))"
  ```

### The environment is layered

Each service reads up to four files, lowest precedence first. **Only the base is
required** — the rest are added if they exist and ignored if they do not, so a
fresh checkout runs with the two files above and nothing more.

| Layer | File | Holds |
|---|---|---|
| base | `docker/env/<family>.env` | what the service is. Committed as `.example` |
| environment | `docker/env/<family>.$PALIMPSEST_ENV.env` | what differs between here and a deployment |
| secrets | `docker/env/<family>.secrets.env` | API keys. Never committed, never pasted anywhere |
| local | `docker/env/<family>.local.env` | one machine, one developer, the last word |

`<family>` is `postgres` or `django`; the `api` service reads both, django
second. `PALIMPSEST_ENV` comes from the root `.env` and defaults to
`development`, so switching to a production layer is one variable rather than an
edit.

The split is by **lifetime and audience**, not by subject. The base file is the
one that gets copied, read, pasted into an issue and diffed against its example
— so a key in it is a key that leaks eventually. Keeping them apart means the
file you may show anyone is a different file from the one you may not.

Model provider keys go in `docker/env/django.secrets.env`:

```sh
cp docker/env/django.secrets.env.example docker/env/django.secrets.env
```

Leaving it out is the normal state of this repository. With no key, every
endpoint that needs a model answers `501` with a reason — see
`server/service/providers.py`, which is the only thing in the codebase that
reads a key, so nothing else can log or serialize one by accident.

When a value is not what you expect, ask the container rather than re-reading
four files. It never prints a key, only the last four characters:

```sh
docker compose exec api python manage.py env_report
```

The `web` service has no `env_file` on purpose: nginx renders its configuration
through `envsubst`, so anything in that service's environment is a candidate for
appearing in a served file, and `NGINX_ENVSUBST_FILTER` is the only thing
stopping it.

Build the frontend at least once, so nginx has something to serve:

```sh
cd ../Palimpsest-Web && npm install && npm run build && cd -
```

Bring it up:

```sh
docker compose --profile own-db up --build
```

Create a login:

```sh
docker compose exec api python manage.py createsuperuser
```

| | URL |
|---|---|
| the app | http://localhost:19297/ |
| Django admin | http://localhost:19297/django-admin/ |
| health | http://localhost:19297/api/health/ |
| Django direct (bypasses nginx) | http://localhost:20401/ |
| Postgres | `localhost:20402` |

Ports are the old stack's plus 100 (`19197`/`20301`/`20302`), so both run at
once. Change them in `.env`.

> Django's admin is at **`/django-admin/`**, not `/admin/`. The Vue app's router
> owns `/admin` and its four child routes, and it is in production use — so
> Django's admin is the one that moved.

## The switch: pointing the frontend here

The Vue app still sends `/testbooks/api/v1/...` and `/teststudy/api/v1/...` — 66
hardcoded strings across 29 files. Rather than rewrite them before this backend
has proved itself, **the proxy rewrites the prefix** to the canonical scheme, so
flipping takes no frontend source change at all.

In `../Palimpsest-Web/.env.local`:

```
PALIMPSEST_HOST=localhost
PALIMPSEST_PORT=19297
```

Then:

```sh
cd ../Palimpsest-Web
npm run dev        # the old server, exactly as before
npm run dev:new    # this stack
```

Or persist it with `API_SERVER=new` in `.env.local`. **Reverting is deleting
that one line.**

Two things to expect when you flip, neither of which is a bug:

1. **Log out first.** `localStorage.palimpsest_token` holds a token from the
   *other* server, and the router only checks that a token is *present*, not
   that it works — so you will land on `/study` apparently logged in, with every
   request 401ing. (In shared-database mode the token does work, and that is the
   point of the test.)
2. **The buttons that start generated work answer `501`, each with a reason --
   unless a provider key is configured.** Twelve of them. On the library side,
   six: drafting a facet's prompts, starting a gather-info or essentials-pyramid
   job, running gather-info on one paragraph, starting an identity scan, and
   rebuilding a dossier. Those six need the background worker, which is not part
   of this backend, so they answer `501` whatever you configure.

   **The six on the study side now work, given a key**: asking the corpus a
   question, starting a conversation from one, adding a turn, condensing a
   context, and the two "write me a caption for this turn" buttons. They need a
   language model and nothing else -- no worker, no queue -- and with
   `OPENAI_API_KEY` set as described above they answer for real. With no key
   they answer the same `501`, with the same sentence, that they did before they
   were implemented. The reason string says which of the two is missing, because
   someone will press the button.

   Everything that only reads, or only moves rows, is here and works whether or
   not a key is configured. On the library side: the table of contents, the section, its findings and
   essentials, the facet editor, the identity work area with its proposals and
   verdicts, corpus full-text search, the Wikidata lookup, the pyramid status
   report, and `remove_records`. On the study side: notes with their references,
   questions and answers, conversations with their turns, pinning, renaming,
   deleting, and the highlighter palette.

   Anything else under `/api/vault/` or `/api/study/` answers `501` with its own
   path, rather than an HTML 404 that looks like a routing bug. Pen annotations
   are the one the Vue app may still ask for: that model is not migrated, and
   the reason is in `server/study/models/__init__.py`.

Which backend answered a request is visible in the `X-Palimpsest-Backend`
response header. The old server has no such header, so its presence is the proof.

## Filling the database

The new database starts empty, and there are two different problems hiding in
that sentence.

**Dummy data, for development.** A small synthetic library -- two books, a topic
tree, sections wired through to pages so page numbers resolve, one facet, one
identity, and a candidate awaiting review:

```sh
docker compose exec api python manage.py make_dummy_library
docker compose exec api python manage.py make_dummy_library --books 4 --wipe
```

It refuses outright in shared mode, because there the database it would write to
is production. It also refuses rather than add to a database that already holds
books, since it uses fixed machine names -- pass `--wipe` if replacing them is
what you meant.

It runs the same builders the tests use (`vault/tests/factories.py`), on purpose:
one set of builders rather than two means a fixture that drifts from reality
breaks a test instead of quietly making the dev database unlike anything real.

**Real data is a separate piece of work, and is the owner's.** There is no
seeder, and the `import_old_library` command that used to live here has been
deleted. It only ever covered authors, topics and books, which is the part a
JSON dump can describe -- and no dump of the logical structure exists on the old
side at all, so the sections, content blocks, findings and essentials could never
have come across that way. The `seed/` folder stays, gitignored, as the place
that work will put its files. See section 9 of the migration document.

## Pointing at the old production database

This is the transitional phase: both Djangos live on one database. **Read
section 2 of the migration document first** — it is the only genuinely dangerous
part of this work.

In short: set `PALIMPSEST_DB_MODE=shared` in the django layer, point the
**production postgres layer** at that database using a **`SELECT`-only role**
for the first pass, and bring the stack up *without* `--profile own-db`, so no
local Postgres starts at all.

The endpoint goes in `docker/env/postgres.production.env`, not in the base
`postgres.env`. The base describes the own-database stack and is the file that
gets copied, diffed against its example and pasted into an issue; the shared
endpoint is a property of a deployment, so it belongs in the layer that only a
deployment reads:

```sh
cp docker/env/postgres.production.env.example docker/env/postgres.production.env
```

Then set `PALIMPSEST_ENV=production` in the root `.env`, which is what selects
it. One variable, and reverting is that one line.

```dotenv
# docker/env/postgres.production.env
POSTGRES_HOST=palimpsest-host
POSTGRES_PORT=20302
```

`palimpsest-host` is an alias `docker-compose.yml` defines for the host gateway,
and it works on Linux and Docker Desktop alike. The API runs inside Docker, so
`localhost` is the API container, not the host — and **on Linux there is
otherwise no name for the host at all**: `host.docker.internal` is something
Docker Desktop injects, and a native daemon does not. Without the alias,
`dbwait` exits **1** on a DNS failure, which reads like "nothing is listening"
even though Postgres is up and reachable. On macOS and Windows, Desktop's
`host.docker.internal` still works too; the alias exists so that one file suits
every machine.

Two things to check when the host is Linux, neither of which applies on Docker
Desktop:

* **How the old Postgres publishes its port.** `docker inspect` it and read
  `HostIp`. `0.0.0.0` is reachable through the gateway; `127.0.0.1` is not
  reachable from another container's network namespace at all, however correct
  the host and port look.
* **That `0.0.0.0` also means the LAN, and the host firewall probably is not
  stopping it.** Docker's publish rules sit ahead of the chains `ufw` manages,
  so `ufw deny 20302` commonly does nothing to a published container port. Test
  from another machine, not from the host.

`pg_hba.conf` on the old side sees a bridge address (`172.x.x.x`), not
`127.0.0.1`. The official image's default `host all all all scram-sha-256`
covers that; a line narrowed to one subnet gives `dbwait` exit **2**.

The root `Apps/Palimpsest/.env` is read only for Compose interpolation (ports,
`PALIMPSEST_ENV`, build settings); it is not passed into the API container. The
database endpoint goes in the postgres layer, never there.

`POSTGRES_DB`, `POSTGRES_USER` and `POSTGRES_PASSWORD` must name the role and
database on **that** server. The phase-A defaults (`palimpsest`/`palimpsest`)
are local-only and will be refused there, so all three change together, not just
the password. The password itself belongs one layer further up, in
`docker/env/postgres.secrets.env`, which wins over the production layer.

Check that before bringing the stack up. The probe the entrypoint runs is also
a command, and it reports the server's own words:

```sh
docker compose run --rm --no-deps --entrypoint python api -m service.dbwait
```

It checks three things in the order they can fail, and reports which one did:

| exit | meaning |
|---|---|
| 0 | connected, authenticated, and can read every table Django needs |
| 1 | nothing answered — still starting, wrong host or port, firewall |
| 2 | the server answered and **refused the login** — password, `pg_hba.conf`, database name |
| 3 | connected, but **cannot read** tables Django requires, or they are absent |

The first distinction is the one a socket probe cannot make: nothing listening
yet is worth waiting out, a refused login never is. The second exists because
authenticating is not the same as being able to read. A `SELECT`-only role
created without its `GRANT` connects perfectly and passes `/api/health/`, which
only runs `SELECT 1` — and then every request dies on `permission denied for
table auth_user`, because token authentication is the first thing any request
touches.

Exit 3 lists the tables by name and splits them two ways: absent from the
database (the live schema is not what these models describe — risk 9 in the
migration document) versus present but unreadable (a missing grant). It takes
the table names from Django's own app registry rather than a hand-written list,
so it covers the M2M through tables and will follow the phase-C rename to
`vault_*` without being edited.

The privilege check runs in **shared mode only**. In `own` mode this role owns
the database and the tables legitimately do not exist until the `migrate` that
runs seconds later.

### Granting the read-only role

A `GRANT ... ON ALL TABLES IN SCHEMA public` is **per-database**, and it
succeeds with no error or warning when run against the wrong one — while
`CREATE ROLE` and `ALTER ROLE` are cluster-wide and do take effect. That
combination is how a role ends up able to log in and read nothing. So check
`\conninfo` first. As the table owner, in the right database:

```sql
CREATE ROLE palimpsest_ro WITH LOGIN;
\password palimpsest_ro          -- hashes client-side: no plaintext in history or log

-- Independent of any grant: every transaction this role opens is read-only at
-- the server level, whatever it later turns out to have been granted.
ALTER ROLE palimpsest_ro SET default_transaction_read_only = on;

GRANT CONNECT ON DATABASE <db>  TO palimpsest_ro;
GRANT USAGE  ON SCHEMA   public TO palimpsest_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO palimpsest_ro;

-- And on whatever the old Django creates while phase B is running. Without
-- this, a new table on the old side is invisible rather than read-only.
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO palimpsest_ro;
```

Grant nothing on sequences for the read-only pass: reading does not need them,
and withholding them is one more barrier against an accidental `INSERT`. Then run
`dbwait` and expect exit 0 before bringing the stack up.

### Granting write

Do this only after the read-only pass has been through the §11 checklist. Three
things have to be true together, and missing any one of them produces a failure
that looks like one of the others.

```sql
-- 1. The transaction-level block outranks every grant. Leave it on and the
--    write still fails, with a message about a read-only transaction rather
--    than about a privilege -- which reads as "the grant did not work".
ALTER ROLE palimpsest_ro RESET default_transaction_read_only;

-- 2. The tables. Not a hand-written list: it is 26 library tables and 8 study
--    ones, and a list goes stale the first time a model arrives. Granting on
--    ALL TABLES is also what makes `django_session` writable, which is what the
--    Django admin needs to log in.
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public
    TO palimpsest_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO palimpsest_ro;

-- 3. The sequences. **This is the one that gets forgotten**, because every read
--    works without it and so does every UPDATE -- only an INSERT touches a
--    sequence. Without this, creating a note answers 500 with
--    `permission denied for sequence teststudy_studynote_id_seq` while editing
--    one succeeds, which is a confusing place to start debugging.
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO palimpsest_ro;
ALTER DEFAULT PRIVILEGES IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO palimpsest_ro;
```

**Still no DDL, ever.** No `CREATE`, no `ALTER`, no ownership. The role writes
rows into tables the old Django owns and defines; that asymmetry is the whole
safety model of this phase, and `manage.py migrate` refuses in shared mode so
nothing in this codebase will try to change it.

The name `palimpsest_ro` stops being accurate here. Renaming the role is a
cluster-wide `ALTER ROLE ... RENAME` and invalidates its password, so it is not
worth the outage; leave the name and know what it means.

Migrations are blocked by two independent layers: the entrypoint skips them, and
`service/management/commands/migrate.py` makes `manage.py migrate` **refuse out
loud** — including `--fake`. (It does this as a command override rather than a
database router on purpose: a router's `allow_migrate()` would skip the schema
changes while still recording the migrations as applied, which is worse than
doing nothing. The file explains it.) **Never try to force `migrate` against
that database.** Under the read-only role the Django admin
cannot log in (it writes `django_session`) and `PATCH /book/<mn>/` returns 500;
both are expected, and the second confirms the role really is read-only. Once
write is granted, both of those start working — which is the proof in the other
direction, and the point at which the only thing standing between this backend
and the production schema is the `migrate` guard.

## Day-to-day

```sh
docker compose --profile own-db up -d        # start
docker compose logs -f api                   # follow
docker compose exec api python manage.py shell
docker compose down                          # stop
docker compose down -v                       # stop and DESTROY the database
```

Regenerate the dependency lockfile after editing `server/requirements.in`. The
build installs `requirements.txt` with `--require-hashes` and never resolves
anything itself, so this step is explicit and its output is committed:

```sh
docker compose run --rm --no-deps api \
    pip-compile --generate-hashes --allow-unsafe requirements.in
```

Prove the frontend no longer needs the legacy URLs — if nothing 404s, the
rewrites are dead and `docker/config/snippets/legacy-aliases-1.conf` can go:

```sh
LEGACY_ALIASES=0 docker compose up -d web
```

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
| `server/vault/` | the library app — `Author`, `Book`, `Topic` |
| `server/study/` | registered but empty; the next milestone lands here |
| `server/vault/compat.py` | every compatibility stub, and nothing else |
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
2. **Book detail, search and the staff screens fail with `501 not migrated`.**
   That is deliberate: those endpoints are still on the old server, and a legible
   501 beats an opaque 404. It is the migration-progress indicator.

Which backend answered a request is visible in the `X-Palimpsest-Backend`
response header. The old server has no such header, so its presence is the proof.

## Seeding the library (phase A only)

The new database starts empty. Curl three read-only endpoints off the old server
with your existing token — nothing here contacts it, deliberately, so no
credential for the old system enters this codebase:

```sh
OLD=http://<old-host>:19197
curl -s -H "Authorization: Token $OLD_TOKEN" "$OLD/testbooks/api/v1/author/"        -o seed/authors.json
curl -s -H "Authorization: Token $OLD_TOKEN" "$OLD/testbooks/api/v1/topic/?tree=1"  -o seed/topics.json
curl -s -H "Authorization: Token $OLD_TOKEN" "$OLD/testbooks/api/v1/book/"          -o seed/books.json
```

Validate before writing anything — this checks every ltree path and reports any
payload key the command does not recognise:

```sh
docker compose exec api python manage.py import_old_library --dir /srv/seed --dry-run
docker compose exec api python manage.py import_old_library --dir /srv/seed
```

It preserves primary keys (so an old-vs-new payload `diff` is meaningful), is
idempotent, and resets the id sequences afterwards — without which the next book
created in the admin would collide with `id=1`.

## Pointing at the old production database

This is the transitional phase: both Djangos live on one database. **Read
section 2 of the migration document first** — it is the only genuinely dangerous
part of this work.

In short: set `PALIMPSEST_DB_MODE=shared` and point `postgres.env` at the
production host, using a **`SELECT`-only role** for the first pass. Then bring
the stack up *without* `--profile own-db`, so no local Postgres starts at all.

Migrations are blocked by two independent layers: the entrypoint skips them, and
`service/management/commands/migrate.py` makes `manage.py migrate` **refuse out
loud** — including `--fake`. (It does this as a command override rather than a
database router on purpose: a router's `allow_migrate()` would skip the schema
changes while still recording the migrations as applied, which is worse than
doing nothing. The file explains it.) **Never try to force `migrate` against
that database.** Under the read-only role the Django admin
cannot log in (it writes `django_session`) and `PATCH /book/<mn>/` returns 500;
both are expected, and the second confirms the role really is read-only.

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

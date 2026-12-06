# Palimpsest Web

The Vue frontend. `npm install`, then `npm run dev` on port 5174.

## Which backend it talks to

Configure `.env.local` (gitignored). These are read by `vite.config.ts` through
`loadEnv`, which is why they carry no `VITE_` prefix — they configure the dev
proxy, not the app, and nothing in `src/` reads an env var at runtime.

```
# The original experimental test server. If you don't know what it is,
# you can't do it!
TESTSERVER_HOST=xxxxxx
TESTSERVER_PORT=19197

# The new Django stack in Apps/Palimpsest.
PALIMPSEST_HOST=localhost
PALIMPSEST_PORT=19297
```

Then:

```sh
npm run dev        # the old test server (the default)
npm run dev:new    # the new stack in Apps/Palimpsest
```

`npm run dev` with no `API_SERVER` set behaves exactly as it always has, so the
old server stays the default and reverting is never more than removing a line.
To make the new stack the default for a while, put `API_SERVER=new` in
`.env.local`; delete it to go back.

The app's own URLs do not change when you switch. It still sends
`/testbooks/api/v1/...` and `/teststudy/api/v1/...`; the dev proxy rewrites those
to the new server's canonical `/api/vault/...` and `/api/study/...`. See
[`Documentation/Planning/BackendMigration.md`](../../Documentation/Planning/BackendMigration.md).

Two notes when pointing at the new stack:

* **Log out first.** The stored token came from the other server, and the router
  only checks that a token exists — so you would appear to be logged in while
  every request 401s.
* `/media/` always stays on the old server, so book thumbnails keep working.
* Django's admin is at `/django-admin/` on the stack's own port. `/admin` in this
  app is the app's own staff area and is deliberately not proxied.

## Build

```sh
npm run build
```

Output goes to `../Palimpsest/static` with fixed, unhashed filenames
(`palimpsest-web.js`, `palimpsest-web.css`, `shoelace.js`, `shoelace.css`) and
**no `index.html`** — `rollupOptions.input` replaces Vite's default HTML entry.
The production HTML shell is committed separately at `Apps/Palimpsest/web/index.html`,
outside the output directory, because `emptyOutDir: true` wipes it on every build.
If you change `index.html` here, change that one too.

## Tests

```sh
npm test
```

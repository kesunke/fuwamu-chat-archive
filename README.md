# fuwamu-chat-archive

Aggregates each viewer's earliest-ever chat comment across the archived live streams of Yoiyume Fuwamu Ch., and publishes the result as a static page (GitHub Pages / `docs/index.html`).

## How it works

All chat data lives in a [Turso](https://turso.tech/) (libSQL) database, queried over its
HTTP API (plain `requests`/`fetch`, no native client needed).

- `docs/index.html` (first-comment ledger) is a static file generated from the DB and
  published as-is via GitHub Pages.
- `docs/search/` (full-comment search) is a static shell that queries a small Cloudflare
  Worker (`worker/`) on every search, which in turn queries the DB directly and returns
  just that page of results. This avoids shipping the entire (ever-growing) messages table
  to the browser just to search it.

- `scripts/db.py` — thin wrapper around Turso's HTTP API (reads `TURSO_DATABASE_URL` / `TURSO_AUTH_TOKEN`)
- `scripts/update_data.py` — checks the channel's stream list and fetches chat **only for archives not yet processed**, inserting new messages/authors into the DB
- `scripts/build_site.py` — regenerates `docs/index.html` (the first-comment ledger) from the DB and `template.html`
- `scripts/migrate_to_db.py` — one-time script that populated the DB from this project's original JSON-file storage (kept for reference; refuses to re-run once `messages` is non-empty)
- `worker/` — Cloudflare Worker backing `docs/search/`'s search box (`GET /search?q=...&kind=...&member=...&page=...`); deployed manually with `npx wrangler deploy` from that directory, not by CI
- `.github/workflows/update.yml` — runs `update_data.py` + `build_site.py` daily at 00:00 JST via GitHub Actions, committing and pushing any changes to `docs/`

## Enabling GitHub Pages (one-time, manual)

1. Repo Settings → Pages
2. Set Source to `Deploy from a branch`, Branch to `main`, folder to `/docs`, then Save

The site will be live at `https://kesunke.github.io/fuwamu-chat-archive/` within a few minutes, and will keep updating automatically whenever Actions pushes a new `docs/index.html`.

## Database setup (one-time, manual)

1. Create a Turso database and an auth token with write access.
2. Add two repository secrets (Settings → Secrets and variables → Actions): `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`.
3. For local runs, set the same two values as environment variables.

## Search API setup (one-time, manual)

The search page's Worker (`worker/`) needs its own copy of the Turso credentials, set as
Cloudflare Worker secrets (not GitHub secrets):

```
cd worker
npm install
npx wrangler login
npx wrangler secret put TURSO_DATABASE_URL
npx wrangler secret put TURSO_AUTH_TOKEN
npx wrangler deploy
```

If redeploying after editing `worker/src/index.js`, just re-run `npx wrangler deploy` — the
secrets persist across deploys.

## Member-only streams (optional)

If a new archive is members-only, the plain (unauthenticated) chat fetch fails and the video is parked with `status = 'pending'` in the `videos` table. To fetch those too, add a repository secret named `YT_COOKIES` (Settings → Secrets and variables → Actions) containing the full contents of a `cookies.txt` file exported with a browser extension (e.g. "Get cookies.txt LOCALLY").

Once seeded, the cookie keeps itself alive: `update_data.py` stores the working cookie in the DB (`settings` table) and overwrites it there with whatever yt-dlp rotates it to after each run, so a session renews itself as long as members-only videos keep showing up. The `YT_COOKIES` secret only matters again if the session ever gets fully invalidated (sign-out, password change, etc.) — re-export `cookies.txt` and update the secret, and the next run detects the changed secret and adopts it over the stale DB copy. A failure never blocks other archives or the site rebuild — the video just stays pending and is retried automatically next time a valid cookie is available.

## Running manually

Actions tab → `Update chat archive` → `Run workflow` to trigger an update at any time.

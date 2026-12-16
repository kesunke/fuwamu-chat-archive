# fuwamu-chat-archive

Aggregates each viewer's earliest-ever chat comment across the archived live streams of Yoiyume Fuwamu Ch., and publishes the result as a static page (GitHub Pages / `docs/index.html`).

## How it works

- `data/` — aggregated data (each author's earliest comment, plus a cache of emoji/sticker images)
- `scripts/update_data.py` — checks the channel's stream list and fetches chat **only for archives not yet processed**, folding any new authors into `data/aggregate.json`
- `scripts/build_site.py` — regenerates `docs/index.html` from `data/aggregate.json` and `template.html`
- `.github/workflows/update.yml` — runs both scripts daily at 00:00 JST via GitHub Actions, committing and pushing any changes

## Enabling GitHub Pages (one-time, manual)

1. Repo Settings → Pages
2. Set Source to `Deploy from a branch`, Branch to `main`, folder to `/docs`, then Save

The site will be live at `https://kesunke.github.io/fuwamu-chat-archive/` within a few minutes, and will keep updating automatically whenever Actions pushes a new `docs/index.html`.

## Member-only streams (optional)

If a new archive is members-only, the plain (unauthenticated) chat fetch fails and the video is parked in `data/pending_member.json`. To fetch those too, add a repository secret named `YT_COOKIES` (Settings → Secrets and variables → Actions) containing the full contents of a `cookies.txt` file exported with a browser extension (e.g. "Get cookies.txt LOCALLY").

These cookies expire over time. If new members-only streams keep failing, re-export `cookies.txt` and update the secret. A failure never blocks other archives or the site rebuild — the video just stays in `pending_member.json` and is retried automatically next time a valid cookie is available.

## Running manually

Actions tab → `Update chat archive` → `Run workflow` to trigger an update at any time.

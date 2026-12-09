# space-news — openmoon.gg's Today-in-space feed

The little news list on the victory page reads this file instead of being baked into
the game, so it can grow without shipping a game build.

- `space-news.json` — the published feed. The game fetches it at
  `https://0downtime.github.io/space-news/space-news.json` (GitHub Pages, CORS `*`)
  and keeps the list shipped in its own build as the offline fallback, so this repo
  being down or stale changes nothing a player can see.
- `build_feed.py` — pulls NASA's own RSS feeds, keeps what matters to someone who
  just finished a run, and **verifies every link**: HTTP 200 after redirects, plus
  the linked page's own `<title>` must carry words from the headline. That is the
  rule one 404 link taught us. Run `python3 build_feed.py` to rebuild locally.
- `.github/workflows/refresh.yml` — Mondays 09:17 UTC, no secrets: builds the feed
  and commits it only if there are verified changes. A thin week leaves the
  published file alone; a failed run changes nothing.

# Decodo live data kit (Claude Code + Web Data API)

Everything from the video "Claude Code Can't Browse the Web. I Gave It Live Data".

- `watch.py`            one /search per service I run, writes brief.md (test 1)
- `radar/radar.py`      the upgrade radar Claude Code wrote (663 lines, test 3)
- `kb.py`               map + crawl the upgrade docs into kb/ (test 2)
- `docker-compose.yml`  the staged stack with deliberately old versions
- `prompts/`            the exact prompts of the radar build and the two upgrade races
- `tools_table.py`      the "which tool for which page" table
- `xray.py`             one website in, a one page dossier out: /map, /crawl, /scrape and /search together (`python3 xray.py https://example.com`)
- `race_summary.py`     summary of the two upgrade runs
- `raw-results/`        the real results of every test (no keys inside)

Put your key in the environment variable DECODO_AUTH_TOKEN. Free plan: up to 10,000 requests per month, no credit card.

Note: the passwords in docker-compose.yml are throw-away lab values for a test server, replace them with your own.
License: MIT.

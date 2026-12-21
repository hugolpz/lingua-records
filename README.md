# lingua-records

Database and public read-only JSON API of the [Lingua Libre](https://lingualibre.org) recordings on Wikimedia Commons: who recorded what, in which language, when. Built for dashboards (activity reports, insights), dictionaries (batch filename lookups) and statistics.

Design: [docs/files-database.md](docs/files-database.md). Tasks: [todo.md](todo.md).

## Stack

Django 5.2 LTS, Django REST Framework, MariaDB (`utf8mb4`), Node.js for the Commons sync with [`@hugolpz/lingualibre`](https://www.npmjs.com/package/@hugolpz/lingualibre). Settings in `config.ini`, like the Lingua Libre app.

## Set up locally

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # or: uv venv && uv pip install -r requirements.txt
npm ci
cp config.ini.sample config.ini   # then fill in the database (and bot) settings; keep it private
.venv/bin/python manage.py migrate
.venv/bin/python manage.py import_dump --type languages
```

## Start everything

```bash
./start.sh build            # once: tables, languages, every recording from Commons (hours); build --languages ppl,oci for a few
./start.sh                  # the API and the live sync, in the background; --deck adds lingua-deck (../../lingua-deck)
./start.sh status           # what runs, and how far behind the live sync is
./start.sh stop [api|live|deck]
```

Logs and PIDs in `tmp/`. The steps it runs are below.

## Load recordings

```bash
npm run backfill -- --languages ppl,oci,que --output tmp/backfill.ndjson   # --anonymous without a bot password
.venv/bin/python manage.py import_dump --type files --file tmp/backfill.ndjson
```

`--all` reads every language category; `--since 2026-11-01` only newer files. Re-running both steps updates rows in place.

## Follow Commons live

```bash
.venv/bin/python manage.py live_sync --log tmp/live.log      # runs until stopped; resumes where it left off; one line per change
.venv/bin/python manage.py live_sync --since 2026-12-19T19:50:00Z --duration 90   # replay a window, then stop
```

It applies Lingua Libre uploads, moves and deletions from Wikimedia EventStreams. `/api/v1/status` shows its position and heartbeat.

## Use the API

```bash
.venv/bin/python manage.py runserver
```

Every route and parameter: http://127.0.0.1:8000/api/v1/docs/. Examples:

- `/api/v1/records?language=Q1186896&limit=10` — newest Nawat recordings
- `/api/v1/records?titles=File:LL-Q1186896_(ppl)-AliciaMarroquin-yultaketzalis_tapajtiani.wav` — lookup by title
- `/api/v1/records/count?transcription=wasi&transcriptionmatch=contains`
- `/api/v1/stats/timeseries?interval=month&groupby=language&top=5` — monthly uploads per language
- `/api/v1/stats/groups?groupby=recordist&period=2026&limit=20` — top recordists of 2026
- `/api/v1/stats/summary?language=Q5218` — totals and 24h/7d/30d activity for Quechua
- `/api/v1/languages?hasrecords=1`, `/api/v1/recordists/AliciaMarroquin`, `/api/v1/status`

Read-only: `GET`, `HEAD`, `OPTIONS`. Several values with `|`, pages with `limit` and `continue`, errors as `{"error": {"code", "info", "param"}}`.

## Tests

```bash
.venv/bin/python manage.py test records
```

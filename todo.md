# TODO

Goal 2 of the Lingua Libre files data project: files database and public API. Moved from hugolpz/lingua-libre-datasets `TODO.md` on 2026-12-19.

Design: [docs/files-database.md](docs/files-database.md). Goal 1 (per-language datasets) and its tasks: [hugolpz/lingua-libre-datasets](https://github.com/hugolpz/lingua-libre-datasets/blob/main/TODO.md).

## Decide

- [x] 1. Source of dates and uploader: Commons API, `streamCategoryRecordings()` over the language subcategories (2026-12-19).
- [x] 2. Schema: flat `records` table plus `languages` (2026-12-19). Benchmark `GROUP BY` on 2M rows.
- [x] 3. Live updates: EventStreams `recentchange`, filtered on `commonswiki` and `LINGUALIBRE_FILENAME` (2026-12-19).
- [x] 4. Repository: [hugolpz/lingua-records](https://github.com/hugolpz/lingua-records), local folder `LingualibreRecordsAPI/` inside the lingua-libre-datasets checkout (2026-12-19).
- [ ] Confirm hosting on Toolforge (ToolsDB).

## Sync ([design](docs/files-database.md#sync))

- [x] `@hugolpz/lingualibre`: the filename parser handles dump titles (0.3.0, 2026-12-18); 0.4.0 adds `streamCategoryRecordings()` and is used by lingua-libre/front-end, lingualibre.org and `LingualibreDownloadToolJS` (2026-12-19; front-end and lingualibre.org changes uncommitted). 0.5.0 (2026-12-19, first release through `release.yml` and npm trusted publishing): `login()` with a bot password for 5,000 items per request, `limit` defaults to `'max'`, ships `data/languages-by-qids.json`.
- [ ] Read-only bot password for the sync (grants: Basic rights, High-volume (bot) access) in `config.ini` `[wikimedia_bot]`; check that `login()` returns `highLimits: true`. 2026-12-19: Commons refused the login ("Incorrect username or password"), so the demo ran anonymously; check the bot password name (`Account@BotPasswordName`) and token at Special:BotPasswords.
- [x] Deep backfill (Node): `sync/backfill.mjs` (`npm run backfill -- --languages ppl,oci,que`, `--categories`, `--all`, `--since`, `--anonymous`): language subcategories → `streamCategoryRecordings()` → `filenameToProperties()` → NDJSON in `tmp/` (2026-12-19).
- [x] Import languages: `manage.py import_dump --type languages`, 10,995 rows from the package, upserted (2026-12-19).
- [x] Import files: `manage.py import_dump --type files --file …ndjson`: checks each row, upserts on the title in batches of 5,000 (keeps `first_uploaded_at`), refreshes the languages' summary columns and `commons_category` (2026-12-19). Titles and names use `utf8mb4_bin`: 111 demo titles differ from another only by case.
- [x] Live worker: `manage.py live_sync` + `sync/live.mjs` (EventStreams uploads, overwrites, reverts, restores, moves, deletions → upsert rule), position in `sync_state`, resume after restarts, `status` fields (2026-12-19). Tried on Commons: 3 Tigre uploads replayed from 19:50 UTC, with page ids and dates; 9 live tests.
- [ ] Run the live worker continuously (locally under systemd or tmux; on Toolforge `toolforge jobs --continuous`), and alert when `live_heartbeat_at` is older than 5 minutes.
- [ ] Backfill checker: `all-titles.gz` vs the database, monthly.
- [ ] `first_uploaded_at` for files with several versions (`iilimit=max`).

## API and deployment

- [x] Scaffold the Django project (`config`, `records`), `requirements.in` / `requirements.txt` (uv), settings from `config.ini` (`config.ini.sample`) modelled on `lingua-libre/lingualibre/settings.py`: Django 5.2.20 LTS, DRF, django-filter, CORS, drf-spectacular (2026-12-19). Docker Compose later.
- [x] Models and indexes: `records`, `languages` (data model in the design), with a 191-character prefix index on `transcription` on MariaDB (2026-12-19). No `locutors` table: the lingua-libre app handles speaker profiles.
- [x] Endpoints, conventions and shared filters of the design's API section: `records` (with `titles` lookups), `records/count`, `stats/timeseries`, `stats/groups`, `stats/summary`, `languages`, `languages/{qid}`, `recordists/{name}`, `status`, `/api/v1/` help, OpenAPI and `/api/v1/docs/` (2026-12-19; 36 API tests).
- [x] Dashboard practices: ETag (without `curtimestamp`, so `304` while unchanged) / `Last-Modified`, `Cache-Control`, throttling, query time limit (10 s, `503 timeout`), zero-filled series (2026-12-19).
- [ ] Server-side cache for stats, keyed on the normalized query and `dataupdated`, when 2M rows make aggregates slow.
- [ ] Performance targets: 1,000 filename lookups/s; a 500,000-file time series in seconds.
- [ ] Toolforge deployment guide (`webservice`, `toolforge jobs` for the worker).

## Local demo

- [x] Local MariaDB: database `lingua_records` (`utf8mb4_unicode_ci`) and password user `lingua_records`, created with `sudo mariadb` and checked (2026-12-19).
- [x] `config.ini` filled: database and bot credentials (2026-12-19).
- [x] Backfill and import `Lingua Libre pronunciation-ppl`, `-oci` (the category only, not its 6 dialect subcategories) and `-que`: 25,722 records (ppl 3,978, oci 14,189, que 7,555, of which quh 6 and qxp 2), backfill 74 s anonymously, import 3 s (2026-12-19). One Gascon file (Q35735, a dialect, title without `(iso)`) has no row in `languages`.
- [x] Try the endpoints on that data: all answer on the demo; paging through 3,978 ppl records takes 8 pages with no duplicates; a daily series split by recordist takes 0.06 s, the full summary 0.1 s (2026-12-19). Examples in README.md.

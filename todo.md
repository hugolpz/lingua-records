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
- [ ] Read-only bot password for the sync (grants: Basic rights, High-volume (bot) access) in `config.ini` `[wikimedia_bot]`; check that `login()` returns `highLimits: true`.
- [ ] Deep backfill (Node): language subcategories → `streamCategoryRecordings()` → `filenameToProperties()` → NDJSON.
- [x] Import languages: `manage.py import_dump --type languages`, 10,995 rows from the package, upserted (2026-12-19).
- [ ] Import files: `manage.py import_dump --type files`, with the upsert rule.
- [ ] Live worker: EventStreams client (uploads, moves, deletions) → upsert rule.
- [ ] Backfill checker: `all-titles.gz` vs the database, monthly.
- [ ] `first_uploaded_at` for files with several versions (`iilimit=max`).

## API and deployment

- [x] Scaffold the Django project (`config`, `records`), `requirements.in` / `requirements.txt` (uv), settings from `config.ini` (`config.ini.sample`) modelled on `lingua-libre/lingualibre/settings.py`: Django 5.2.20 LTS, DRF, django-filter, CORS, drf-spectacular (2026-12-19). Docker Compose later.
- [x] Models and indexes: `records`, `languages` (data model in the design), with a 191-character prefix index on `transcription` on MariaDB (2026-12-19). No `locutors` table: the lingua-libre app handles speaker profiles.
- [ ] Endpoints, conventions and shared filters of the design's API section: `records` (with `titles` lookups), `records/count`, `stats/timeseries`, `stats/groups`, `stats/summary`, `languages`, `recordists/{name}`, `status`, `/api/v1/` help and OpenAPI.
- [ ] Dashboard practices: ETag / `Last-Modified`, `Cache-Control`, throttling, query time limit, zero-filled series.
- [ ] Performance targets: 1,000 filename lookups/s; a 500,000-file time series in seconds.
- [ ] Toolforge deployment guide (`webservice`, `toolforge jobs` for the worker).

## Local demo

- [x] Local MariaDB: database `lingua_records` (`utf8mb4_unicode_ci`) and password user `lingua_records`, created with `sudo mariadb` and checked (2026-12-19).
- [x] `config.ini` filled: database and bot credentials (2026-12-19).
- [ ] Backfill and import `Lingua Libre pronunciation-ppl` (3,983 files), `-oci` (14,254; the category only, not its 6 dialect subcategories) and `-que` (7,533).
- [ ] Try the endpoints on that data (browsable API and `curl` examples).

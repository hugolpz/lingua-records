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
- [ ] Read-only bot password for the sync (grants: Basic rights, High-volume (bot) access) in `.env` as `BOT_USERNAME` / `BOT_PASSWORD`; check that `login()` returns `highLimits: true`.
- [ ] Deep backfill (Node): language subcategories → `streamCategoryRecordings()` → `filenameToProperties()` → NDJSON.
- [ ] Import: `manage.py import_dump --type files|languages`, with the upsert rule.
- [ ] Live worker: EventStreams client (uploads, moves, deletions) → upsert rule.
- [ ] Backfill checker: `all-titles.gz` vs the database, monthly.
- [ ] `first_uploaded_at` for files with several versions (`iilimit=max`).

## API and deployment

- [ ] Scaffold the Django project (`config`, `records`), `requirements.txt`, `.env.example`, Docker Compose.
- [ ] Models and indexes (data model in the design).
- [ ] Endpoints: `files/`, `files/count/`, time series, rankings, aggregates.
- [ ] Performance targets: 1,000 filename lookups/s; a 500,000-file time series in seconds.
- [ ] Toolforge deployment guide (`webservice`, `toolforge jobs` for the worker).

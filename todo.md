# TODO

Goal 2 of the Lingua Libre files data project: files database and public API. Moved from hugolpz/lingua-libre-datasets `TODO.md` on 2026-12-19.

Design: [docs/files-database.md](docs/files-database.md). Goal 1 (per-language datasets) and its tasks: [hugolpz/lingua-libre-datasets](https://github.com/hugolpz/lingua-libre-datasets/blob/main/TODO.md).

## Next session (added 2026-12-20)

- [ ] **Renamed users.** When a user changed username (e.g. User:Eavq → User:Emma vq), all their earlier records show `"parse_warnings": ["uploader-mismatch"]`: the filename keeps the old name, Commons shows the new one as uploader. In the demo, 1,356 of the 1,357 `uploader-mismatch` warnings are `Eavq` / `Emma vq`, and the stats count that person as two recordists (`Eavq` in older filenames, `Emma vq` in newer ones).
  - Read the renames: Commons `list=logevents&letype=renameuser` and global renames on Meta (`letype=gblrename`), into a rename map (table or file, refreshed by the sync).
  - No `uploader-mismatch` when the uploader is the renamed filename name (here, or in `@hugolpz/lingualibre` if the map is passed to `filenameToProperties()`).
  - Decide how stats group one person once: e.g. a `recordist_current` (and `locutor_current`) column next to the filename's name, used by `stats/groups`, `recordists/{name}` and the filters.
- [x] **Bot credentials.** Read-only bot password for the sync (grants: Basic rights, High-volume (bot) access) in `config.ini` `[wikimedia_bot]`. 2026-12-19: Commons refused the login ("Incorrect username or password"), so the demo ran anonymously (500 files per request). Check the name (`Account@BotPasswordName`) and the token at Special:BotPasswords, then `npm run backfill -- --languages ppl --total 20 --output tmp/smoke.ndjson` must print `high limits: true`. Fixed 2026-12-20 (new bot password): `high limits: true`, 5,000 files per request.
- [ ] **Languages sync from Wikidata.** A command (e.g. `manage.py sync_languages`) that loops over the language QIDs (from qids in `languages-by-qids.json` -> `db.languages.qid` and from `db.records.language_qid`'s qids) and reads `https://www.wikidata.org/wiki/Special:EntityData/{qid}.json` (Q150 → `…/Q150.json`) to fill missing properties: `native_label` (P1705), `speakers` (P1098), `latitude` / `longitude` (P625), `ethnologue_status` (P3823), and `iso639_3` (P220) / `iso639_1` (P218) when empty. Else keep empty.
  - Languages with records first, then the other ~11,000; requests in series with the project `User-Agent`, backing off on 429 / 503 (`Retry-After`); `db_source` `wikidata/EntityData`, `db_source_at` stamped; only empty or Wikidata-owned fields overwritten.
  - Also create rows for QIDs that have records but no language row (e.g. Q35735 Gascon, a dialect), with `label` from Wikidata. After the full backfill (2026-12-20), 30 such QIDs: Q107417772, Q1213, Q127386688, Q13195623, Q140193, Q1568, Q1616056, Q1617, Q2681098, Q2779185, Q32956, Q33298, Q35359, Q35735, Q35757, Q35850, Q36350, Q36727, Q36759, Q3706580, Q427614, Q47007453, Q4850727, Q5521363, Q56474, Q688348, Q7979, Q804899, Q942602, Q97211641.
- [ ] **Online deployment.** Confirm hosting on Toolforge (ToolsDB). Deploy: `webservice python3.11`, ToolsDB credentials from `~/replica.my.cnf`, `config.ini` with `production = true`, `migrate`, `import_dump --type languages`, a full backfill (`--all`, needs the bot), then `live_sync` as a continuous job (`toolforge jobs run live-sync --continuous`), with an alert when `live_heartbeat_at` is older than 5 minutes. Write the deployment guide (`docs/`).
- [ ] **Checker via dump.** Compare Commons `all-titles.gz` (all `LL-…` file titles) with the database, monthly: titles missing from the database go through the upsert rule (file info, redirect check); rows missing from the dump are flagged in `db_notes` (deleted or moved). `db_source` `commonswiki/all-titles`. Can reuse the title list code of lingua-libre-datasets (Goal 1).
- [x] There is endpoint /languages/, but no /recordists/. Why ? Because `/groups/` and others.
- [x] Delete `.env`: settings are in `config.ini`; it held only an old copy (moved to the trash, 2026-12-20).
- [x] **Full backfill** of the 419 direct subcategories of `Category:Lingua Libre pronunciation by language`, with the bot (2026-12-20): 1,655,251 rows (1.1 GB NDJSON), about 1 h in two runs (a network error stopped the first inside fra after 795,638 rows; `--resume` finished it); import 5 min 46 s. Database: 1,662,680 records (plus the 7,420 que and 6 quh demo rows, see below, and 3 live Tigre rows), 357 languages with records. 391 categories match Commons' counts exactly; every missing file has a title outside `LL-Q…` (see below). Parse warnings: 40,754 `uploader-mismatch`, 20,855 `no-iso`, 594 `ambiguous-split`, 2 `no-word`; 117 titles not parsed.
- [ ] **`@hugolpz/lingualibre`: retry network errors and HTTP 5xx in `fetchJson()`** (now only 429 and 503), with the same `continue` token, so a failure resumes the request instead of re-reading a whole category (the backfill now re-reads it: up to 5 attempts, `--resume`). Release 0.5.1.
- [ ] **Decide: second-level subcategories.** `--all` reads direct subcategories only. 16 of them have 28 subcategories with 60,159 files: oci `other (Q117707514)` 20,074, `lnc` 5,316, `gsc` 4,908; `que` 7,555 (now a category redirect to `-qxp`, files not moved yet; its demo rows are in the database); yue `other (Q9186)` 7,410; ory `Baleswari Odia` 5,570; kur `kmr` 3,857; eng `other (Q7976)` 1,751 and `(Q7979)` 969; cbk 1,000; scn 626; cat 267… Option: `--depth 2`.
- [ ] **Decide: titles outside the `LL-Q…` pattern** (left out by design): the older Lingua Libre format `LL-Moroccan Arabic (Q56426) (ary)-Ali (Opsylac)-….wav` (92 in ary; count it elsewhere), and non-Lingua Libre names filed in these categories: ory `Or-Asutosha-….wav` 3,737, aen `Armenian Sign Language (ArSL) - 1.webm` 1,211, `Old-Lingua Libre pronunciation-eus` `Eus-….ogg` 469. The old `LL-Label (Qid) (iso)-…` format could be parsed by `filenameToProperties()`.
- [ ] **Stats speed at 1.66M rows** (2026-12-20, local MariaDB): lists, lookups, exact and prefix searches, `recordists/{name}`, `languages` answer in 0.01–0.05 s; `records/count` 0.7 s; `transcriptionmatch=contains` 4.2 s; `stats/groups` 1–3.4 s; `stats/timeseries?groupby=language` 3.7 s. **`503 timeout` (10 s)**: `stats/summary` without filters and `stats/timeseries?interval=month&metric=records|recordists`; `stats/summary?language=Q150` 7.3 s. Ideas: the summary's 24h/7d/30d windows as date-range queries on the index instead of conditional counts over all rows; distinct `transcriptions` (TEXT) only on request; summary tables refreshed by the sync (per language × month: records, plus distinct recordists / locutors); the server-side cache below.
  - [x] `records_monthly` (language × month × recordist) for `stats/timeseries` by month, quarter or year: 0.01–0.03 s instead of 2–10 s or timeouts (2026-12-21, docs/files-database.md, Summary table). Still open: `stats/summary`, `stats/groups`, timeseries by day or week, `locutors`.

## Decide

- [x] 1. Source of dates and uploader: Commons API, `streamCategoryRecordings()` over the language subcategories (2026-12-19).
- [x] 2. Schema: flat `records` table plus `languages` (2026-12-19). Benchmark `GROUP BY` on 2M rows.
- [x] 3. Live updates: EventStreams `recentchange`, filtered on `commonswiki` and `LINGUALIBRE_FILENAME` (2026-12-19).
- [x] 4. Repository: [hugolpz/lingua-records](https://github.com/hugolpz/lingua-records), local folder `LingualibreRecordsAPI/` inside the lingua-libre-datasets checkout (2026-12-19).

## Sync ([design](docs/files-database.md#sync))

- [x] `@hugolpz/lingualibre`: the filename parser handles dump titles (0.3.0, 2026-12-18); 0.4.0 adds `streamCategoryRecordings()` and is used by lingua-libre/front-end, lingualibre.org and `LingualibreDownloadToolJS` (2026-12-19; front-end and lingualibre.org changes uncommitted). 0.5.0 (2026-12-19, first release through `release.yml` and npm trusted publishing): `login()` with a bot password for 5,000 items per request, `limit` defaults to `'max'`, ships `data/languages-by-qids.json`.
- [x] Deep backfill (Node): `sync/backfill.mjs` (`npm run backfill -- --languages ppl,oci,que`, `--categories`, `--all`, `--since`, `--anonymous`): language subcategories → `streamCategoryRecordings()` → `filenameToProperties()` → NDJSON in `tmp/` (2026-12-19).
- [x] Import languages: `manage.py import_dump --type languages`, 10,995 rows from the package, upserted (2026-12-19).
- [x] Import files: `manage.py import_dump --type files --file …ndjson`: checks each row, upserts on the title in batches of 5,000 (keeps `first_uploaded_at`), refreshes the languages' summary columns and `commons_category` (2026-12-19). Titles and names use `utf8mb4_bin`: 111 demo titles differ from another only by case.
- [x] Live worker: `manage.py live_sync` + `sync/live.mjs` (EventStreams uploads, overwrites, reverts, restores, moves, deletions → upsert rule), position in `sync_state`, resume after restarts, `status` fields (2026-12-19). Tried on Commons: 3 Tigre uploads replayed from 19:50 UTC, with page ids and dates; 9 live tests.
- [ ] `first_uploaded_at` for files with several versions (`iilimit=max`).

## API and deployment

- [x] Scaffold the Django project (`config`, `records`), `requirements.in` / `requirements.txt` (uv), settings from `config.ini` (`config.ini.sample`) modelled on `lingua-libre/lingualibre/settings.py`: Django 5.2.20 LTS, DRF, django-filter, CORS, drf-spectacular (2026-12-19). Docker Compose later.
- [x] Models and indexes: `records`, `languages` (data model in the design), with a 191-character prefix index on `transcription` on MariaDB (2026-12-19). No `locutors` table: the lingua-libre app handles speaker profiles.
- [x] Endpoints, conventions and shared filters of the design's API section: `records` (with `titles` lookups), `records/count`, `stats/timeseries`, `stats/groups`, `stats/summary`, `languages`, `languages/{qid}`, `recordists/{name}`, `status`, `/api/v1/` help, OpenAPI and `/api/v1/docs/` (2026-12-19; 36 API tests).
- [x] Dashboard practices: ETag (without `curtimestamp`, so `304` while unchanged) / `Last-Modified`, `Cache-Control`, throttling, query time limit (10 s, `503 timeout`), zero-filled series (2026-12-19).
- [ ] Server-side cache for stats, keyed on the normalized query and `dataupdated`, when 2M rows make aggregates slow.
- [ ] Performance targets: 1,000 filename lookups/s; a 500,000-file time series in seconds.

## Local demo

- [x] Local MariaDB: database `lingua_records` (`utf8mb4_unicode_ci`) and password user `lingua_records`, created with `sudo mariadb` and checked (2026-12-19).
- [x] `config.ini` filled: database and bot credentials (2026-12-19).
- [x] Backfill and import `Lingua Libre pronunciation-ppl`, `-oci` (the category only, not its 6 dialect subcategories) and `-que`: 25,722 records (ppl 3,978, oci 14,189, que 7,555, of which quh 6 and qxp 2), backfill 74 s anonymously, import 3 s (2026-12-19). One Gascon file (Q35735, a dialect, title without `(iso)`) has no row in `languages`.
- [x] Try the endpoints on that data: all answer on the demo; paging through 3,978 ppl records takes 8 pages with no duplicates; a daily series split by recordist takes 0.06 s, the full summary 0.1 s (2026-12-19). Examples in README.md.

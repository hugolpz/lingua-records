# Goal 2: Lingua Libre files database and API

Design. Tasks: [todo.md](../todo.md). Project overview: [README.md](https://github.com/hugolpz/lingua-libre-datasets/blob/main/README.md) in hugolpz/lingua-libre-datasets.

A fast, read-only copy of the metadata of every Lingua Libre recording on Commons, with a public JSON API for reactive dashboards (insights, activity reports), statistics and dictionaries.

Merged on 2026-12-18 from the former TODO.md, todo2.md and init.md. Moved from hugolpz/lingua-libre-datasets `docs/` on 2026-12-19.

## Why

- The Commons API is too slow for this: `categorymembers` gives 500 files per request (5,000 for bots), `pageids` lookups 50 (500 for bots). SPARQL and Wikibase are being phased out.
- Needs: dictionaries calling over 1,000 filenames/s; a time series of a 500,000-file language in a few seconds; 2M files today, maybe 10M in 10 years.

## Decided

- **Source of truth: Commons, read through the API.** Slow but versatile: it runs on any server, even a small VPS without the Toolforge replicas.
  - Files and their info come from `@hugolpz/lingualibre` `streamCategoryRecordings()` over the subcategories of [`Category:Lingua Libre pronunciation by language`](https://commons.wikimedia.org/wiki/Category:Lingua_Libre_pronunciation_by_language) (419 language categories on 2026-12-19). It gives the current title, page id, uploader, date, URL and size of each file's latest version: about 4,000 requests for 2M files anonymously (500 per request), about 400 logged in as a bot (5,000 per request, `login()` from 0.5.0).
  - The subcategories are listed first (`list=categorymembers&cmtype=subcat`): `streamCategoryRecordings()` takes category names, it does not walk subcategories.
  - `imageinfo` describes the latest version only: `first_uploaded_at` needs the file history (`iilimit=max`) where a file has several versions.
- **Filename parsing**: npm [`@hugolpz/lingualibre`](https://www.npmjs.com/package/@hugolpz/lingualibre) ≥ 0.5.0 (source [hugolpz/lingualibre-records](https://github.com/hugolpz/lingualibre-records)), `filenameToProperties`. Single source of truth, also used by lingua-libre/front-end and lingualibre.org. Works on titles without the uploader; problems come back in `warnings`, stored in `parse_warnings`. The backend is Python, so the Node steps live in this repo (`package.json`, `@hugolpz/lingualibre` ^0.5.0) and write NDJSON for the importer.
- **Schema: one flat `records` table**, plus a `languages` table joined on `language_qid`. Every field of a row comes from one filename and one file, and recordists and locutors have no other attributes here, so normalized `Locutor` / `Recordist` tables would add joins and make upserts harder for little gain. Indexes on `language_qid`, `recordist`, `locutor` and the dates serve the `GROUP BY` / `COUNT(DISTINCT)` queries; benchmark them on 2M rows in MariaDB, and add summary tables refreshed at import only if they are too slow.
  - **Summary table `records_monthly`** (2026-12-21): distinct recordists per month over many languages took 10–15 s on 1.7M records, past the 10 s query limit. See [Summary table](#summary-table-records_monthly).
  - **No `locutors` table** (2026-12-19): speaker profiles (gender, place of residence, year of birth, languages, licence) belong to the lingua-libre app (`lingua-libre/locutors/`), which handles that data. This database keeps only the `locutor` name parsed from the filename; a client that needs a profile asks the lingua-libre app.
- **Live updates: EventStreams `recentchange`**, filtered on `wiki == 'commonswiki'` and the title (`LINGUALIBRE_FILENAME`, `^File:LL-Q\d+.*\.(wav|ogg|webm)$`). It works whatever OAuth consumer or tool uploaded the file, unlike filtering on the Lingua Libre consumers 14580, 14996, 15019. Uploads come as log events (`log_type: upload`); moves and deletions (`move`, `delete`) also matter, as they rename or remove rows.
- **Titles from dumps, as a checker**: `commonswiki-YYYYMMDD-all-titles.gz` (~1.7 GB, monthly) fetched with `CommonsDownloadTool/helpers/titles_fetcher.py -n 6 -x LL-Q` which producing`lingua-libre-filesdata/CommonsDownloadTool/tmp/titles.txt` (76MB),
  - Not affected by the January 2027 sunset of six legacy XML dumps ([Legacy content dumps sunset](https://wikitech.wikimedia.org/wiki/Legacy_content_dumps_sunset), checked 2026-12-18).
  - all-titles also lists redirects (moved files), unflagged: each title it adds goes through the redirect check of the upsert rule.
- **Stack**, modelled on the lingua-libre app (`lingua-libre/lingualibre/settings.py`, `requirements.txt`, `docker-compose.yml`), newer versions allowed: Python 3.11+, Django 5.2 LTS or newer, Django REST Framework, django-filter, django-cors-headers, `mysqlclient`, MariaDB `utf8mb4`.
  - **Settings in `config.ini`** (gitignored; `config.ini.sample` committed), read with `configparser` as in lingua-libre (2026-12-19): `[deployment]` `production`, `localhost`, `allowed_hosts`; `[security]` `django_secret_key`; `[database]` `host`, `port`, `name`, `user`, `password`; `[wikimedia_bot]` `username`, `password` for the Node sync, which reads the same file. The environment variables `BOT_USERNAME` / `BOT_PASSWORD` override `[wikimedia_bot]` (Toolforge envvars). `DEBUG` is off in production, which also sets `STRICT_TRANS_TABLES`.
  - Local dev: the local MariaDB (11.8; no Docker on this machine): database `lingua_records` (`utf8mb4_unicode_ci`) and password user `lingua_records`, created 2026-12-19; credentials in `config.ini`. `records.title`, `recordist`, `locutor` and `last_uploader` use `utf8mb4_bin`: Commons titles and usernames are case-sensitive, and the default collation would merge titles that differ only by case. Declared on the fields with `db_collation=settings.BINARY_COLLATION` (`BINARY` on SQLite for the tests). Docker Compose (`web`, `db`, `stream_worker`) can come later, like lingua-libre's.
  - Tests: SQLite when `test` is in `sys.argv`, as in lingua-libre; the `GROUP BY` benchmark runs on MariaDB.
  - **One initial migration** (2026-12-21): never deployed, so the seven migrations of the first days were folded into `0001_initial`, and the local database rebuilt from it (`revision_id`, never filled, dropped). Once deployed, schema changes get migrations again.
  - Production: Toolforge (`webservice python3.11 start`, ToolsDB, credentials from `~/replica.my.cnf` through `read_default_file`, as in lingua-libre). Toolforge has no systemd: long-running workers go through `toolforge jobs`.
- **Repository**: [hugolpz/lingua-records](https://github.com/hugolpz/lingua-records), cloned at `LingualibreRecordsAPI/` inside the hugolpz/lingua-libre-datasets checkout, next to the Goal 1 scripts (2026-12-19). It is its own git repo, ignored there.
- **Hosting**: Toolforge (ToolsDB), to confirm. With the API as source, no replica is needed, so a Cloud VPS would work too.

## Sync

Three ways to fill the database, all through the same upsert rule.

| Axis | Role | Source | `db_source` |
| --- | --- | --- | --- |
| Live | Main | EventStreams `recentchange`: Commons uploads, moves and deletions, filtered on matching titles | `EventStreams/recentchange` |
| Deep backfill (all) | Main | `streamCategoryRecordings()` over all language subcategories: rebuilds the whole database from Commons, the source of truth. With `since`, it also fills a gap after the live worker was down | `API/streamCategoryRecordings` |
| Backfill checker | Secondary | `all-titles.gz`: all matching filenames. Titles missing from the database are fetched and upserted; rows missing from the dump are flagged in `db_notes` (deleted or moved) | `commonswiki/all-titles` |

### Upsert rule

Check legitimacy, then upsert:

1. **Legitimate title**: it matches `LINGUALIBRE_FILENAME`, and `filenameToProperties()` returns properties (not `null`).
2. **Not in the database**: parse it with `@hugolpz/lingualibre` and get the required data (page id, uploader, dates) from the API. Titles from `streamCategoryRecordings()` already carry it; titles from EventStreams or all-titles need a `prop=imageinfo` request (50 titles per request).
3. **Not a redirect**: the API returns file info for it (`imageinfo`) and no `redirect` flag. Category members are never redirects; titles from all-titles can be.
4. **Upsert** the row with `parse_warnings`, `db_source`, `db_source_at`, `db_updated_at` and `db_notes` (problems found).

A title already in the database is updated with what the source brings (e.g. a new uploader and date after a re-upload), and its `db_source`, `db_source_at` and `db_updated_at` columns are stamped.

## Data model (draft)

### Schema

Four tables. `records` holds the data; `languages` describes the languages; `records_monthly` is computed from `records`; `sync_state` belongs to the live worker. Solid lines are foreign keys, the dotted line a derived table.

```mermaid
erDiagram
    languages ||--o{ records : "language_qid"
    languages ||--o{ records_monthly : "language_qid"
    records }|..o| records_monthly : "counted in"

    languages {
        varchar(32) qid PK "Wikidata QID, e.g. Q150"
        varchar(255) label "English label"
        varchar(255) native_label
        varchar(16) type "spoken or signed"
        varchar(16) iso639_3
        varchar(8) iso639_1
        varchar(32) lingualibre_id
        varchar(255) commons_category
        bigint speakers "planned, Wikidata P1098"
        float latitude "planned, Wikidata P625"
        float longitude "planned, Wikidata P625"
        varchar(32) ethnologue_status "planned, Wikidata P3823"
        int records_count "summary column"
        int recordists_count "summary column"
        int locutors_count "summary column"
        datetime first_uploaded_at "summary column"
        datetime last_uploaded_at "summary column"
        varchar(64) db_source
        datetime db_source_at
        datetime db_created_at
        datetime db_updated_at
    }

    records {
        bigint id PK
        varchar(255) title UK "without File:, binary collation"
        bigint page_id UK
        varchar(32) language_qid FK "no database constraint"
        varchar(16) iso639_3
        varchar(255) recordist "binary collation"
        varchar(255) locutor "binary collation"
        text transcription "prefix index"
        varchar(255) qualifier
        varchar(32) media_type
        json parse_warnings
        varchar(255) last_uploader "binary collation"
        datetime first_uploaded_at
        datetime last_uploaded_at
        varchar(2000) url
        bigint size
        varchar(64) db_source
        datetime db_source_at
        datetime db_created_at
        datetime db_updated_at
        json db_notes
    }

    records_monthly {
        bigint id PK
        varchar(32) language_qid FK,UK "no database constraint"
        datetime month UK "first instant of the UTC month"
        varchar(255) recordist UK "binary collation"
        int records "files in this language, month, recordist"
    }

    sync_state {
        varchar(32) name PK "live"
        datetime last_event_at
        text last_event_id "EventStreams Last-Event-ID"
        datetime heartbeat_at
        datetime started_at
        json counts
    }
```

Notation: crow's foot cardinality (`||` exactly one, `o{` zero or more, `}|` one or more, `o|` zero or one); `PK` primary key, `FK` foreign key, `UK` part of a unique key. `language_qid` refers to `languages.qid` without a database constraint (titles can carry QIDs missing from `languages`). A record is counted in exactly one `records_monthly` row, none when it has no `first_uploaded_at`. Indexes are listed with each table below.

### Tables

Field names follow the `@hugolpz/lingualibre` properties. The old drafts used `author`/`username`, `expression`/`item`, `upload_date`/`created_at`.

`records`, one row per current file:

| Field | Source | Notes |
| --- | --- | --- |
| `title` | API, EventStreams or dump | Unique. Without `File:`, with spaces. |
| `page_id` | API | |
| `language_qid` | parser `P407` | Indexed |
| `iso639_3` | parser | Indexed with `first_uploaded_at` (filter `iso639_3=ron`: all 24,123 Romanian rows in 0.8 s, 6.5 s before). `null` for early titles. |
| `recordist` | parser `P10893` | Indexed. Lingua Libre user who recorded. |
| `locutor` | parser `P10894` | Indexed. Speaker; often the recordist, not always. |
| `transcription` | parser `P9533` | `TEXT`: sentences can exceed 2,000 characters; prefix index |
| `qualifier` | parser | e.g. `fruit` in `avocat (fruit)` |
| `media_type` | parser `P1163` | `audio/wav`, `audio/ogg`, `video/webm` |
| `last_uploader` | API | Commons account of the latest version: differs from the recordist on re-uploads and bot uploads |
| `first_uploaded_at`, `last_uploaded_at` | API | Indexed. Equal unless the file was uploaded again. `imageinfo` gives the latest version; see Decided. |
| `url`, `size` | API | File URL on upload.wikimedia.org, size in bytes |
| `parse_warnings` | parser `warnings` | JSON array of codes (`no-iso`, `ambiguous-split`…). About the filename: can be recomputed from `title`. |

Database metadata, prefixed `db_`: they describe the row, not the file, and the API can leave them out by prefix.

| Field | Source | Notes |
| --- | --- | --- |
| `db_source` | sync | How the row was last written: `API/{functionName}` (e.g. `API/streamCategoryRecordings`), `EventStreams/recentchange` or `commonswiki/all-titles` |
| `db_source_at` | sync | When the data was read from that source: API read time, event time, or dump date at 00:00 UTC (e.g. `2026-12-01`). Can be older than `db_updated_at`. |
| `db_created_at` | database | When the row was first written (`auto_now_add`) |
| `db_updated_at` | database | Last time the row was created, updated or upserted (`auto_now`) |
| `db_notes` | sync | JSON array of problems found during sync, e.g. missing from the dump, redirect |

Composite indexes: (`language_qid`, `first_uploaded_at`), (`recordist`, `first_uploaded_at`), (`locutor`, `first_uploaded_at`).

`languages`, one row per language QID (draft). Source: `node_modules/@hugolpz/lingualibre/data/languages-by-qids.json` (after `npm ci`), 10,995 languages, imported with `manage.py import_dump --type languages`.

| Field | Source | Notes |
| --- | --- | --- |
| `qid` | `value` | Primary key, e.g. `Q150`. `records.language_qid` refers to it without a database constraint: titles can carry QIDs missing from the file (e.g. `Q427614`). |
| `label` | `label` | English label, always set |
| `native_label` | `nativeLabel` | Autonym; only 3 so far |
| `type` | `type` | `spoken` (10,747) or `signed` (248). Indexed. |
| `iso639_3` | `iso639_3` (Wikidata P220) | Indexed; set for 7,934 |
| `iso639_1` | `iso639_1` (Wikidata P218) | Set for 172 |
| `lingualibre_id` | `lingualibreId` | Item of the former Lingua Libre Wikibase, e.g. `Q21`; set for 660 |
| `commons_category` | backfill | Its Commons category, e.g. `Lingua Libre pronunciation-fra`; `null` when none. Lets the backfill and the checker go from a language to its category. |
| `speakers` | Wikidata P1098 | Planned: number of speakers |
| `latitude`, `longitude` | Wikidata P625 | Planned: coordinate location, for maps |
| `ethnologue_status` | Wikidata P3823 | Planned: Ethnologue language status (item QID) |
| `records_count`, `recordists_count`, `locutors_count`, `first_uploaded_at`, `last_uploaded_at` | computed | Summary columns refreshed after each import and by the live worker, so language lists and maps need no `GROUP BY` over `records` |
| `db_source`, `db_source_at`, `db_created_at`, `db_updated_at` | sync | As in `records`; e.g. `db_source` = `npm/@hugolpz/lingualibre@0.5.0` |

### Summary table `records_monthly`

Added 2026-12-21 (code in `records/monthly.py`). One row per language, month of first upload and recordist, with the number of files:

| `language_qid` | `month` | `recordist` | `records` |
| --- | --- | --- | --- |
| `Q150` | `2024-03-01T00:00:00Z` | `Alice` | 3 |
| `Q150` | `2024-03-01T00:00:00Z` | `Bob` | 120 |
| `Q1860` | `2024-03-01T00:00:00Z` | `Alice` | 5 |

- **Why**: monthly charts count distinct recordists over a language selection. On `records`, MariaDB reads one row per file (1.2M for every language but French) and looks up the recordist of each, as the (`language_qid`, `first_uploaded_at`) index does not hold it: 10–15 s, past the 10 s limit (`503 timeout`). A recordist records many files in one language in one month, so 1,662,747 records fold into 7,502 rows.
- **Reads**: records = `SUM(records)`, recordists = `COUNT(DISTINCT recordist)`, languages = `COUNT(DISTINCT language_qid)`, grouped by month. Distinct counts stay right for any selection, as each row keeps its recordist.
- **Keys**: unique (`language_qid`, `month`, `recordist`), which also serves language filters; indexes (`recordist`, `month`) and (`month`). `recordist` uses `utf8mb4_bin`, as in `records`, so usernames that differ only by case stay apart.
- **Upkeep**:
  - `import_dump --type files` rebuilds the whole table after each import (about 5 s).
  - `live_sync` collects the (language, month) pairs its uploads, moves and deletions touch, and recomputes those rows from `records` with the language summaries, at most once a minute. A move counts in both its old and new pair.
  - After a doubt (a crash between the record write and the refresh), any files import rebuilds it, or `manage.py shell -c "from records.monthly import rebuild_monthly; rebuild_monthly()"`.
- **Used by** `stats/timeseries` when the request allows it, else `records` as before; `meta.table` says which (`records_monthly` or `records`). It needs all of:
  - `interval` `month`, `quarter` or `year`, on `first_uploaded_at` (not `dateon=last`);
  - `metric` among `records`, `recordists`, `languages`;
  - `groupby` none, `language` or `recordist`;
  - filters among `language`, `type`, `recordist` (exact), and `from`/`to`/`period` on whole months.
- **Speed**, local MariaDB 11.8, 1.66M records, monthly series:

| Selection | Metric | `records` | `records_monthly` |
| --- | --- | --- | --- |
| All languages | records | 1.98 s | 0.02 s |
| All languages | recordists | timeout (> 10 s) | 0.03 s |
| All languages | languages | 6.01 s | 0.02 s |
| All but French | recordists | timeout (> 10 s) | 0.03 s |
| French | recordists | 7.47 s | 0.01 s |

- **Not covered**: days and weeks, `dateon=last`, the `locutors` and `transcriptions` metrics, and the other filters still read `records`. The alternative, adding `recordist` to the (`language_qid`, `first_uploaded_at`) index, would cover them all but still reads one index entry per file (likely 1–3 s for all languages, not measured); worth adding if one of those queries becomes slow.

## Pipeline

1. **Live** (built 2026-12-19): `manage.py live_sync` runs `node sync/live.mjs` and applies the lines it prints.
   - Node reads EventStreams `recentchange` (Server-Sent Events, reconnecting with `Last-Event-ID`) and keeps the `commonswiki` file log events whose title, or move target, matches `LINGUALIBRE_FILENAME`: `upload/upload`, `upload/overwrite`, `upload/revert`, `delete/restore` → `upsert`; `move/move` → `move` (`row` null when the new title is not a recording); `delete/delete` → `delete`. File info comes from `prop=imageinfo`, 50 titles per request, with a second try 3 s later for files not visible yet; redirects and missing pages are skipped. Rows have the backfill's columns, `db_source` `EventStreams/recentchange`.
   - Every 5 s Node prints `{"op":"position","event_at","id"}` after flushing what came before. Python then commits and saves the position in `sync_state` (name `live`, with a heartbeat and counts since the start), only forward. A restart resumes one minute before the saved position (upserts are idempotent); positions older than 7 days (EventStreams retention) need a backfill with `--since`.
   - Moves rename the row in place (same id, first upload date kept; properties re-parsed from the new title); moves out of the pattern and deletions delete the row (Commons stays the source of truth: a restore upserts it again). Language summary columns and `records_monthly` rows are refreshed at most once a minute for the languages and months touched.
   - `status` shows the position (`last_live_event_at`, `live_lag_seconds`), `live_heartbeat_at`, `live_started_at` and `live_counts`.
   - Replaying the global stream runs at about 2–7× real time: catching up after hours of downtime takes minutes. Toolforge: `toolforge jobs run live-sync --continuous --command "…/manage.py live_sync"`.
2. **Backfill** (Node): list the language subcategories, stream their files with `streamCategoryRecordings()`, parse each title with `filenameToProperties()`, write NDJSON.
3. **Import** (Python): `manage.py import_dump --type files|languages --file …`. Stream the input (`ijson`), apply the upsert rule, `bulk_create` / update in batches of 5,000 inside transactions.
4. **Check** (monthly, after the dump): compare `all-titles.gz` with the database, upsert the missing titles, flag the extra rows.

## API, read-only, `/api/v1/`

Main client: reactive dashboards for insights and activity reports, built later in another repository. Also dictionaries (batch filename lookups) and statistics. Query endpoints cover the classic filters, grouping and counting, and answer JSON in the spirit of the [MediaWiki Action API](https://www.mediawiki.org/wiki/API:Main_page).

### Conventions

- **Verbs**: `GET` and `HEAD`, plus `OPTIONS` for CORS preflight. Any other verb gets `405`. Only the sync (management commands, workers) writes to the database, never the API.
- **Several values with `|`**, as in MediaWiki: `language=Q150|Q1321`, `prop=title|recordist|first_uploaded_at`.
- **`limit`**: a positive integer or `max`. Lists default to 50, at most 500 rows per request (titles lookups too); the response says which limit applied.
- **Continuation**, as in MediaWiki: a response with more results carries `"continue": {"continue": "<opaque token>", ...}`; send it back unchanged for the next page. Keyset pagination on the sort key plus the row id, never `OFFSET`: stable while rows are added, and fast on 2M rows.
- **Envelope**: every answer has the same shape.

```json
{
  "batchcomplete": true,
  "continue": { "continue": "eyJzIjoiMjAyNi0xMi0xOVQxMDowMDowMFoiLCJpZCI6NDJ9" },
  "query": { "records": [ { "title": "LL-Q150 (fra)-Yug-bonjour.wav", "language_qid": "Q150", "recordist": "Yug", "first_uploaded_at": "2026-12-19T10:00:00Z" } ] },
  "warnings": { "main": ["Unrecognized parameter: foo."] },
  "meta": { "curtimestamp": "2026-12-19T21:00:00Z", "dataupdated": "2026-12-19T20:59:41Z", "limit": 50 }
}
```

- **Errors**: `{"error": {"code": "badvalue", "info": "limit must be a positive integer or max", "param": "limit"}}` with a real HTTP status (400, 404, 405, 429, 503). MediaWiki answers errors with HTTP 200; real statuses suit `fetch()`, caches and monitoring better.
- **Unknown parameters** give a warning, not an error, as in MediaWiki.
- **Values**: timestamps in ISO 8601 UTC with `Z`; lists are arrays, not objects keyed by id (MediaWiki `formatversion=2` style); field names are the column names; `db_*` columns only with `prop=db`.
- **Self-description**: `GET /api/v1/` lists the endpoints and their parameters, like `action=help`; an OpenAPI schema at `/api/v1/openapi.json` (drf-spectacular) lets the dashboard generate its client.
- **Versions**: `/api/v1/`. Breaking changes go to `/api/v2/`; deprecations are announced in `warnings` first.

### Shared filters

The same filters work on every records, count and stats endpoint, so a dashboard keeps one filter state for all its widgets.

| Parameter | Example | Notes |
| --- | --- | --- |
| `language` | `Q150\|Q1321` | Language QIDs |
| `iso639_3` | `fra\|spa` | |
| `type` | `signed` | Language type, through `languages` |
| `recordist`, `locutor`, `last_uploader` | `Yug\|Penegal` | Exact by default; `recordistmatch=prefix\|regex` (same for the others) |
| `transcription` | `bonjour` | `transcriptionmatch=exact` (default), `prefix`, `contains` or `regex`. Regexes are capped in length and run under the query time limit. |
| `media_type` | `video/webm` | |
| `from`, `to` | `2026-01-01`, `2026-12-31T23:59:59Z` | On `first_uploaded_at`; `dateon=last` uses `last_uploaded_at` |
| `period` | `2026`, `202612`, `20261219` | Shorthand for `from`/`to`: a year, a month or a day |
| `haswarnings` | `1` | Rows with (or, `0`, without) `parse_warnings` |

### Endpoints

| Endpoint | Returns | Dashboard use |
| --- | --- | --- |
| `GET /api/v1/records` | Rows with the shared filters; `prop` picks columns; `sort` = `first_uploaded_at`, `-first_uploaded_at` (default), `title`; continuation | Tables, recent uploads feed, drill-down from a chart |
| `GET /api/v1/records?titles=A\|B\|…` | Up to 500 titles at once, with `File:` or not, spaces or `_`; `normalized` and `missing` lists as in MediaWiki | Dictionaries: 1,000+ lookups/s |
| `GET /api/v1/records/count` | `{"query": {"count": n}}` with the shared filters, no rows | KPI tiles |
| `GET /api/v1/stats/timeseries` | `interval=day\|week\|month\|quarter\|year`; `metric=records\|recordists\|locutors\|languages` (several with `\|`); optional `groupby` (one key) with `top=10`, the rest summed in `other`. Buckets are zero-filled. | Activity charts, trends |
| `GET /api/v1/stats/groups` | `groupby` = one or two of `language`, `recordist`, `locutor`, `last_uploader`, `media_type`, `year`, `month`; counts and distinct counts per group (`metric` as above, plus `transcriptions`); `sort=-records`; `limit`; continuation | Rankings, distributions, breakdown tables |
| `GET /api/v1/stats/summary` | Totals for the filters: records, languages, recordists, locutors, transcriptions; plus the last 24 h, 7 days and 30 days, and the same span before (for deltas) | KPI header |
| `GET /api/v1/languages` | The `languages` table with its summary columns; filters `type`, `iso639_3`, `hasrecords=1`; `sort=-records_count` | Language picker, map, language ranking |
| `GET /api/v1/languages/{qid}` | One language and its summary | Language page |
| `GET /api/v1/recordists/{name}` | Computed from `records`: counts, languages, locutors, first and last upload | Recordist card |
| `GET /api/v1/status` | Data freshness: time of the last live event, last backfill and last check (per `db_source`), row counts, live lag | "Updated 2 min ago", health checks |

Examples:

- Top recordists this month: `stats/groups?groupby=recordist&period=202612&sort=-records&limit=20`
- Distinct recordists, locutors and transcriptions of a language: `stats/summary?language=Q150`
- Locutors recorded by a recordist in a language: `stats/groups?groupby=locutor&recordist=Yug&language=Q150`
- Monthly uploads of the 5 busiest languages: `stats/timeseries?interval=month&metric=records&groupby=language&top=5`
- French recordings containing "chat": `records?language=Q150&transcription=chat&transcriptionmatch=contains`

### Response shapes (v1, built 2026-12-19)

- Every endpoint and parameter is listed at `/api/v1/docs/` (Swagger UI from the OpenAPI schema); `/api/v1/` gives a short help in JSON. Paths take a trailing slash or not.
- `records`: `query.records` = rows; with `titles`, also `normalized` (`[{"from", "to"}]`) and `missing` (`[{"title"}]`), and the filters, `sort`, `limit` and `continue` are ignored with a warning.
- `stats/timeseries`: `query.timeseries` = `{interval, dateon, metrics, buckets: [ISO start of each bucket], series: [{key, label?, <metric>: [one value per bucket]}], groupby?}`. Arrays line up with `buckets`, as charting libraries expect. With `groupby`, the last series is `{"other": true, ...}` (all other values, computed with its own query, so distinct counts stay right). Weeks start on Monday. Buckets run from `from` (or the first data) to `to` (or now); at most 10,000. `meta.table` is `records_monthly` when the summary table answered, else `records`.
- `stats/groups`: `query.groups` = `[{<key>: value, label?, <metric>: n}]`; `year` gives `2026`, `month` gives `"2026-12"`. Its `continue` token holds an offset (aggregated rows have no stable key) tied to the query: an exception to keyset continuation.
- `stats/summary`: `query.summary` = totals of every metric, `first_uploaded_at`, `last_uploaded_at`, and `windows` `24h`, `7d`, `30d`, each with records, recordists, locutors, languages and `previous` (the span before); `meta.windowend` is the time the windows end.
- `recordists/{name}`: totals, `languages_list` (`qid`, `label`, `records`, first and last upload) and `locutors_list` (`locutorlimit`, default 50); takes the shared filters.
- `status`: `records`, `languages`, `languages_with_records`, `sources` (`db_source`, `records`, `last_read_at`), `last_live_event_at`, `live_lag_seconds`. `Cache-Control: max-age=10`; other endpoints 60.
- Errors: `badvalue`, `invalidparammix`, `missingparam`, `toomanyvalues`, `toomanybuckets`, `badcontinue` (400); `notfound`, `nosuchlanguage`, `nosuchrecordist` (404); `methodnotallowed` (405); `ratelimited` (429); `timeout` (503, after 10 s of MariaDB `max_statement_time`).
- `ETag` hashes the answer without `meta.curtimestamp`, so polling gets `304` until the data changes; `Last-Modified` is `meta.dataupdated`, the latest `records.db_updated_at`.
- Matching on MariaDB: usernames (`recordist`, `locutor`, `last_uploader`) are case-sensitive, transcriptions are not.

### Practices for dashboards

- **Speed**: the indexes of the data model; heavy aggregates from summary columns (`languages`) and tables (`records_monthly`) refreshed at import and by the live worker; a time budget per query (MariaDB `max_statement_time`) that answers `503` with `{"error": {"code": "timeout"}}` instead of hanging.
- **Caching**: `ETag` and `Last-Modified` from the last sync, `304` on conditional requests; `Cache-Control: public, max-age=60` on lists and stats, longer for closed periods (a past month no longer changes); a server-side cache for stats, keyed on the normalized query.
- **Reactivity**: dashboards poll `status` (or any endpoint) with conditional requests, cheap while nothing changed, and refresh their widgets when `dataupdated` moves. A later option, not in v1: `GET /api/v1/stream`, a server-sent events feed of the rows the live worker upserts.
- **CORS**: `GET` from any origin; public data, no cookies, no authentication.
- **Rate limits**: DRF throttling per IP, `429` with `Retry-After`; clients identify themselves with `User-Agent` or `Api-User-Agent`, as Wikimedia asks.
- **Consistency**: UTC everywhere; stable sorts with the row id as tie-breaker; zero-filled time series so charts keep their axes.
- **Privacy**: only public Commons data and what filenames say; no speaker profiles (the lingua-libre app owns them).

## Repository layout (to create)

`docs/` (this file), `package.json` (Node steps; brings `languages-by-qids.json`), `sync/` (Node backfill and live worker writing NDJSON), `config/` Django project, `records/` app (models, serializers, views, urls, `management/commands/`), `requirements.in` and `requirements.txt` (pinned with uv), `config.ini.sample`, `manage.py`; later `Dockerfile`, `docker-compose.yml`.

## Commons API reference (enrichment)

Items per request, user / bot. "Bot" means any logged-in account with the `apihighlimits` right. `@hugolpz/lingualibre` is anonymous (500) unless `login()` is called (0.5.0, Node.js only) with a bot password: the sync logs in as a bot account that has `apihighlimits` on Commons, through a read-only bot password (grants: Basic, High-volume) kept in `config.ini` (`[wikimedia_bot]`), or in the environment variables `BOT_USERNAME` / `BOT_PASSWORD` (Toolforge envvars). Reads have no fixed rate quota: send requests in series and back off on HTTP 429 or 503 (`Retry-After`).

| Type | apihighlimits (user / bot) | Use | URL |
| --- | --- | --- | --- |
| `generator=categorymembers` + `prop=imageinfo` | 500 / 5,000 | Uploader, URL, date and license of the files in a category (recordist or language). `@hugolpz/lingualibre` `streamCategoryRecordings` (from 0.4.0; `since` for gaps). Deep backfill (see Sync) | https://commons.wikimedia.org/w/api.php?action=query&generator=categorymembers&gcmtitle=Category:Lingua_Libre_pronunciation_by_Yug&prop=imageinfo&iiprop=user\|url\|timestamp\|extmetadata&gcmtype=file&gcmlimit=max&iiextmetadatafilter=DateTimeOriginal\|LicenseShortName\|LicenseUrl\|UsageTerms&format=json&formatversion=2 |
| `pageids` + `prop=imageinfo` | 50 / 500 | File info by page id | https://commons.wikimedia.org/w/api.php?action=query&pageids=123456\|789012\|345678&prop=imageinfo&iiprop=user\|url\|timestamp\|extmetadata&iiextmetadatafilter=DateTimeOriginal\|LicenseShortName\|LicenseUrl\|UsageTerms&format=json&formatversion=2 |
| `titles` + `prop=imageinfo` | 50 / 500 | Uploader and date by title: about 40,000 (user) or 4,000 (bot) requests for 2M files. `@hugolpz/lingualibre` `getFileInfo` asks for one title per call | https://commons.wikimedia.org/w/api.php?action=query&titles=File:LL-Q150_(fra)-Yug-chat.wav&prop=imageinfo&iiprop=user\|timestamp&format=json&formatversion=2 |
| `list=logevents` | 500 / 5,000 | Upload log, newest first. `@hugolpz/lingualibre` `streamOAuthContributions` (one stream per `letag`, 3 Lingua Libre consumers), `streamRecentChanges` (no tag: all Commons uploads), `streamUserContributions` (`leuser`) | https://commons.wikimedia.org/w/api.php?action=query&list=logevents&letype=upload&letag=OAuth+CID%3A+15019&leprop=ids\|title\|type\|user\|timestamp&ledir=older&lelimit=max&format=json&formatversion=2 |
| `list=allimages` | 500 / 5,000 | Current files of one uploader, deleted files left out. `@hugolpz/lingualibre` `streamUserRecordings` | https://commons.wikimedia.org/w/api.php?action=query&list=allimages&aiuser=Yug&aisort=timestamp&aidir=descending&aiprop=timestamp\|user&ailimit=max&format=json&formatversion=2 |
| `action=wbgetentities` | 50 / 500 | Structured data (SDC) of files. `@hugolpz/lingualibre` `urlFileSDC` / `fetchFileSDC` (one title per call) | https://commons.wikimedia.org/w/api.php?action=wbgetentities&sites=commonswiki&titles=File:LL-Q150_(fra)-Yug-chat.wav&format=json |
| EventStreams `recentchange` | n/a: a live SSE stream, no paging | Live updates (see Sync): filter `wiki=commonswiki` and `LINGUALIBRE_FILENAME` on the client | https://stream.wikimedia.org/v2/stream/recentchange |

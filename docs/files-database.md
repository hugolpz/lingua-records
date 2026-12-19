# Goal 2: Lingua Libre files database and API

Design. Tasks: [todo.md](../todo.md). Project overview: [README.md](https://github.com/hugolpz/lingua-libre-datasets/blob/main/README.md) in hugolpz/lingua-libre-datasets.

A fast, read-only copy of the metadata of every Lingua Libre recording on Commons, with a public REST API for dashboards, statistics and dictionaries.

Merged on 2026-12-18 from the former TODO.md, todo2.md and init.md. Moved from hugolpz/lingua-libre-datasets `docs/` on 2026-12-19.

## Why

- The Commons API is too slow for this: `categorymembers` gives 500 files per request (5,000 for bots), `pageids` lookups 50 (500 for bots). SPARQL and Wikibase are being phased out.
- Needs: dictionaries calling over 1,000 filenames/s; a time series of a 500,000-file language in a few seconds; 2M files today, maybe 10M in 10 years.

## Decided

- **Source of truth: Commons, read through the API.** Slow but versatile: it runs on any server, even a small VPS without the Toolforge replicas.
  - Files and their info come from `@hugolpz/lingualibre` `streamCategoryRecordings()` over the subcategories of [`Category:Lingua Libre pronunciation by language`](https://commons.wikimedia.org/wiki/Category:Lingua_Libre_pronunciation_by_language) (419 language categories on 2026-12-19). It gives the current title, page id, uploader, date, URL and size of each file's latest version: about 4,000 requests for 2M files anonymously (500 per request), about 400 logged in as a bot (5,000 per request, `login()` from 0.5.0).
  - The subcategories are listed first (`list=categorymembers&cmtype=subcat`): `streamCategoryRecordings()` takes category names, it does not walk subcategories.
  - `imageinfo` describes the latest version only: `first_uploaded_at` needs the file history (`iilimit=max`) where a file has several versions.
- **Filename parsing**: npm [`@hugolpz/lingualibre`](https://www.npmjs.com/package/@hugolpz/lingualibre) ≥ 0.4.0 (source [hugolpz/lingualibre-records](https://github.com/hugolpz/lingualibre-records)), `filenameToProperties`. Single source of truth, also used by lingua-libre/front-end and lingualibre.org. Works on titles without the uploader; problems come back in `warnings`, stored in `parse_warnings`. The backend is Python, so the Node steps live in this repo (`package.json`, `@hugolpz/lingualibre` ^0.4.0) and write NDJSON for the importer.
- **Schema: one flat `records` table**, plus a `languages` table joined on `language_qid`. Every field of a row comes from one filename and one file, and recordists and locutors have no other attributes here, so normalized `Locutor` / `Recordist` tables would add joins and make upserts harder for little gain. Indexes on `language_qid`, `recordist`, `locutor` and the dates serve the `GROUP BY` / `COUNT(DISTINCT)` queries; benchmark them on 2M rows in MariaDB, and add summary tables refreshed at import only if they are too slow.
- **Live updates: EventStreams `recentchange`**, filtered on `wiki == 'commonswiki'` and the title (`LINGUALIBRE_FILENAME`, `^File:LL-Q\d+.*\.(wav|ogg|webm)$`). It works whatever OAuth consumer or tool uploaded the file, unlike filtering on the Lingua Libre consumers 14580, 14996, 15019. Uploads come as log events (`log_type: upload`); moves and deletions (`move`, `delete`) also matter, as they rename or remove rows.
- **Titles from dumps, as a checker**: `commonswiki-YYYYMMDD-all-titles.gz` (~1.7 GB, monthly), fetched with `CommonsDownloadTool/helpers/titles_fetcher.py -n 6 -x LL-Q`.
  - Not affected by the January 2027 sunset of six legacy XML dumps ([Legacy content dumps sunset](https://wikitech.wikimedia.org/wiki/Legacy_content_dumps_sunset), checked 2026-12-18).
  - all-titles also lists redirects (moved files), unflagged: each title it adds goes through the redirect check of the upsert rule.
- **Stack**: Python 3.11+, Django 5, Django REST Framework, django-filter, django-cors-headers, MariaDB `utf8mb4`.
  - Local dev: Docker Compose (`web`, `db`, `stream_worker`).
  - Production: Toolforge (`webservice python3.11 start`, ToolsDB). Toolforge has no systemd: long-running workers go through `toolforge jobs`.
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

Field names follow the `@hugolpz/lingualibre` properties. The old drafts used `author`/`username`, `expression`/`item`, `upload_date`/`created_at`.

`records`, one row per current file:

| Field | Source | Notes |
| --- | --- | --- |
| `title` | API, EventStreams or dump | Unique. Without `File:`, with spaces. |
| `page_id` | API | |
| `revision_id` | API (`prop=info`) | Not returned by `streamCategoryRecordings()`: optional |
| `language_qid` | parser `P407` | Indexed |
| `iso639_3` | parser | `null` for early titles |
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

Other tables:

- `languages` from [`data/languages-by-qids.json`](../data/languages-by-qids.json), copied from hugolpz/lingua-libre-datasets on 2026-12-19 (the two copies can drift): 10,995 languages, each with QID (`value`), English `label`, `type` (`spoken` or `signed`), and when known `iso639_3` (7,934), `iso639_1` (172), `lingualibreId` (660), `nativeLabel` (3). Population and coordinates are not in it yet. The same file ships in `@hugolpz/lingualibre` ≥ 0.5.0 as `@hugolpz/lingualibre/data/languages-by-qids.json`.
- `locutors` from the Lingua Libre app (`lingua-libre/locutors/models.py`), only if needed. Copy public fields only: `lingua-libre/user_profile/models.py` also holds OAuth tokens (`UserAuth`), which must never leave the app.

## Pipeline

1. **Backfill** (Node): list the language subcategories, stream their files with `streamCategoryRecordings()`, parse each title with `filenameToProperties()`, write NDJSON.
2. **Import** (Python): `manage.py import_dump --type files|languages --file …`. Stream the input (`ijson`), apply the upsert rule, `bulk_create` / update in batches of 5,000 inside transactions.
3. **Live** (`stream_worker`): EventStreams client, filter, upsert rule. Parsing is in Node, so the worker runs in Node, or hands NDJSON to the importer.
4. **Check** (monthly, after the dump): compare `all-titles.gz` with the database, upsert the missing titles, flag the extra rows.

## API, read-only, `/api/v1/`

- `files/`: paginated list. Filters: `language_qid`; `recordist`, `locutor`, `last_uploader` (exact or regex); `transcription` (exact, icontains, regex); date range.
- `files/count/`: `{"count": n}` with the same filters, without serializing rows.
- Upload time series by day, week, month, quarter, year; `date=YYYY[MM[DD]]` returns that period.
- Rankings and distinct counts: recordists by number of files (e.g. this month); distinct recordists, locutors, transcriptions in a language; locutors of a recordist in a language.
- Aggregates (totals, distributions, trends) by `language_qid`, `recordist`, `locutor`, like Sparql2Data.
- CORS for the Vue/D3 front-ends; cache the heavy aggregates.

## Repository layout (to create)

`docs/` (this file), `data/languages-by-qids.json`, `package.json` (Node steps), `config/` Django project, `records/` app (models, serializers, views, urls, `management/commands/`), `requirements.txt` (pinned), `.env.example` (`DB_NAME`, `DB_USER`, `DB_PASSWORD`, `DB_HOST`, `DB_PORT`), `Dockerfile`, `docker-compose.yml`.

## Commons API reference (enrichment)

Items per request, user / bot. "Bot" means any logged-in account with the `apihighlimits` right. `@hugolpz/lingualibre` is anonymous (500) unless `login()` is called (0.5.0, Node.js only) with a bot password: the sync logs in as a bot account that has `apihighlimits` on Commons, through a read-only bot password (grants: Basic, High-volume) kept in `.env` (`BOT_USERNAME`, `BOT_PASSWORD`) or Toolforge envvars. Reads have no fixed rate quota: send requests in series and back off on HTTP 429 or 503 (`Retry-After`).

| Type | apihighlimits (user / bot) | Use | URL |
| --- | --- | --- | --- |
| `generator=categorymembers` + `prop=imageinfo` | 500 / 5,000 | Uploader, URL, date and license of the files in a category (recordist or language). `@hugolpz/lingualibre` `streamCategoryRecordings` (from 0.4.0; `since` for gaps). Deep backfill (see Sync) | https://commons.wikimedia.org/w/api.php?action=query&generator=categorymembers&gcmtitle=Category:Lingua_Libre_pronunciation_by_Yug&prop=imageinfo&iiprop=user\|url\|timestamp\|extmetadata&gcmtype=file&gcmlimit=max&iiextmetadatafilter=DateTimeOriginal\|LicenseShortName\|LicenseUrl\|UsageTerms&format=json&formatversion=2 |
| `pageids` + `prop=imageinfo` | 50 / 500 | File info by page id | https://commons.wikimedia.org/w/api.php?action=query&pageids=123456\|789012\|345678&prop=imageinfo&iiprop=user\|url\|timestamp\|extmetadata&iiextmetadatafilter=DateTimeOriginal\|LicenseShortName\|LicenseUrl\|UsageTerms&format=json&formatversion=2 |
| `titles` + `prop=imageinfo` | 50 / 500 | Uploader and date by title: about 40,000 (user) or 4,000 (bot) requests for 2M files. `@hugolpz/lingualibre` `getFileInfo` asks for one title per call | https://commons.wikimedia.org/w/api.php?action=query&titles=File:LL-Q150_(fra)-Yug-chat.wav&prop=imageinfo&iiprop=user\|timestamp&format=json&formatversion=2 |
| `list=logevents` | 500 / 5,000 | Upload log, newest first. `@hugolpz/lingualibre` `streamOAuthContributions` (one stream per `letag`, 3 Lingua Libre consumers), `streamRecentChanges` (no tag: all Commons uploads), `streamUserContributions` (`leuser`) | https://commons.wikimedia.org/w/api.php?action=query&list=logevents&letype=upload&letag=OAuth+CID%3A+15019&leprop=ids\|title\|type\|user\|timestamp&ledir=older&lelimit=max&format=json&formatversion=2 |
| `list=allimages` | 500 / 5,000 | Current files of one uploader, deleted files left out. `@hugolpz/lingualibre` `streamUserRecordings` | https://commons.wikimedia.org/w/api.php?action=query&list=allimages&aiuser=Yug&aisort=timestamp&aidir=descending&aiprop=timestamp\|user&ailimit=max&format=json&formatversion=2 |
| `action=wbgetentities` | 50 / 500 | Structured data (SDC) of files. `@hugolpz/lingualibre` `urlFileSDC` / `fetchFileSDC` (one title per call) | https://commons.wikimedia.org/w/api.php?action=wbgetentities&sites=commonswiki&titles=File:LL-Q150_(fra)-Yug-chat.wav&format=json |
| EventStreams `recentchange` | n/a: a live SSE stream, no paging | Live updates (see Sync): filter `wiki=commonswiki` and `LINGUALIBRE_FILENAME` on the client | https://stream.wikimedia.org/v2/stream/recentchange |

"""
manage.py import_dump --type languages [--file PATH]
manage.py import_dump --type files --file tmp/backfill-YYYY-MM-DD.ndjson

Upserts data files into the database (docs/files-database.md, Sync).
- `languages`: @hugolpz/lingualibre data/languages-by-qids.json (after `npm ci`).
- `files`: NDJSON from the Node backfill (sync/backfill.mjs), one record per line,
  with the column names of `records`. Rows are checked, then upserted on the title
  in batches of 5,000; the languages' summary columns are refreshed at the end.
"""

import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from records.models import Language, Record
from records.summaries import refresh_language_summaries

PACKAGE_DIR = Path(settings.BASE_DIR) / "node_modules" / "@hugolpz" / "lingualibre"
LANGUAGES_FILE = PACKAGE_DIR / "data" / "languages-by-qids.json"
BATCH_SIZE = 5000

# As LINGUALIBRE_FILENAME in @hugolpz/lingualibre, on titles without `File:`
LINGUALIBRE_TITLE = re.compile(r"^LL-Q\d+.*\.(wav|ogg|webm)$", re.IGNORECASE)
QID = re.compile(r"^Q\d+$")

# languages-by-qids.json key → Language field
LANGUAGE_FIELDS = {
    "label": "label",
    "nativeLabel": "native_label",
    "type": "type",
    "iso639_3": "iso639_3",
    "iso639_1": "iso639_1",
    "lingualibreId": "lingualibre_id",
}

# Record fields an upsert overwrites. Not first_uploaded_at: it keeps the first value
# seen, as a later read of imageinfo only knows the latest version. `title` is kept in
# the list: on MariaDB a page id conflict (a renamed file) then renames the row.
RECORD_UPDATE_FIELDS = [
    "title", "page_id", "language", "iso639_3", "recordist", "locutor", "transcription",
    "qualifier", "media_type", "parse_warnings", "last_uploader", "last_uploaded_at",
    "url", "size", "db_source", "db_source_at", "db_updated_at",
]


def upsert_target(field):
    # MariaDB upserts on any unique key (ON DUPLICATE KEY UPDATE) and refuses a target
    return {"unique_fields": [field]} if connection.features.supports_update_conflicts_with_target else {}


class Command(BaseCommand):
    help = "Upsert a data file into the database: --type languages or --type files."

    def add_arguments(self, parser):
        parser.add_argument("--type", required=True, choices=["languages", "files"], dest="kind")
        parser.add_argument(
            "--file", type=Path, help=f"NDJSON for files; for languages, default {LANGUAGES_FILE}"
        )

    def handle(self, *args, kind, file, **options):
        if kind == "languages":
            self.import_languages(file or LANGUAGES_FILE)
        else:
            if not file:
                raise CommandError("--type files needs --file (NDJSON from sync/backfill.mjs)")
            self.import_files(file)

    # --- languages -------------------------------------------------------------

    def import_languages(self, path):
        if not path.exists():
            raise CommandError(f"Not found: {path} (run npm ci)")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)

        version = "unknown"
        package_json = PACKAGE_DIR / "package.json"
        if package_json.exists():
            version = json.loads(package_json.read_text(encoding="utf-8")).get("version", version)
        source = f"npm/@hugolpz/lingualibre@{version}"
        now = timezone.now()

        rows = []
        for qid, item in data.items():
            if item.get("value", qid) != qid:
                raise CommandError(f"{path}: key {qid} has value {item.get('value')}")
            fields = {field: item.get(key) or None for key, field in LANGUAGE_FIELDS.items()}
            fields["label"] = fields["label"] or qid
            fields["type"] = fields["type"] or Language.Type.SPOKEN
            rows.append(Language(qid=qid, db_source=source, db_source_at=now, db_updated_at=now, **fields))

        update_fields = list(LANGUAGE_FIELDS.values()) + ["db_source", "db_source_at", "db_updated_at"]
        for start in range(0, len(rows), BATCH_SIZE):
            Language.objects.bulk_create(
                rows[start : start + BATCH_SIZE],
                update_conflicts=True,
                update_fields=update_fields,
                **upsert_target("qid"),
            )
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} languages upserted from {source}"))

    # --- files -----------------------------------------------------------------

    def import_files(self, path):
        if not path.exists():
            raise CommandError(f"Not found: {path}")
        now = timezone.now()
        skipped = Counter()
        examples = []
        qids = set()
        categories = defaultdict(Counter)  # qid → {category: count}
        written = 0
        batch = []

        def flush():
            nonlocal written
            with transaction.atomic():
                Record.objects.bulk_create(
                    batch,
                    update_conflicts=True,
                    update_fields=RECORD_UPDATE_FIELDS,
                    **upsert_target("title"),
                )
            written += len(batch)
            batch.clear()

        with open(path, encoding="utf-8") as f:
            for number, line in enumerate(f, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                    record = self.to_record(row, now)
                except (ValueError, KeyError, TypeError) as error:
                    reason = str(error).split(":")[0]
                    skipped[reason] += 1
                    if len(examples) < 5:
                        examples.append(f"line {number}: {error}")
                    continue
                batch.append(record)
                qids.add(record.language_id)
                # A language's own category only (the -que category also holds quh, qxp…)
                category = row.get("commons_category") or ""
                if record.iso639_3 and category.endswith(f"-{record.iso639_3}"):
                    categories[record.language_id][category] += 1
                if len(batch) >= BATCH_SIZE:
                    flush()
                    self.stdout.write(f"  {written} rows…")
        if batch:
            flush()

        # The category that holds most of a language's files in this import
        main_categories = {qid: counts.most_common(1)[0][0] for qid, counts in categories.items()}
        missing = refresh_language_summaries(qids, main_categories)

        self.stdout.write(self.style.SUCCESS(f"{written} records upserted from {path.name}, {len(qids)} languages"))
        if skipped:
            self.stdout.write(self.style.WARNING(f"Skipped {sum(skipped.values())} rows: {dict(skipped)}"))
            for example in examples:
                self.stdout.write(f"  {example}")
        if missing:
            self.stdout.write(self.style.WARNING(f"QIDs not in languages: {', '.join(missing)}"))

    def to_record(self, row, now):
        """Checks a row (the upsert rule's legitimacy test) and builds a Record."""
        title = str(row["title"]).removeprefix("File:").replace("_", " ").strip()
        if not LINGUALIBRE_TITLE.match(title):
            raise ValueError(f"not a Lingua Libre title: {title}")
        qid = row["language_qid"]
        if not isinstance(qid, str) or not QID.match(qid):
            raise ValueError(f"bad language_qid: {qid!r}")
        for field in ("recordist", "locutor"):
            if not row.get(field):
                raise ValueError(f"no {field}: {title}")

        def date(field):
            value = row.get(field)
            if not value:
                return None
            parsed = parse_datetime(value)
            if parsed is None:
                raise ValueError(f"bad {field}: {value!r}")
            return parsed

        return Record(
            title=title,
            page_id=row.get("page_id"),
            language_id=qid,
            iso639_3=row.get("iso639_3"),
            recordist=row["recordist"],
            locutor=row["locutor"],
            transcription=row.get("transcription") or "",
            qualifier=row.get("qualifier"),
            media_type=row.get("media_type"),
            parse_warnings=row.get("parse_warnings") or [],
            last_uploader=row.get("last_uploader"),
            first_uploaded_at=date("first_uploaded_at"),
            last_uploaded_at=date("last_uploaded_at"),
            url=row.get("url"),
            size=row.get("size"),
            db_source=row.get("db_source") or "",
            db_source_at=date("db_source_at"),
            db_updated_at=now,
        )

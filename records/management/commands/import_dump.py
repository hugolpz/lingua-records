"""
manage.py import_dump --type languages [--file PATH]
manage.py import_dump --type files --file tmp/backfill-YYYY-MM-DD.ndjson

Upserts data files into the database (docs/files-database.md, Sync).
- `languages`: @hugolpz/lingualibre data/languages-by-qids.json (after `npm ci`).
- `files`: NDJSON from the Node backfill (sync/backfill.mjs), one record per line,
  with the column names of `records`. Rows are checked, then upserted on the title
  in batches of 5,000 (records/sync.py); the languages' summary columns are refreshed
  at the end.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from records.models import Language
from records.monthly import rebuild_monthly
from records.summaries import refresh_language_summaries
from records.sync import BATCH_SIZE, Batch, upsert_target

PACKAGE_DIR = Path(settings.BASE_DIR) / "node_modules" / "@hugolpz" / "lingualibre"
LANGUAGES_FILE = PACKAGE_DIR / "data" / "languages-by-qids.json"

# languages-by-qids.json key → Language field
LANGUAGE_FIELDS = {
    "label": "label",
    "nativeLabel": "native_label",
    "type": "type",
    "iso639_3": "iso639_3",
    "iso639_1": "iso639_1",
    "lingualibreId": "lingualibre_id",
}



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
        batch = Batch(timezone.now())
        with open(path, encoding="utf-8") as f:
            for number, line in enumerate(f, start=1):
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except ValueError as error:
                    batch.skipped["bad JSON"] += 1
                    batch.examples.append(f"line {number}: {error}")
                    continue
                before = batch.written
                batch.add(row, where=f"line {number}: ")
                if batch.written != before:
                    self.stdout.write(f"  {batch.written} rows…")
        batch.flush()
        missing = refresh_language_summaries(batch.qids, batch.main_categories())
        months = rebuild_monthly()

        self.stdout.write(
            self.style.SUCCESS(
                f"{batch.written} records upserted from {path.name}, {len(batch.qids)} languages; "
                f"records_monthly rebuilt: {months} rows"
            )
        )
        if batch.skipped:
            self.stdout.write(self.style.WARNING(f"Skipped {sum(batch.skipped.values())} rows: {dict(batch.skipped)}"))
            for example in batch.examples[:5]:
                self.stdout.write(f"  {example}")
        if missing:
            self.stdout.write(self.style.WARNING(f"QIDs not in languages: {', '.join(missing)}"))

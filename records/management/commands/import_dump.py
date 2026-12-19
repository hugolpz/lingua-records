"""
manage.py import_dump --type languages [--file PATH]

Upserts data files into the database. `languages` reads
@hugolpz/lingualibre data/languages-by-qids.json (after `npm ci`).
`files` (NDJSON from the Node backfill) comes with the sync step.
"""

import json
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone

from records.models import Language

PACKAGE_DIR = Path(settings.BASE_DIR) / "node_modules" / "@hugolpz" / "lingualibre"
LANGUAGES_FILE = PACKAGE_DIR / "data" / "languages-by-qids.json"
BATCH_SIZE = 5000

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
    help = "Upsert a data file into the database (--type languages)."

    def add_arguments(self, parser):
        parser.add_argument("--type", required=True, choices=["languages"], dest="kind")
        parser.add_argument("--file", type=Path, help=f"Default for languages: {LANGUAGES_FILE}")

    def handle(self, *args, kind, file, **options):
        if kind == "languages":
            self.import_languages(file or LANGUAGES_FILE)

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
            rows.append(Language(qid=qid, db_source=source, db_source_at=now, **fields))

        update_fields = list(LANGUAGE_FIELDS.values()) + ["db_source", "db_source_at", "db_updated_at"]
        # MariaDB upserts on any unique key (ON DUPLICATE KEY UPDATE) and refuses a target
        target = {"unique_fields": ["qid"]} if connection.features.supports_update_conflicts_with_target else {}
        for start in range(0, len(rows), BATCH_SIZE):
            batch = rows[start : start + BATCH_SIZE]
            for row in batch:
                row.db_updated_at = now  # auto_now is not applied by bulk_create updates
            Language.objects.bulk_create(
                batch, update_conflicts=True, update_fields=update_fields, **target
            )
        self.stdout.write(self.style.SUCCESS(f"{len(rows)} languages upserted from {source}"))

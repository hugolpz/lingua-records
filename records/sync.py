"""
The upsert rule (docs/files-database.md, Sync), shared by `import_dump --type files`
(backfill NDJSON) and `live_sync` (EventStreams): row checks, batched upserts on the
title, moves and deletions.
"""

import re
from collections import Counter, defaultdict

from django.db import connection, transaction
from django.utils.dateparse import parse_datetime

from .models import Record
from .monthly import key_of

BATCH_SIZE = 5000

# As LINGUALIBRE_FILENAME in @hugolpz/lingualibre, on titles without `File:`
LINGUALIBRE_TITLE = re.compile(r"^LL-Q\d+.*\.(wav|ogg|webm)$", re.IGNORECASE)
QID = re.compile(r"^Q\d+$")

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


def to_record(row, now):
    """Checks a row (the legitimacy test of the upsert rule) and builds a Record."""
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


def upsert(records):
    with transaction.atomic():
        Record.objects.bulk_create(
            records, update_conflicts=True, update_fields=RECORD_UPDATE_FIELDS, **upsert_target("title")
        )


class Batch:
    """Collects checked rows and upserts them in batches; keeps what the summaries need."""

    def __init__(self, now, size=BATCH_SIZE):
        self.now = now
        self.size = size
        self.records = []
        self.written = 0
        self.skipped = Counter()
        self.examples = []
        self.qids = set()
        self.keys = set()  # (language, month) pairs of records_monthly to refresh
        self.categories = defaultdict(Counter)  # qid → {category: count}

    def add(self, row, where=""):
        """Adds a row; returns False (and counts it) when it fails the checks."""
        try:
            record = to_record(row, self.now)
        except (ValueError, KeyError, TypeError) as error:
            self.skipped[str(error).split(":")[0]] += 1
            if len(self.examples) < 5:
                self.examples.append(f"{where}{error}")
            return False
        self.records.append(record)
        self.qids.add(record.language_id)
        self.keys.add(key_of(record))
        # A language's own category only (the -que category also holds quh, qxp…)
        category = row.get("commons_category") or ""
        if record.iso639_3 and category.endswith(f"-{record.iso639_3}"):
            self.categories[record.language_id][category] += 1
        if len(self.records) >= self.size:
            self.flush()
        return True

    def flush(self):
        if self.records:
            upsert(self.records)
            self.written += len(self.records)
            self.records = []

    def main_categories(self):
        """The category that holds most of each language's files in this batch."""
        return {qid: counts.most_common(1)[0][0] for qid, counts in self.categories.items()}


def move_record(old_title, row, now):
    """
    A file moved from `old_title`. With `row` (the new title is a recording), the row is
    renamed in place and keeps its id and first upload date; without, it is deleted.
    Returns the (language, month) pairs whose summaries change.
    """
    old = Record.objects.filter(title=old_title).first()
    if row is None:
        if old is None:
            return set()
        old.delete()
        return {key_of(old)}
    record = to_record(row, now)
    touched = set()
    with transaction.atomic():
        if old is not None:
            touched.add(key_of(old))
            if old.first_uploaded_at and (
                record.first_uploaded_at is None or old.first_uploaded_at < record.first_uploaded_at
            ):
                record.first_uploaded_at = old.first_uploaded_at
        touched.add(key_of(record))
        if old is not None:
            if not Record.objects.filter(title=record.title).exists():
                record.id = old.id
                record.db_created_at = old.db_created_at
                record._state.adding = False  # UPDATE, keeping db_created_at
                record.save()
                return touched
            old.delete()
        upsert([record])
    return touched


def delete_record(title):
    """Deletes the row of a deleted file; returns the (language, month) pairs whose summaries change."""
    title = title.removeprefix("File:").replace("_", " ").strip()
    keys = {key_of(record) for record in Record.objects.filter(title=title).only("language", "first_uploaded_at")}
    Record.objects.filter(title=title).delete()
    return keys

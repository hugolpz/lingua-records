"""
Tables of lingua-records: `records` (one row per current Lingua Libre file on
Commons) and `languages`. Data model: docs/files-database.md. No `locutors`
table: speaker profiles belong to the lingua-libre app.
"""

from django.conf import settings
from django.db import models

BINARY = settings.BINARY_COLLATION  # case- and accent-sensitive


class Language(models.Model):
    """A language QID, from @hugolpz/lingualibre data/languages-by-qids.json."""

    class Type(models.TextChoices):
        SPOKEN = "spoken"
        SIGNED = "signed"

    qid = models.CharField(max_length=32, primary_key=True, help_text="Wikidata QID, e.g. Q150")
    label = models.CharField(max_length=255, help_text="English label")
    native_label = models.CharField(max_length=255, null=True, blank=True, help_text="Autonym")
    type = models.CharField(max_length=16, choices=Type.choices, db_index=True)
    iso639_3 = models.CharField(max_length=16, null=True, blank=True, db_index=True)
    iso639_1 = models.CharField(max_length=8, null=True, blank=True)
    lingualibre_id = models.CharField(
        max_length=32, null=True, blank=True, help_text="Item of the former Lingua Libre Wikibase"
    )
    commons_category = models.CharField(
        max_length=255, null=True, blank=True, help_text="e.g. Lingua Libre pronunciation-fra"
    )

    # Planned, from Wikidata (todo.md: Languages sync from Wikidata)
    speakers = models.PositiveBigIntegerField(null=True, blank=True, help_text="Wikidata P1098")
    latitude = models.FloatField(null=True, blank=True, help_text="Wikidata P625")
    longitude = models.FloatField(null=True, blank=True, help_text="Wikidata P625")
    ethnologue_status = models.CharField(
        max_length=32, null=True, blank=True, help_text="Wikidata P3823 (item QID)"
    )

    # Summary columns, refreshed after imports and by the live worker
    records_count = models.PositiveIntegerField(default=0)
    recordists_count = models.PositiveIntegerField(default=0)
    locutors_count = models.PositiveIntegerField(default=0)
    first_uploaded_at = models.DateTimeField(null=True, blank=True)
    last_uploaded_at = models.DateTimeField(null=True, blank=True)

    db_source = models.CharField(max_length=64, blank=True, default="")
    db_source_at = models.DateTimeField(null=True, blank=True)
    db_created_at = models.DateTimeField(auto_now_add=True)
    db_updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "languages"
        ordering = ["qid"]

    def __str__(self):
        return f"{self.qid} {self.label}"


class Record(models.Model):
    """One current Lingua Libre file on Commons: filename properties and file info."""

    title = models.CharField(max_length=255, unique=True, db_collation=BINARY, help_text="Without File:, with spaces")
    page_id = models.PositiveBigIntegerField(null=True, blank=True, unique=True)

    # From the filename, parsed by @hugolpz/lingualibre filenameToProperties()
    language = models.ForeignKey(
        Language,
        on_delete=models.DO_NOTHING,
        db_constraint=False,  # titles can carry QIDs missing from `languages`
        db_column="language_qid",
        db_index=False,  # covered by records_lang_first_idx
        related_name="records",
        help_text="P407",
    )
    iso639_3 = models.CharField(max_length=16, null=True, blank=True)
    recordist = models.CharField(max_length=255, db_collation=BINARY, help_text="P10893")
    locutor = models.CharField(max_length=255, db_collation=BINARY, help_text="P10894")
    transcription = models.TextField(help_text="P9533; case-insensitive; prefix index on MariaDB (in migration 0001)")
    qualifier = models.CharField(max_length=255, null=True, blank=True)
    media_type = models.CharField(max_length=32, null=True, blank=True, db_index=True, help_text="P1163")
    parse_warnings = models.JSONField(default=list, blank=True)

    # From the Commons API
    last_uploader = models.CharField(max_length=255, null=True, blank=True, db_index=True, db_collation=BINARY)
    first_uploaded_at = models.DateTimeField(null=True, blank=True, db_index=True)
    last_uploaded_at = models.DateTimeField(null=True, blank=True, db_index=True)
    url = models.CharField(max_length=2000, null=True, blank=True)
    size = models.PositiveBigIntegerField(null=True, blank=True)

    # Row metadata
    db_source = models.CharField(max_length=64, blank=True, default="")
    db_source_at = models.DateTimeField(null=True, blank=True)
    db_created_at = models.DateTimeField(auto_now_add=True)
    db_updated_at = models.DateTimeField(auto_now=True)
    db_notes = models.JSONField(default=list, blank=True, help_text="Problems found by the planned dump checker")

    class Meta:
        db_table = "records"
        indexes = [
            # A filter, then newest first: lists, time series, stats
            models.Index(fields=["language", "first_uploaded_at"], name="records_lang_first_idx"),
            models.Index(fields=["iso639_3", "first_uploaded_at"], name="records_iso_first_idx"),
            models.Index(fields=["recordist", "first_uploaded_at"], name="records_recordist_first_idx"),
            models.Index(fields=["locutor", "first_uploaded_at"], name="records_locutor_first_idx"),
            # meta.dataupdated and ETags (MAX), status per source (loose index scan)
            models.Index(fields=["db_updated_at"], name="records_db_updated_idx"),
            models.Index(fields=["db_source", "db_source_at"], name="records_db_source_idx"),
        ]

    def __str__(self):
        return self.title


class RecordMonth(models.Model):
    """
    Summary of `records`: files per (language, month of first upload, recordist). About
    7,500 rows for 1.7M records, so monthly charts of any language selection read a few
    thousand rows instead of every file. Rebuilt after imports, refreshed by the live
    worker for the (language, month) pairs it touches (records/monthly.py).
    """

    language = models.ForeignKey(
        Language,
        on_delete=models.DO_NOTHING,
        db_constraint=False,  # as records.language_qid
        db_column="language_qid",
        db_index=False,  # covered by the unique (language_qid, month, recordist)
        related_name="months",
    )
    month = models.DateTimeField(help_text="First instant of the month (UTC) of first_uploaded_at")
    recordist = models.CharField(max_length=255, db_collation=BINARY)
    records = models.PositiveIntegerField(help_text="Files of this recordist in this language and month")

    class Meta:
        db_table = "records_monthly"
        constraints = [
            models.UniqueConstraint(fields=["language", "month", "recordist"], name="records_monthly_key"),
        ]
        indexes = [
            models.Index(fields=["recordist", "month"], name="records_monthly_recordist_idx"),
            models.Index(fields=["month"], name="records_monthly_month_idx"),
        ]

    def __str__(self):
        return f"{self.language_id} {self.month:%Y-%m} {self.recordist}: {self.records}"


class SyncState(models.Model):
    """Position and health of a sync worker (the live worker: name `live`)."""

    name = models.CharField(max_length=32, primary_key=True)
    last_event_at = models.DateTimeField(null=True, blank=True, help_text="Time of the last event applied")
    last_event_id = models.TextField(blank=True, default="", help_text="EventStreams Last-Event-ID")
    heartbeat_at = models.DateTimeField(null=True, blank=True, help_text="Last time the worker saved its position")
    started_at = models.DateTimeField(null=True, blank=True)
    counts = models.JSONField(default=dict, blank=True, help_text="Operations applied since started_at")

    class Meta:
        db_table = "sync_state"

    def __str__(self):
        return f"{self.name} at {self.last_event_at}"

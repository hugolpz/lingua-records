"""
`records_monthly`: files per (language, month of first upload, recordist), computed from
`records`. Rebuilt whole after imports (about 5 s for 1.7M records), refreshed for the
(language, month) pairs the live worker touches. Read by stats/timeseries (records/views.py).
"""

from datetime import timezone as dt_timezone

from django.db import transaction
from django.db.models import Count
from django.db.models.functions import TruncMonth

from .api import add_months

UTC = dt_timezone.utc
BATCH_SIZE = 5000


def month_of(moment):
    """First instant of the UTC month of a datetime; None for None."""
    if moment is None:
        return None
    return moment.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def key_of(record):
    """The (language, month) pair a record counts in; month None when it has no first upload date."""
    return (record.language_id, month_of(record.first_uploaded_at))


def rebuild_monthly(Record=None, RecordMonth=None):
    """
    Recomputes the whole table from `records`. Returns its row count. The model classes
    can be passed, for a data migration (historical models).
    """
    if Record is None or RecordMonth is None:
        from .models import Record, RecordMonth
    rows = (
        Record.objects.exclude(first_uploaded_at__isnull=True)
        .annotate(bucket=TruncMonth("first_uploaded_at", tzinfo=UTC))
        .values("language_id", "bucket", "recordist")
        .annotate(n=Count("id"))
        .order_by()
    )
    months = [
        RecordMonth(language_id=row["language_id"], month=row["bucket"], recordist=row["recordist"], records=row["n"])
        for row in rows.iterator()
    ]
    with transaction.atomic():
        RecordMonth.objects.all().delete()
        RecordMonth.objects.bulk_create(months, batch_size=BATCH_SIZE)
    return len(months)


def refresh_monthly(keys):
    """Recomputes the rows of the given (language, month) pairs; pairs with no month are skipped."""
    from .models import Record, RecordMonth

    keys = {(qid, month) for qid, month in keys if qid and month is not None}
    if not keys:
        return
    with transaction.atomic():
        for qid, month in sorted(keys):
            RecordMonth.objects.filter(language_id=qid, month=month).delete()
            rows = (
                Record.objects.filter(
                    language_id=qid, first_uploaded_at__gte=month, first_uploaded_at__lt=add_months(month, 1)
                )
                .values("recordist")
                .annotate(n=Count("id"))
                .order_by()
            )
            RecordMonth.objects.bulk_create(
                [RecordMonth(language_id=qid, month=month, recordist=row["recordist"], records=row["n"]) for row in rows]
            )

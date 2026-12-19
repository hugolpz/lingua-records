"""Summary columns of `languages`, computed from `records` (import and live worker)."""

from django.db.models import Count, Max, Min

from .models import Language, Record

SUMMARY_FIELDS = ["records_count", "recordists_count", "locutors_count", "first_uploaded_at", "last_uploaded_at"]


def refresh_language_summaries(qids=None, categories=None):
    """
    Recomputes the summary columns of the languages in `qids` (all when None) and,
    from `categories` ({qid: category name}), their `commons_category`.
    Returns the QIDs that have records but no row in `languages`.
    """
    records = Record.objects.all()
    if qids is not None:
        records = records.filter(language_id__in=qids)
    stats = {
        row["language_id"]: row
        for row in records.values("language_id").annotate(
            records=Count("id"),
            recordists=Count("recordist", distinct=True),
            locutors=Count("locutor", distinct=True),
            first=Min("first_uploaded_at"),
            last=Max("last_uploaded_at"),
        )
    }
    categories = categories or {}

    languages = Language.objects.all() if qids is None else Language.objects.filter(qid__in=qids)
    changed = []
    for language in languages:
        row = stats.get(language.qid)
        language.records_count = row["records"] if row else 0
        language.recordists_count = row["recordists"] if row else 0
        language.locutors_count = row["locutors"] if row else 0
        language.first_uploaded_at = row["first"] if row else None
        language.last_uploaded_at = row["last"] if row else None
        if language.qid in categories:
            language.commons_category = categories[language.qid]
        changed.append(language)
    fields = SUMMARY_FIELDS + (["commons_category"] if categories else [])
    Language.objects.bulk_update(changed, fields, batch_size=2000)

    known = {language.qid for language in changed}
    return sorted(qid for qid in stats if qid not in known)

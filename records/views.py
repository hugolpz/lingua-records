"""
API v1 endpoints: read-only JSON in the spirit of the MediaWiki Action API, for
dashboards, dictionaries and statistics (docs/files-database.md, API).
"""

import hashlib
from datetime import timedelta

from django.db.models import Count, Max, Min, Q, Sum
from django.db.models.functions import TruncDay, TruncMonth, TruncQuarter, TruncWeek, TruncYear
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view

from .api import (
    FILTER_PARAMETERS,
    FILTER_PARAMS,
    LIMIT_PARAMETERS,
    MAX_LIMIT,
    METRIC_PARAMETER,
    METRICS,
    QID,
    QUERY_TIME_LIMIT,
    UTC,
    ApiError,
    ApiView,
    add_months,
    date_field,
    date_range,
    encode_token,
    filter_records,
    iso,
    keyset_page,
    language_labels,
    offset_page,
    param,
    to_json,
)
from .models import Language, Record, RecordMonth, SyncState
from .monthly import month_of

RECORD_FIELDS = [
    "title", "page_id", "language_qid", "iso639_3", "recordist", "locutor", "transcription",
    "qualifier", "media_type", "parse_warnings", "last_uploader", "first_uploaded_at",
    "last_uploaded_at", "url", "size",
]
RECORD_DB_FIELDS = ["db_source", "db_source_at", "db_created_at", "db_updated_at", "db_notes"]
LANGUAGE_FIELDS = [
    "qid", "label", "native_label", "type", "iso639_3", "iso639_1", "lingualibre_id",
    "commons_category", "speakers", "latitude", "longitude", "ethnologue_status",
    "records_count", "recordists_count", "locutors_count", "first_uploaded_at", "last_uploaded_at",
]
LANGUAGE_DB_FIELDS = ["db_source", "db_source_at", "db_created_at", "db_updated_at"]

# Group keys of stats endpoints → Record field
GROUP_KEYS = {
    "language": "language",
    "iso639_3": "iso639_3",
    "recordist": "recordist",
    "locutor": "locutor",
    "last_uploader": "last_uploader",
    "media_type": "media_type",
}
INTERVALS = {"day": TruncDay, "week": TruncWeek, "month": TruncMonth, "quarter": TruncQuarter, "year": TruncYear}
MAX_BUCKETS = 10000

# records_monthly (records/monthly.py) answers time series by month, quarter or year of first
# upload, for these metrics and filters only: the other filters need columns of records.
MONTHLY_INTERVALS = {"month", "quarter", "year"}
MONTHLY_METRICS = {
    "records": lambda **kw: Sum("records", **kw),
    "recordists": lambda **kw: Count("recordist", distinct=True, **kw),
    "languages": lambda **kw: Count("language", distinct=True, **kw),
}
MONTHLY_GROUP_KEYS = {"language", "recordist"}
MONTHLY_FILTERS = {"language", "type", "recordist", "recordistmatch", "from", "to", "period", "dateon"}
OTHER_FILTERS = [name for name in FILTER_PARAMS if name not in MONTHLY_FILTERS]


def monthly_queryset(params, interval, metrics, groupby):
    """A RecordMonth queryset for this time series, or None when only `records` can answer it."""
    if interval not in MONTHLY_INTERVALS or not set(metrics) <= MONTHLY_METRICS.keys():
        return None
    if groupby is not None and groupby not in MONTHLY_GROUP_KEYS:
        return None
    if date_field(params) != "first_uploaded_at":
        return None
    if any(params.given(name) for name in OTHER_FILTERS) or params.get("recordistmatch", "exact") != "exact":
        return None
    start, end = date_range(params)
    if any(moment is not None and moment != month_of(moment) for moment in (start, end)):
        return None  # a range that cuts a month
    queryset = RecordMonth.objects.all()
    if languages := params.multi("language"):
        queryset = queryset.filter(language_id__in=languages)
    if types := params.choices("type", Language.Type.values):
        queryset = queryset.filter(language__type__in=types)
    if recordists := [value.replace("_", " ") for value in params.multi("recordist")]:
        queryset = queryset.filter(recordist__in=recordists)
    if start:
        queryset = queryset.filter(month__gte=start)
    if end:
        queryset = queryset.filter(month__lt=end)
    return queryset


# --- OpenAPI (shown at /api/v1/docs/) ----------------------------------------------

def obj(description="", **properties):
    """An OpenAPI object schema; a property given as a string is a string described by it."""
    properties = {k: {"type": "string", "description": v} if isinstance(v, str) else v for k, v in properties.items()}
    return {"type": "object", "description": description, "properties": properties}


def array(items, description=""):
    return {"type": "array", "items": items, "description": description}


INT = {"type": "integer"}
TIME = {"type": "string", "format": "date-time"}
ERROR = obj(
    "Every error, with a real HTTP status",
    error=obj(code="Machine-readable code", info="Human-readable message", param="The parameter at fault, if one"),
    meta=obj(curtimestamp=TIME),
)
ERRORS = {
    400: OpenApiResponse(ERROR, "Bad parameter: badvalue, missingparam, toomanyvalues, invalidparammix, badcontinue"),
    429: OpenApiResponse(ERROR, "ratelimited: too many requests from this address"),
    503: OpenApiResponse(ERROR, f"timeout: the query took over {QUERY_TIME_LIMIT} s; narrow the filters"),
}


def envelope(query, meta=None, paged=False):
    """The response body every endpoint shares, around its `query`."""
    properties = {"batchcomplete": {"type": "boolean"}}
    if paged:
        properties["continue"] = obj("Only when more rows remain", **{"continue": "Send it back as continue="})
    properties["query"] = obj(**query)
    properties["warnings"] = obj("Unrecognized parameters and other notices", main=array({"type": "string"}))
    properties["meta"] = obj(
        curtimestamp={**TIME, "description": "Time of the response"},
        dataupdated={**TIME, "description": "Last change to the records"},
        **(meta or {}),
    )
    return {"type": "object", "properties": properties}


def schema(summary, parameters=(), filters=True, paged=False, query=None, meta=None, description="",
           not_found=None, **kwargs):
    """OpenAPI description of an endpoint's GET: parameters, response body (`query` and extra `meta`), errors."""
    parameters = list(parameters) + (FILTER_PARAMETERS if filters else []) + (LIMIT_PARAMETERS if paged else [])
    if paged:
        meta = {"limit": {**INT, "description": "Rows per page"}, **(meta or {})}
    responses = {200: OpenApiResponse(envelope(query or {}, meta, paged), "Success"), **ERRORS}
    if not_found:
        responses[404] = OpenApiResponse(ERROR, not_found)
    return extend_schema_view(
        get=extend_schema(summary=summary, description=description or summary, parameters=parameters,
                          responses=responses, **kwargs)
    )


RECORD = obj("One file; prop picks the columns", **{
    name: ({**INT} if name in ("page_id", "size") else {**TIME} if name.endswith("_at")
           else array({"type": "string"}) if name == "parse_warnings" else "")
    for name in RECORD_FIELDS
})
LANGUAGE = obj("One language; prop picks the columns", **{
    name: ({**INT} if name.endswith("_count") or name == "speakers" else {"type": "number"} if name in ("latitude", "longitude")
           else {**TIME} if name.endswith("_at") else "")
    for name in LANGUAGE_FIELDS
})
COUNTS = obj(records=INT, recordists=INT, locutors=INT, languages=INT)


def props(params, public, db):
    """Columns from `prop` (several with |); `db` adds the db_* columns."""
    wanted = params.multi("prop")
    if not wanted:
        return list(public)
    allowed = public + db + ["db"]
    bad = [name for name in wanted if name not in allowed]
    if bad:
        raise ApiError("badvalue", f"Unrecognized value for prop: {', '.join(bad)} (allowed: {'|'.join(allowed)})", "prop")
    if wanted == ["db"]:
        return public + db
    return [name for name in public + db if name in wanted or (name in db and "db" in wanted)]


def record_row(row, fields):
    return {name: to_json(row["language_id" if name == "language_qid" else name]) for name in fields}


def normalize_title(title):
    """As MediaWiki: without File:, spaces for underscores, first letter in capitals."""
    title = " ".join(title.replace("_", " ").split())
    if title[:5].lower() == "file:":
        title = title[5:].lstrip()
    return title[:1].upper() + title[1:]


# --- records -------------------------------------------------------------------


@schema(
    "Recordings, filtered, or looked up by title",
    [
        param("titles", f"Up to {MAX_LIMIT} titles, with File: or not; filters are then ignored"),
        param("prop", f"Columns, several with |: {'|'.join(RECORD_FIELDS)}; db adds the db_* columns"),
        param("sort", "Order", enum=["-first_uploaded_at", "first_uploaded_at", "-last_uploaded_at",
                                     "last_uploaded_at", "title", "-title"]),
    ],
    paged=True,
    description="Rows of `records`, newest first by default. With `titles`, a lookup that also lists "
    "`normalized` titles and `missing` ones.",
    query={
        "records": array(RECORD),
        "normalized": array(obj(**{"from": "", "to": ""}), "With titles: titles rewritten as stored"),
        "missing": array(obj(title=""), "With titles: titles not found"),
    },
)
class RecordsView(ApiView):
    SORTS = ["-first_uploaded_at", "first_uploaded_at", "-last_uploaded_at", "last_uploaded_at", "title", "-title"]

    def run(self, params):
        fields = props(params, RECORD_FIELDS, RECORD_DB_FIELDS)
        columns = ["id"] + [("language_id" if name == "language_qid" else name) for name in fields]
        titles = params.multi("titles")
        if titles:
            return self.lookup(params, titles, fields, columns)

        queryset = filter_records(Record.objects.all(), params)
        sort = params.choice("sort", self.SORTS, "-first_uploaded_at")
        limit = params.limit()
        sort_field = sort.lstrip("-")
        values = queryset.values(*dict.fromkeys(columns + [sort_field]))
        rows, token = keyset_page(values, params, sort, limit, pk="id")
        return {"records": [record_row(row, fields) for row in rows]}, token, {"limit": limit}

    def lookup(self, params, titles, fields, columns):
        ignored = [name for name in FILTER_PARAMS + ["sort", "limit", "continue"] if params.given(name)]
        params.used.update(ignored)
        if ignored:
            params.warnings.append(f"Ignored with titles: {', '.join(ignored)}.")
        normalized, wanted = [], []
        for title in titles:
            name = normalize_title(title)
            if name != title:
                normalized.append({"from": title, "to": name})
            wanted.append(name)
        wanted = list(dict.fromkeys(wanted))
        found = {row["title"]: row for row in Record.objects.filter(title__in=wanted).values(*columns, "title")}
        query = {"records": [record_row(found[title], fields) for title in wanted if title in found]}
        if normalized:
            query["normalized"] = normalized
        missing = [{"title": title} for title in wanted if title not in found]
        if missing:
            query["missing"] = missing
        return query, None, {}


@schema("Number of recordings for the filters, without rows", query={"count": INT})
class RecordsCountView(ApiView):
    def run(self, params):
        return {"count": filter_records(Record.objects.all(), params).count()}, None, {}


# --- languages -----------------------------------------------------------------


@schema(
    "Languages with their summary counts",
    [
        param("language", "Language QIDs: Q150|Q1321"),
        param("iso639_3", "ISO 639-3 codes: fra|spa"),
        param("type", "Language type", enum=["spoken", "signed"]),
        param("hasrecords", "1: only languages with recordings; 0: only without", enum=["1", "0"]),
        param("search", "Part of the English label or the autonym, case-insensitive"),
        param("prop", f"Columns, several with |: {'|'.join(LANGUAGE_FIELDS)}; db adds the db_* columns"),
        param("sort", "Order", enum=["-records_count", "records_count", "-recordists_count", "label", "-label",
                                     "-last_uploaded_at", "qid"]),
    ],
    filters=False,
    paged=True,
    query={"languages": array(LANGUAGE)},
    description="Rows of `languages`, with counts refreshed after imports and by the live sync.",
    operation_id="languages_list",
)
class LanguagesView(ApiView):
    SORTS = ["-records_count", "records_count", "-recordists_count", "recordists_count", "label", "-label",
             "-last_uploaded_at", "last_uploaded_at", "qid", "-qid"]

    def run(self, params):
        fields = props(params, LANGUAGE_FIELDS, LANGUAGE_DB_FIELDS)
        queryset = Language.objects.all()
        if qids := params.multi("language"):
            queryset = queryset.filter(qid__in=qids)
        if codes := params.multi("iso639_3"):
            queryset = queryset.filter(iso639_3__in=codes)
        if types := params.choices("type", Language.Type.values):
            queryset = queryset.filter(type__in=types)
        has_records = params.boolean("hasrecords")
        if has_records is not None:
            queryset = queryset.filter(records_count__gt=0) if has_records else queryset.filter(records_count=0)
        if search := params.get("search"):
            queryset = queryset.filter(Q(label__icontains=search) | Q(native_label__icontains=search))
        sort = params.choice("sort", self.SORTS, "-records_count")
        limit = params.limit()
        values = queryset.values(*dict.fromkeys(["qid", sort.lstrip("-")] + fields))
        rows, token = keyset_page(values, params, sort, limit, pk="qid")
        languages = [{name: to_json(row[name]) for name in fields} for row in rows]
        return {"languages": languages}, token, {"limit": limit}


@schema(
    "One language and its summary",
    [param("qid", "Wikidata QID, e.g. Q150", location=OpenApiParameter.PATH, required=True),
     param("prop", "Columns; db adds the db_* columns")],
    filters=False,
    query={"language": LANGUAGE},
    not_found="nosuchlanguage: no language with this QID",
    operation_id="language_retrieve",
)
class LanguageView(ApiView):
    def run(self, params, qid):
        fields = props(params, LANGUAGE_FIELDS, LANGUAGE_DB_FIELDS)
        row = Language.objects.filter(qid=qid).values(*fields).first() if QID.match(qid) else None
        if row is None:
            raise ApiError("nosuchlanguage", f"No language {qid} (Wikidata QID, e.g. Q150)", "qid", status_code=404)
        return {"language": {name: to_json(row[name]) for name in fields}}, None, {}


# --- recordists ----------------------------------------------------------------


@schema(
    "One recordist: counts, languages and locutors, with the shared filters",
    [param("name", "Username, spaces or _", location=OpenApiParameter.PATH, required=True),
     param("locutorlimit", "Locutors listed, 1–500 (default 50)")],
    query={"recordist": obj(
        name="", records=INT, languages=INT, locutors=INT, transcriptions=INT,
        first_uploaded_at=TIME, last_uploaded_at=TIME,
        languages_list=array(obj(qid="", label="", records=INT, first_uploaded_at=TIME, last_uploaded_at=TIME)),
        locutors_list=array(obj(name="", records=INT), "Up to locutorlimit, most records first"),
    )},
    not_found="nosuchrecordist: no recordings by this name, for these filters",
)
class RecordistView(ApiView):
    def run(self, params, name):
        name = name.replace("_", " ").strip()
        if not Record.objects.filter(recordist=name).exists():
            raise ApiError("nosuchrecordist", f"No recordings by {name}", "name", status_code=404)
        queryset = filter_records(Record.objects.filter(recordist=name), params)
        totals = queryset.aggregate(
            **{metric: METRICS[metric]() for metric in ("records", "languages", "locutors", "transcriptions")},
            first_uploaded_at=Min("first_uploaded_at"),
            last_uploaded_at=Max("last_uploaded_at"),
        )
        languages = list(
            queryset.values("language")
            .annotate(records=Count("id"), first=Min("first_uploaded_at"), last=Max("last_uploaded_at"))
            .order_by("-records", "language")
        )
        labels = language_labels([row["language"] for row in languages])
        locutor_limit = params.integer("locutorlimit", 50, 1, MAX_LIMIT)
        locutors = queryset.values("locutor").annotate(records=Count("id")).order_by("-records", "locutor")
        recordist = {
            "name": name,
            **{key: to_json(value) for key, value in totals.items()},
            "languages_list": [
                {
                    "qid": row["language"],
                    "label": labels.get(row["language"]),
                    "records": row["records"],
                    "first_uploaded_at": iso(row["first"]),
                    "last_uploaded_at": iso(row["last"]),
                }
                for row in languages
            ],
            "locutors_list": [
                {"name": row["locutor"], "records": row["records"]} for row in locutors[:locutor_limit]
            ],
        }
        return {"recordist": recordist}, None, {}


# --- stats ---------------------------------------------------------------------


def floor(moment, interval):
    day = moment.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    if interval == "day":
        return day
    if interval == "week":
        return day - timedelta(days=day.weekday())  # Monday, as TruncWeek
    month = day.replace(day=1)
    if interval == "month":
        return month
    if interval == "quarter":
        return month.replace(month=(month.month - 1) // 3 * 3 + 1)
    return month.replace(month=1)


def next_bucket(moment, interval):
    if interval == "day":
        return moment + timedelta(days=1)
    if interval == "week":
        return moment + timedelta(days=7)
    return add_months(moment, {"month": 1, "quarter": 3, "year": 12}[interval])


@schema(
    "Time series, zero-filled, optionally split by one key",
    [
        param("interval", "Bucket size (default month)", enum=list(INTERVALS)),
        METRIC_PARAMETER,
        param("groupby", "Split into one series per value of a key", enum=list(GROUP_KEYS)),
        param("top", "With groupby: series kept, 1–50 (default 10); the rest is summed in other"),
    ],
    description="One value per bucket and metric, 0 for empty buckets. Monthly, quarterly and yearly series "
    "of records, recordists or languages by first upload date are read from the summary table "
    "`records_monthly` (milliseconds), unless a filter needs `records` (locutor, transcription, iso639_3, "
    "media_type, haswarnings, last_uploader, a non-exact recordist match, a range that cuts a month); "
    "`meta.table` says which table answered.",
    query={"timeseries": obj(
        interval="", dateon="", groupby="Present with groupby",
        metrics=array({"type": "string"}),
        buckets=array(TIME, "Start of each bucket (UTC)"),
        series=array(obj(
            "One series, or one per group plus other",
            key="The group value (with groupby)", other={"type": "boolean", "description": "The groups beyond top, summed"},
            records=array(INT, "One property per metric, one value per bucket"),
        )),
    )},
    meta={"table": {"type": "string", "enum": ["records_monthly", "records"],
                    "description": "Table that answered: the summary records_monthly, or records"}},
)
class TimeseriesView(ApiView):
    def run(self, params):
        interval = params.choice("interval", list(INTERVALS), "month")
        metrics = params.choices("metric", list(METRICS), ["records"])
        groupby = params.get("groupby")
        if groupby is not None and groupby not in GROUP_KEYS:
            raise ApiError("badvalue", f"groupby must be one of: {', '.join(GROUP_KEYS)}", "groupby")
        top = params.integer("top", 10, 1, 50)
        queryset = filter_records(Record.objects.all(), params)  # also checks the filters
        dateon = date_field(params)
        start, end = date_range(params)
        field, functions, table = dateon, METRICS, "records"
        monthly = monthly_queryset(params, interval, metrics, groupby)
        if monthly is not None:  # thousands of rows instead of every file
            queryset, field, functions, table = monthly, "month", MONTHLY_METRICS, "records_monthly"
        queryset = queryset.exclude(**{f"{field}__isnull": True}).annotate(bucket=INTERVALS[interval](field, tzinfo=UTC))
        aggregates = {metric: functions[metric]() for metric in metrics}

        def by_bucket(rows_queryset, *keys):
            return rows_queryset.values("bucket", *keys).annotate(**aggregates).order_by("bucket")

        series_rows = []  # (series head, rows)
        if groupby:
            key = GROUP_KEYS[groupby]
            ranked = (
                queryset.exclude(**{f"{key}__isnull": True})
                .values(key)
                .annotate(rank=functions[metrics[0]]())
                .order_by("-rank", key)[:top]
            )
            keys = [row[key] for row in ranked]
            labels = language_labels(keys) if groupby == "language" else {}
            grouped = {}
            for row in by_bucket(queryset.filter(**{f"{key}__in": keys}), key):
                grouped.setdefault(row[key], []).append(row)
            for value in keys:
                head = {"key": value}
                if groupby == "language":
                    head["label"] = labels.get(value)
                series_rows.append((head, grouped.get(value, [])))
            other = list(by_bucket(queryset.exclude(**{f"{key}__in": keys})))
            if other:
                series_rows.append(({"other": True}, other))
        else:
            series_rows.append(({}, list(by_bucket(queryset))))

        seen = [row["bucket"] for _, rows in series_rows for row in rows]
        if not seen and not start:
            buckets = []
        else:
            first = floor(start or min(seen), interval)
            last_moment = end - timedelta(microseconds=1) if end else max([timezone.now(), *seen])
            last = floor(last_moment, interval)
            buckets = []
            moment = first
            while moment <= last:
                buckets.append(moment)
                if len(buckets) > MAX_BUCKETS:
                    raise ApiError(
                        "toomanybuckets",
                        f"Over {MAX_BUCKETS} buckets: use a larger interval or a shorter from/to",
                        "interval",
                    )
                moment = next_bucket(moment, interval)
        index = {moment: position for position, moment in enumerate(buckets)}

        series = []
        for head, rows in series_rows:
            values = {metric: [0] * len(buckets) for metric in metrics}
            for row in rows:
                position = index.get(floor(row["bucket"], interval))
                if position is not None:
                    for metric in metrics:
                        values[metric][position] = row[metric]
            series.append({**head, **values})
        timeseries = {
            "interval": interval,
            "dateon": "first" if dateon == "first_uploaded_at" else "last",
            "metrics": metrics,
            "buckets": [iso(moment) for moment in buckets],
            "series": series,
        }
        if groupby:
            timeseries["groupby"] = groupby
        return {"timeseries": timeseries}, None, {"table": table}


@schema(
    "Counts per group: rankings, distributions, breakdowns",
    [
        param("groupby", f"One or two keys with |: {'|'.join([*GROUP_KEYS, 'year', 'month'])}", required=True),
        METRIC_PARAMETER,
        param("sort", "A metric or a key, - for descending (default -<first metric>)"),
    ],
    paged=True,
    query={"groups": array(obj("One property per groupby key and per metric", recordist="e.g. with groupby=recordist",
                                records=INT))},
)
class GroupsView(ApiView):
    def run(self, params):
        keys = params.choices("groupby", [*GROUP_KEYS, "year", "month"])
        if not keys:
            raise ApiError("missingparam", "groupby is required: one or two keys", "groupby")
        if len(keys) > 2:
            raise ApiError("toomanyvalues", "groupby takes at most two keys", "groupby")
        metrics = params.choices("metric", list(METRICS), ["records"])
        sort = params.get("sort", f"-{metrics[0]}")
        if sort.lstrip("-") not in metrics + keys:
            raise ApiError("badvalue", f"sort must be one of {', '.join(metrics + keys)}, with - for descending", "sort")
        limit = params.limit()
        queryset = filter_records(Record.objects.all(), params)
        field = date_field(params)
        if "year" in keys:
            queryset = queryset.annotate(year=TruncYear(field, tzinfo=UTC))
        if "month" in keys:
            queryset = queryset.annotate(month=TruncMonth(field, tzinfo=UTC))

        query_hash = hashlib.md5(
            repr(sorted((k, v) for k, v in params.query.lists() if k != "continue")).encode()
        ).hexdigest()[:12]
        offset = offset_page(params, query_hash)
        grouped = (
            queryset.values(*keys)
            .annotate(**{metric: METRICS[metric]() for metric in metrics})
            .order_by(sort, *keys)
        )
        rows = list(grouped[offset : offset + limit + 1])
        token = encode_token({"q": query_hash, "o": offset + limit}) if len(rows) > limit else None
        rows = rows[:limit]
        labels = language_labels([row["language"] for row in rows]) if "language" in keys else {}

        groups = []
        for row in rows:
            group = {}
            for key in keys:
                value = row[key]
                if key == "year":
                    value = value.year if value else None
                elif key == "month":
                    value = value.strftime("%Y-%m") if value else None
                group[key] = value
            if "language" in keys:
                group["label"] = labels.get(row["language"])
            group.update({metric: row[metric] for metric in metrics})
            groups.append(group)
        return {"groups": groups}, token, {"limit": limit}


@schema(
    "Totals for the filters, with the last 24 hours, 7 and 30 days and the span before each",
    query={"summary": obj(
        records=INT, recordists=INT, locutors=INT, languages=INT, transcriptions=INT,
        first_uploaded_at=TIME, last_uploaded_at=TIME,
        windows=obj("24h, 7d and 30d: counts in the window, and in the span before it", **{
            window: obj(**COUNTS["properties"], previous=COUNTS) for window in ("24h", "7d", "30d")
        }),
    )},
    meta={"windowend": {**TIME, "description": "End of the windows"}},
)
class SummaryView(ApiView):
    WINDOWS = {"24h": timedelta(days=1), "7d": timedelta(days=7), "30d": timedelta(days=30)}
    WINDOW_METRICS = ["records", "recordists", "locutors", "languages"]

    def run(self, params):
        queryset = filter_records(Record.objects.all(), params)
        field = date_field(params)
        now = timezone.now()
        aggregates = {metric: METRICS[metric]() for metric in METRICS}
        aggregates["first"] = Min("first_uploaded_at")  # not named as the fields the filters use
        aggregates["last"] = Max("last_uploaded_at")
        for name, span in self.WINDOWS.items():
            current = Q(**{f"{field}__gte": now - span, f"{field}__lt": now})
            previous = Q(**{f"{field}__gte": now - 2 * span, f"{field}__lt": now - span})
            for metric in self.WINDOW_METRICS:
                aggregates[f"{name}_{metric}"] = METRICS[metric](filter=current)
                aggregates[f"{name}_previous_{metric}"] = METRICS[metric](filter=previous)
        result = queryset.aggregate(**aggregates)
        summary = {metric: result[metric] for metric in METRICS}
        summary["first_uploaded_at"] = iso(result["first"])
        summary["last_uploaded_at"] = iso(result["last"])
        summary["windows"] = {
            name: {
                **{metric: result[f"{name}_{metric}"] for metric in self.WINDOW_METRICS},
                "previous": {metric: result[f"{name}_previous_{metric}"] for metric in self.WINDOW_METRICS},
            }
            for name in self.WINDOWS
        }
        return {"summary": summary}, None, {"windowend": iso(now)}


# --- status and help -----------------------------------------------------------


@schema(
    "Data freshness: last sync per source, row counts, live lag",
    filters=False,
    query={"status": obj(
        records=INT, languages=INT, languages_with_records=INT,
        sources=array(obj(db_source="", records=INT, last_read_at=TIME)),
        last_live_event_at=TIME, live_lag_seconds=INT, live_heartbeat_at=TIME, live_started_at=TIME,
        live_counts=obj("Changes applied since live_started_at", upsert=INT, move=INT, delete=INT, skipped=INT),
    )},
)
class StatusView(ApiView):
    cache_seconds = 10

    def run(self, params):
        now = timezone.now()
        sources = list(
            Record.objects.values("db_source")
            .annotate(records=Count("id"), last=Max("db_source_at"))
            .order_by("db_source")
        )
        live = SyncState.objects.filter(name="live").first()
        last_live = live.last_event_at if live else None
        status = {
            "records": sum(row["records"] for row in sources),
            "languages": Language.objects.count(),
            "languages_with_records": Language.objects.filter(records_count__gt=0).count(),
            "sources": [
                {"db_source": row["db_source"], "records": row["records"], "last_read_at": iso(row["last"])}
                for row in sources
            ],
            # Live worker: stream position (time of the last event read) and health
            "last_live_event_at": iso(last_live),
            "live_lag_seconds": int((now - last_live).total_seconds()) if last_live else None,
            "live_heartbeat_at": iso(live.heartbeat_at) if live else None,
            "live_started_at": iso(live.started_at) if live else None,
            "live_counts": live.counts if live else None,
        }
        return {"status": status}, None, {}


ENDPOINTS = [
    ("/api/v1/records", "Recordings with the shared filters, prop, sort, limit, continue; or titles=A|B lookups"),
    ("/api/v1/records/count", "Number of recordings for the shared filters"),
    ("/api/v1/stats/timeseries", "Zero-filled time series: interval, metric, groupby, top"),
    ("/api/v1/stats/groups", "Counts per group: groupby (one or two keys), metric, sort, limit"),
    ("/api/v1/stats/summary", "Totals and 24h/7d/30d windows with the span before"),
    ("/api/v1/languages", "Languages with summary counts: type, iso639_3, hasrecords, search, sort"),
    ("/api/v1/languages/{qid}", "One language"),
    ("/api/v1/recordists/{name}", "One recordist: counts, languages, locutors"),
    ("/api/v1/status", "Data freshness and row counts"),
]


@schema(
    "This help: endpoints, shared filters and links",
    filters=False,
    query={"endpoints": array(obj(path="", description="")), "sharedfilters": obj(), "conventions": obj(),
           "links": obj(docs="", openapi=""), "counts": obj(records=INT, languages=INT)},
)
class HelpView(ApiView):
    def run(self, params):
        absolute = self.request.build_absolute_uri
        help_ = {
            "endpoints": [{"path": path, "description": description} for path, description in ENDPOINTS],
            "sharedfilters": {p.name: p.description for p in FILTER_PARAMETERS},
            "conventions": {
                "verbs": "GET and HEAD (OPTIONS for CORS); others get 405",
                "multiplevalues": "Separate values with |: language=Q150|Q1321",
                "limit": f"1–{MAX_LIMIT} or max; lists default to 50",
                "continue": "Send back query continue.continue for the next page",
                "errors": '{"error": {"code", "info", "param"}} with an HTTP status',
            },
            "links": {"docs": absolute("/api/v1/docs/"), "openapi": absolute("/api/v1/openapi.json")},
            "counts": {"records": Record.objects.count(), "languages": Language.objects.count()},
        }
        return help_, None, {}

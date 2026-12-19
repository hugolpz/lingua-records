"""
Shared layer of the read-only API (docs/files-database.md, API): the MediaWiki-style
envelope and errors, parameter parsing with warnings for unknown parameters, keyset
continuation tokens, the shared record filters, caching headers and the query time limit.
"""

import base64
import binascii
import hashlib
import json
import re
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone

from django.db import OperationalError, connection
from django.db.models import Count, Max, Q
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.http import http_date
from django.views import defaults
from drf_spectacular.utils import OpenApiParameter
from rest_framework.exceptions import APIException, MethodNotAllowed, NotFound, Throttled
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.views import exception_handler as drf_exception_handler

from .models import Language, Record

UTC = dt_timezone.utc
DEFAULT_LIMIT = 50
MAX_LIMIT = 500
QUERY_TIME_LIMIT = 10  # seconds, MariaDB max_statement_time
REGEX_MAX_LENGTH = 200
QID = re.compile(r"^Q[1-9]\d*$")
ER_STATEMENT_TIMEOUT = 1969  # MariaDB "Query execution was interrupted (max_statement_time exceeded)"

# Distinct-count metrics shared by stats endpoints
METRICS = {
    "records": lambda **kw: Count("id", **kw),
    "recordists": lambda **kw: Count("recordist", distinct=True, **kw),
    "locutors": lambda **kw: Count("locutor", distinct=True, **kw),
    "languages": lambda **kw: Count("language", distinct=True, **kw),
    "transcriptions": lambda **kw: Count("transcription", distinct=True, **kw),
}


# --- errors --------------------------------------------------------------------


class ApiError(APIException):
    """An error answered as {"error": {"code", "info", "param"}} with a real HTTP status."""

    def __init__(self, code, info, param=None, status_code=400):
        self.status_code = status_code
        self.error = {"code": code, "info": info}
        if param:
            self.error["param"] = param
        super().__init__(info, code)


def exception_handler(exc, context):
    """DRF exception handler: every error gets the same envelope (REST_FRAMEWORK setting)."""
    response = drf_exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(exc, ApiError):
        error = exc.error
    elif isinstance(exc, MethodNotAllowed):
        error = {
            "code": "methodnotallowed",
            "info": f"{context['request'].method} is not allowed: this API is read-only (GET, HEAD, OPTIONS)",
        }
    elif isinstance(exc, Throttled):
        wait = f"; retry in {exc.wait:.0f} s" if exc.wait else ""
        error = {"code": "ratelimited", "info": f"Too many requests{wait}"}
    elif isinstance(exc, NotFound):
        error = {"code": "notfound", "info": str(exc.detail)}
    else:
        error = {"code": getattr(exc, "default_code", "error"), "info": str(getattr(exc, "detail", exc))}
    response.data = {"error": error, "meta": {"curtimestamp": iso(timezone.now())}}
    return response


def not_found(request, exception=None):
    """handler404: JSON under /api/, Django's page elsewhere."""
    if request.path.startswith("/api/"):
        return JsonResponse(
            {
                "error": {"code": "notfound", "info": f"No endpoint at {request.path}; see /api/v1/"},
                "meta": {"curtimestamp": iso(timezone.now())},
            },
            status=404,
        )
    return defaults.page_not_found(request, exception)


# --- values --------------------------------------------------------------------


def iso(value):
    """ISO 8601 UTC with Z, to the second."""
    if value is None:
        return None
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_json(value):
    return iso(value) if isinstance(value, datetime) else value


def language_labels(qids):
    qids = [qid for qid in qids if qid]
    return dict(Language.objects.filter(qid__in=qids).values_list("qid", "label")) if qids else {}


# --- parameters ----------------------------------------------------------------


class Params:
    """Query parameters. Tracks which ones a view reads, to warn about the others."""

    def __init__(self, request):
        self.query = request.query_params
        self.used = {"format"}
        self.warnings = []

    def given(self, name):
        return bool(self.query.get(name, "").strip())

    def get(self, name, default=None):
        self.used.add(name)
        value = self.query.get(name)
        if value is None or not value.strip():
            return default
        return value.strip()

    def multi(self, name, limit=MAX_LIMIT):
        """`|`-separated values, deduplicated, in order."""
        value = self.get(name)
        if value is None:
            return []
        values = list(dict.fromkeys(part.strip() for part in value.split("|") if part.strip()))
        if len(values) > limit:
            raise ApiError("toomanyvalues", f"Too many values for {name}: the limit is {limit}", name)
        return values

    def choice(self, name, choices, default):
        value = self.get(name, default)
        if value not in choices:
            raise ApiError("badvalue", f"{name} must be one of: {', '.join(choices)}", name)
        return value

    def choices(self, name, choices, default=()):
        values = self.multi(name) or list(default)
        bad = [value for value in values if value not in choices]
        if bad:
            raise ApiError(
                "badvalue", f"Unrecognized value for {name}: {', '.join(bad)} (allowed: {', '.join(choices)})", name
            )
        return values

    def boolean(self, name):
        value = self.get(name)
        if value is None:
            return None
        if value.lower() in ("1", "true", "yes"):
            return True
        if value.lower() in ("0", "false", "no"):
            return False
        raise ApiError("badvalue", f"{name} must be 1 or 0", name)

    def integer(self, name, default, minimum=1, maximum=None):
        value = self.get(name)
        if value is None:
            return default
        if not value.isdigit() or int(value) < minimum or (maximum and int(value) > maximum):
            bounds = f"between {minimum} and {maximum}" if maximum else f"at least {minimum}"
            raise ApiError("badvalue", f"{name} must be an integer {bounds}", name)
        return int(value)

    def limit(self, default=DEFAULT_LIMIT, maximum=MAX_LIMIT):
        value = self.get("limit")
        if value is None:
            return default
        if value == "max":
            return maximum
        if not value.isdigit() or int(value) < 1:
            raise ApiError("badvalue", "limit must be a positive integer or max", "limit")
        if int(value) > maximum:
            self.warnings.append(f"limit may not be over {maximum}: {maximum} applied.")
        return min(int(value), maximum)

    def unknown(self):
        return sorted(set(self.query) - self.used)


# --- continuation --------------------------------------------------------------


def encode_token(state):
    raw = json.dumps(state, separators=(",", ":"), default=str).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_token(token):
    try:
        state = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if not isinstance(state, dict):
            raise ValueError
        return state
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise ApiError("badcontinue", "Invalid continue: send back the value of a previous response", "continue")


def keyset_page(queryset, params, sort, limit, pk):
    """
    One page of `queryset` (a .values() queryset) sorted on `sort` (`field` or `-field`)
    then the primary key, from the `continue` token: keyset pagination, no OFFSET.
    NULLs sort first ascending and last descending, as in MariaDB and SQLite.
    Returns (rows, next token or None).
    """
    field = sort.lstrip("-")
    descending = sort.startswith("-")
    token = params.get("continue")
    if token:
        state = decode_token(token)
        if state.get("sort") != sort or "k" not in state:
            raise ApiError("badcontinue", "continue does not match this sort; start again without it", "continue")
        value = state.get("v")
        if state.get("t") == "dt" and value is not None:
            value = parse_datetime(value)
        queryset = queryset.filter(after(field, descending, value, state["k"], pk))
    order = [f"-{field}", f"-{pk}"] if descending else [field, pk]
    rows = list(queryset.order_by(*order)[: limit + 1])
    if len(rows) <= limit:
        return rows, None
    rows = rows[:limit]
    last = rows[-1]
    value = last[field]
    state = {"sort": sort, "v": value.isoformat() if isinstance(value, datetime) else value, "k": last[pk]}
    if isinstance(value, datetime):
        state["t"] = "dt"
    return rows, encode_token(state)


def after(field, descending, value, key, pk):
    """Rows after (value, key) in the sort order."""
    beyond = "lt" if descending else "gt"
    if value is None:
        nulls = Q(**{f"{field}__isnull": True, f"{pk}__{beyond}": key})
        return nulls if descending else nulls | Q(**{f"{field}__isnull": False})
    condition = Q(**{f"{field}__{beyond}": value}) | Q(**{field: value, f"{pk}__{beyond}": key})
    if descending:
        condition |= Q(**{f"{field}__isnull": True})
    return condition


def offset_page(params, query_hash):
    """Offset for aggregated lists (stats/groups), whose rows have no stable key."""
    token = params.get("continue")
    if not token:
        return 0
    state = decode_token(token)
    if state.get("q") != query_hash or not isinstance(state.get("o"), int) or state["o"] < 0:
        raise ApiError("badcontinue", "continue does not match this query; start again without it", "continue")
    return state["o"]


# --- shared filters ------------------------------------------------------------

FILTER_PARAMS = [
    "language", "iso639_3", "type",
    "recordist", "recordistmatch", "locutor", "locutormatch", "last_uploader", "last_uploadermatch",
    "transcription", "transcriptionmatch", "media_type",
    "from", "to", "period", "dateon", "haswarnings",
]


def date_field(params):
    dateon = params.choice("dateon", ["first", "last"], "first")
    return "first_uploaded_at" if dateon == "first" else "last_uploaded_at"


def parse_moment(value, name):
    """A date (YYYY-MM-DD) or an ISO 8601 date and time; naive values are UTC. Returns (datetime, is_date)."""
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC), True
        except ValueError:
            pass
    else:
        try:
            moment = parse_datetime(value)
        except ValueError:
            moment = None
        if moment:
            return (moment if moment.tzinfo else moment.replace(tzinfo=UTC)), False
    raise ApiError("badvalue", f"{name} must be a date (2026-12-31) or an ISO 8601 time (2026-12-31T23:59:59Z)", name)


def add_months(moment, months):
    year, month = divmod(moment.month - 1 + months, 12)
    return moment.replace(year=moment.year + year, month=month + 1)


def date_range(params):
    """(start, end) from `period` or `from`/`to`, end exclusive; either may be None."""
    period, start_raw, end_raw = params.get("period"), params.get("from"), params.get("to")
    if period and (start_raw or end_raw):
        raise ApiError("invalidparammix", "period cannot be used with from or to", "period")
    if period:
        match = re.fullmatch(r"(\d{4})(\d{2})?(\d{2})?", period)
        try:
            year, month, day = match.groups()
            start = datetime(int(year), int(month or 1), int(day or 1), tzinfo=UTC)
        except (AttributeError, ValueError):
            raise ApiError("badvalue", "period must be a year (2026), a month (202612) or a day (20261219)", "period")
        end = start + timedelta(days=1) if day else add_months(start, 1 if month else 12)
        return start, end
    start = parse_moment(start_raw, "from")[0] if start_raw else None
    end = None
    if end_raw:
        moment, is_date = parse_moment(end_raw, "to")
        end = moment + (timedelta(days=1) if is_date else timedelta(microseconds=1))  # `to` is inclusive
    if start and end and start >= end:
        raise ApiError("badvalue", "from must be before to", "from")
    return start, end


def text_filter(queryset, params, field, matches, case_insensitive=False):
    match = params.choice(f"{field}match", matches, "exact")
    if match == "regex":
        pattern = params.get(field)  # a regex may contain |
        if pattern is None:
            return queryset
        if len(pattern) > REGEX_MAX_LENGTH:
            raise ApiError("badvalue", f"{field} regex is over {REGEX_MAX_LENGTH} characters", field)
        try:
            re.compile(pattern)
        except re.error as error:
            raise ApiError("badvalue", f"{field} is not a valid regex: {error}", field)
        return queryset.filter(**{f"{field}__{'iregex' if case_insensitive else 'regex'}": pattern})
    values = params.multi(field)
    if field != "transcription":
        values = [value.replace("_", " ") for value in values]  # usernames
    if not values:
        return queryset
    if match == "exact":
        return queryset.filter(**{f"{field}__in": values})
    lookup = {"prefix": "startswith", "contains": "contains"}[match]
    if case_insensitive:
        lookup = "i" + lookup
    condition = Q()
    for value in values:
        condition |= Q(**{f"{field}__{lookup}": value})
    return queryset.filter(condition)


def filter_records(queryset, params):
    """Applies the shared filters (design, Shared filters) to a Record queryset."""
    languages = params.multi("language")
    bad = [value for value in languages if not QID.match(value)]
    if bad:
        raise ApiError("badvalue", f"language takes Wikidata QIDs (Q150|Q1321), not: {', '.join(bad)}", "language")
    if languages:
        queryset = queryset.filter(language_id__in=languages)
    if iso639_3 := params.multi("iso639_3"):
        queryset = queryset.filter(iso639_3__in=iso639_3)
    if types := params.choices("type", Language.Type.values):
        queryset = queryset.filter(language__type__in=types)
    for name in ("recordist", "locutor", "last_uploader"):
        queryset = text_filter(queryset, params, name, ["exact", "prefix", "regex"])
    queryset = text_filter(
        queryset, params, "transcription", ["exact", "prefix", "contains", "regex"], case_insensitive=True
    )
    if media_types := params.multi("media_type"):
        queryset = queryset.filter(media_type__in=media_types)
    field = date_field(params)
    start, end = date_range(params)
    if start:
        queryset = queryset.filter(**{f"{field}__gte": start})
    if end:
        queryset = queryset.filter(**{f"{field}__lt": end})
    warnings = params.boolean("haswarnings")
    if warnings is True:
        queryset = queryset.exclude(parse_warnings=[])
    elif warnings is False:
        queryset = queryset.filter(parse_warnings=[])
    return queryset


# --- OpenAPI parameters --------------------------------------------------------


def param(name, description, type_=str, enum=None, location=OpenApiParameter.QUERY, required=False):
    return OpenApiParameter(name, type_, location, required=required, description=description, enum=enum)


FILTER_PARAMETERS = [
    param("language", "Language QIDs, several with |: Q150|Q1321"),
    param("iso639_3", "ISO 639-3 codes: fra|spa"),
    param("type", "Language type", enum=["spoken", "signed"]),
    param("recordist", "Recordist usernames (exact by default)"),
    param("recordistmatch", "How recordist matches", enum=["exact", "prefix", "regex"]),
    param("locutor", "Locutor (speaker) names, as in filenames"),
    param("locutormatch", "How locutor matches", enum=["exact", "prefix", "regex"]),
    param("last_uploader", "Username of the last uploader"),
    param("last_uploadermatch", "How last_uploader matches", enum=["exact", "prefix", "regex"]),
    param("transcription", "Transcription (the word or phrase), case-insensitive"),
    param("transcriptionmatch", "How transcription matches", enum=["exact", "prefix", "contains", "regex"]),
    param("media_type", "audio/wav, audio/ogg, video/webm…"),
    param("from", "Start date or time (2026-01-01, 2026-01-01T10:00:00Z), inclusive"),
    param("to", "End date or time, inclusive"),
    param("period", "A year (2026), month (202612) or day (20261219); not with from/to"),
    param("dateon", "Date that from/to/period and intervals use", enum=["first", "last"]),
    param("haswarnings", "1: only titles with parse warnings; 0: only without", enum=["1", "0"]),
]
LIMIT_PARAMETERS = [
    param("limit", f"Rows per page: 1–{MAX_LIMIT} or max (default {DEFAULT_LIMIT})"),
    param("continue", "Token from the previous response's continue, for the next page"),
]
METRIC_PARAMETER = param("metric", f"Several with |: {'|'.join(METRICS)} (default records)")


# --- base view -----------------------------------------------------------------


def data_updated():
    return Record.objects.aggregate(updated=Max("db_updated_at"))["updated"]


class ApiView(APIView):
    """
    GET (and HEAD) only. Subclasses implement run(params, **kwargs) and return
    (query dict, continue token or None, extra meta dict).
    """

    http_method_names = ["get", "head", "options"]
    cache_seconds = 60

    def get(self, request, *args, **kwargs):
        params = Params(request)
        if connection.vendor == "mysql":
            with connection.cursor() as cursor:
                cursor.execute("SET SESSION max_statement_time = %s", [QUERY_TIME_LIMIT])
        try:
            query, token, meta = self.run(params, **kwargs)
        except OperationalError as error:
            if error.args and error.args[0] == ER_STATEMENT_TIMEOUT:
                raise ApiError(
                    "timeout", f"The query took over {QUERY_TIME_LIMIT} s: narrow the filters", status_code=503
                )
            raise
        body = {"batchcomplete": True}
        if token:
            body["continue"] = {"continue": token}
        body["query"] = query
        warnings = params.warnings + [f"Unrecognized parameter: {name}." for name in params.unknown()]
        if warnings:
            body["warnings"] = {"main": warnings}
        updated = data_updated()
        body["meta"] = {"curtimestamp": iso(timezone.now()), "dataupdated": iso(updated), **meta}
        response = Response(body)
        if updated:
            response["Last-Modified"] = http_date(updated.timestamp())
        return response

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        data = getattr(response, "data", None)
        if response.status_code == 200 and isinstance(data, dict) and "batchcomplete" in data:
            response["Cache-Control"] = f"public, max-age={self.cache_seconds}"
            # ETag without curtimestamp, so that polling gets 304 while the data is unchanged
            stable = {**data, "meta": {k: v for k, v in data["meta"].items() if k != "curtimestamp"}}
            renderer = getattr(request, "accepted_renderer", None)
            digest = hashlib.md5(
                json.dumps([stable, getattr(renderer, "format", "")], sort_keys=True, default=str).encode()
            ).hexdigest()
            response["ETag"] = f'"{digest}"'
        return response

    def run(self, params, **kwargs):
        raise NotImplementedError

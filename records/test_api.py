"""Tests of the API v1 endpoints (docs/files-database.md, API), on SQLite."""

from datetime import datetime, timedelta, timezone as dt_timezone

from django.test import TestCase
from django.utils import timezone

from records.models import Language, Record
from records.monthly import rebuild_monthly

UTC = dt_timezone.utc


def at(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


class ApiTestCase(TestCase):
    @classmethod
    def setUpTestData(cls):
        Language.objects.create(qid="Q150", label="French", type="spoken", iso639_3="fra", records_count=4)
        Language.objects.create(qid="Q1321", label="Spanish", type="spoken", iso639_3="spa", records_count=1)
        Language.objects.create(qid="Q33765", label="Nicaraguan Sign Language", type="signed", iso639_3="ncs")
        rows = [
            ("LL-Q150 (fra)-Alice-chat.wav", "Q150", "Alice", "Alice", "chat", "2026-01-10T10:00:00"),
            ("LL-Q150 (fra)-Alice-chien.wav", "Q150", "Alice", "Bea", "chien", "2026-01-20T10:00:00"),
            ("LL-Q150 (fra)-Bob-chaton.wav", "Q150", "Bob", "Bob", "chaton", "2026-03-05T10:00:00"),
            ("LL-Q150 (fra)-Alicia-maison.wav", "Q150", "Alicia", "Alicia", "maison", "2025-12-31T23:00:00"),
            ("LL-Q1321 (spa)-Bob-gato.wav", "Q1321", "Bob", "Bob", "gato", "2026-03-06T10:00:00"),
        ]
        for title, qid, recordist, locutor, transcription, date in rows:
            Record.objects.create(
                title=title, language_id=qid, iso639_3=title[8:11] if qid == "Q150" else "spa",
                recordist=recordist, locutor=locutor, transcription=transcription,
                media_type="audio/wav", last_uploader=recordist,
                first_uploaded_at=at(date), last_uploaded_at=at(date),
                parse_warnings=["uploader-mismatch"] if locutor == "Bea" else [],
            )
        rebuild_monthly()  # monthly time series read records_monthly

    def get(self, path, status=200, **headers):
        response = self.client.get(f"/api/v1/{path}", HTTP_ACCEPT="application/json", **headers)
        self.assertEqual(response.status_code, status, response.content[:300])
        return response

    def query(self, path):
        return self.get(path).json()["query"]

    def titles(self, path):
        return [row["title"] for row in self.query(path)["records"]]


class ConventionsTests(ApiTestCase):
    def test_envelope_and_unknown_parameter_warning(self):
        body = self.get("records/count?foo=1").json()
        self.assertTrue(body["batchcomplete"])
        self.assertEqual(body["warnings"], {"main": ["Unrecognized parameter: foo."]})
        self.assertIn("curtimestamp", body["meta"])
        self.assertIn("dataupdated", body["meta"])

    def test_read_only(self):
        for method in ("post", "put", "patch", "delete"):
            response = getattr(self.client, method)("/api/v1/records")
            self.assertEqual(response.status_code, 405)
            self.assertEqual(response.json()["error"]["code"], "methodnotallowed")
        self.assertEqual(self.client.head("/api/v1/records").status_code, 200)
        self.assertEqual(self.client.options("/api/v1/records").status_code, 200)

    def test_errors_have_code_info_param(self):
        error = self.get("records?limit=abc", status=400).json()["error"]
        self.assertEqual(error, {"code": "badvalue", "info": "limit must be a positive integer or max", "param": "limit"})
        self.assertEqual(self.get("records?period=2026&from=2026-01-01", status=400).json()["error"]["code"], "invalidparammix")
        self.assertEqual(self.get("records?language=fra", status=400).json()["error"]["param"], "language")

    def test_unknown_route_is_json_404(self):
        self.assertEqual(self.get("nothing", status=404).json()["error"]["code"], "notfound")

    def test_limit_over_max_warns(self):
        body = self.get("records?limit=9999").json()
        self.assertEqual(body["meta"]["limit"], 500)
        self.assertIn("limit may not be over 500: 500 applied.", body["warnings"]["main"])

    def test_etag_survives_curtimestamp_and_gives_304(self):
        first = self.get("records/count")
        second = self.get("records/count")
        self.assertEqual(first["ETag"], second["ETag"])
        self.assertEqual(first["Cache-Control"], "public, max-age=60")
        self.get("records/count", status=304, HTTP_IF_NONE_MATCH=first["ETag"])

    def test_trailing_slash_optional(self):
        self.assertEqual(self.get("records/count/").json()["query"]["count"], 5)


class RecordsTests(ApiTestCase):
    def test_default_sort_newest_first_and_prop(self):
        records = self.query("records?prop=title|language_qid|first_uploaded_at")["records"]
        self.assertEqual(records[0], {
            "title": "LL-Q1321 (spa)-Bob-gato.wav", "language_qid": "Q1321", "first_uploaded_at": "2026-03-06T10:00:00Z",
        })
        self.assertEqual(len(records), 5)

    def test_db_columns_only_with_prop_db(self):
        record = self.query("records?limit=1")["records"][0]
        self.assertNotIn("db_source", record)
        self.assertIn("db_source", self.query("records?limit=1&prop=db")["records"][0])
        self.assertEqual(self.get("records?prop=nope", status=400).json()["error"]["code"], "badvalue")

    def test_shared_filters(self):
        self.assertEqual(len(self.titles("records?language=Q150")), 4)
        self.assertEqual(len(self.titles("records?language=Q150|Q1321")), 5)
        self.assertEqual(len(self.titles("records?type=signed")), 0)
        self.assertEqual(len(self.titles("records?recordist=Bob")), 2)
        self.assertEqual(len(self.titles("records?recordist=Ali&recordistmatch=prefix")), 3)
        self.assertEqual(len(self.titles("records?recordist=^Ali(ce|cia)$&recordistmatch=regex")), 3)
        self.assertEqual(len(self.titles("records?locutor=Bea")), 1)
        self.assertEqual(len(self.titles("records?transcription=chat")), 1)
        self.assertEqual(len(self.titles("records?transcription=CHA&transcriptionmatch=prefix")), 2)
        self.assertEqual(len(self.titles("records?transcription=at&transcriptionmatch=contains")), 3)
        self.assertEqual(len(self.titles("records?period=2026")), 4)
        self.assertEqual(len(self.titles("records?period=202601")), 2)
        self.assertEqual(len(self.titles("records?period=20260110")), 1)
        self.assertEqual(len(self.titles("records?from=2026-03-01&to=2026-03-05")), 1)
        self.assertEqual(len(self.titles("records?to=2025-12-31T23:00:00Z")), 1)
        self.assertEqual(self.titles("records?haswarnings=1"), ["LL-Q150 (fra)-Alice-chien.wav"])
        self.assertEqual(len(self.titles("records?haswarnings=0")), 4)

    def test_continuation_walks_every_row_once(self):
        for sort in ("-first_uploaded_at", "first_uploaded_at", "title", "-title"):
            seen, url = [], f"records?limit=2&prop=title&sort={sort}"
            while True:
                body = self.get(url).json()
                seen += [row["title"] for row in body["query"]["records"]]
                if "continue" not in body:
                    break
                url = f"records?limit=2&prop=title&sort={sort}&continue={body['continue']['continue']}"
            self.assertEqual(len(seen), 5, sort)
            self.assertEqual(len(set(seen)), 5, sort)

    def test_continuation_with_null_dates(self):
        Record.objects.create(title="LL-Q150 (fra)-Zoe-nuit.wav", language_id="Q150", recordist="Zoe",
                              locutor="Zoe", transcription="nuit")
        for sort in ("-first_uploaded_at", "first_uploaded_at"):
            seen, url = [], f"records?limit=1&prop=title&sort={sort}"
            while True:
                body = self.get(url).json()
                seen += [row["title"] for row in body["query"]["records"]]
                if "continue" not in body:
                    break
                url = f"records?limit=1&prop=title&sort={sort}&continue={body['continue']['continue']}"
            self.assertEqual(len(set(seen)), 6, sort)

    def test_bad_continue(self):
        self.assertEqual(self.get("records?continue=garbage", status=400).json()["error"]["code"], "badcontinue")
        token = self.get("records?limit=1").json()["continue"]["continue"]
        self.assertEqual(self.get(f"records?sort=title&continue={token}", status=400).json()["error"]["code"], "badcontinue")

    def test_titles_lookup(self):
        query = self.query("records?titles=File:LL-Q150_(fra)-Alice-chat.wav|LL-Q150 (fra)-Bob-chaton.wav|Nope.wav&prop=title")
        self.assertEqual([row["title"] for row in query["records"]],
                         ["LL-Q150 (fra)-Alice-chat.wav", "LL-Q150 (fra)-Bob-chaton.wav"])
        self.assertEqual(query["normalized"], [{"from": "File:LL-Q150_(fra)-Alice-chat.wav", "to": "LL-Q150 (fra)-Alice-chat.wav"}])
        self.assertEqual(query["missing"], [{"title": "Nope.wav"}])

    def test_titles_ignores_filters_with_a_warning(self):
        body = self.get("records?titles=LL-Q1321 (spa)-Bob-gato.wav&language=Q150").json()
        self.assertEqual(len(body["query"]["records"]), 1)
        self.assertEqual(body["warnings"]["main"], ["Ignored with titles: language."])

    def test_count(self):
        self.assertEqual(self.query("records/count")["count"], 5)
        self.assertEqual(self.query("records/count?recordist=Alice&period=202601")["count"], 2)


class StatsTests(ApiTestCase):
    def test_timeseries_zero_filled(self):
        series = self.query("stats/timeseries?interval=month&from=2025-12-01&to=2026-04-30&metric=records|recordists")["timeseries"]
        self.assertEqual(series["buckets"][0], "2025-12-01T00:00:00Z")
        self.assertEqual(len(series["buckets"]), 5)
        self.assertEqual(series["series"], [{"records": [1, 2, 0, 2, 0], "recordists": [1, 1, 0, 1, 0]}])

    def test_timeseries_intervals(self):
        for interval, count in (("day", None), ("week", None), ("quarter", 2), ("year", 2)):
            series = self.query(f"stats/timeseries?interval={interval}&to=2026-03-31")["timeseries"]
            self.assertEqual(sum(series["series"][0]["records"]), 5, interval)
            if count:
                self.assertEqual(len(series["buckets"]), count, interval)

    def test_timeseries_groupby_top_and_other(self):
        series = self.query("stats/timeseries?interval=year&to=2026-12-31&groupby=recordist&top=1")["timeseries"]
        self.assertEqual(series["groupby"], "recordist")
        self.assertEqual(series["series"][0], {"key": "Alice", "records": [0, 2]})
        self.assertEqual(series["series"][1], {"other": True, "records": [1, 2]})
        languages = self.query("stats/timeseries?interval=year&to=2026-12-31&groupby=language")["timeseries"]
        self.assertEqual(languages["series"][0]["label"], "French")

    def test_timeseries_too_many_buckets(self):
        error = self.get("stats/timeseries?interval=day&from=1900-01-01", status=400).json()["error"]
        self.assertEqual(error["code"], "toomanybuckets")

    def test_groups(self):
        groups = self.query("stats/groups?groupby=recordist&metric=records|locutors")["groups"]
        self.assertEqual(groups[0], {"recordist": "Alice", "records": 2, "locutors": 2})
        by_language_month = self.query("stats/groups?groupby=language|month&sort=month")["groups"]
        self.assertEqual(by_language_month[0], {"language": "Q150", "month": "2025-12", "label": "French", "records": 1})
        self.assertEqual(self.get("stats/groups", status=400).json()["error"]["code"], "missingparam")
        self.assertEqual(self.get("stats/groups?groupby=title", status=400).json()["error"]["code"], "badvalue")

    def test_groups_continuation(self):
        seen, url = [], "stats/groups?groupby=locutor&limit=2"
        while True:
            body = self.get(url).json()
            seen += [row["locutor"] for row in body["query"]["groups"]]
            if "continue" not in body:
                break
            url = f"stats/groups?groupby=locutor&limit=2&continue={body['continue']['continue']}"
        self.assertEqual(sorted(seen), ["Alice", "Alicia", "Bea", "Bob"])
        token = self.get("stats/groups?groupby=locutor&limit=2").json()["continue"]["continue"]
        self.get(f"stats/groups?groupby=recordist&limit=2&continue={token}", status=400)

    def test_summary(self):
        now = timezone.now()
        Record.objects.create(title="LL-Q150 (fra)-Cleo-hier.wav", language_id="Q150", recordist="Cleo",
                              locutor="Cleo", transcription="hier", first_uploaded_at=now - timedelta(hours=2))
        Record.objects.create(title="LL-Q150 (fra)-Cleo-avant.wav", language_id="Q150", recordist="Cleo",
                              locutor="Cleo", transcription="avant", first_uploaded_at=now - timedelta(days=10))
        summary = self.query("stats/summary?language=Q150")["summary"]
        self.assertEqual((summary["records"], summary["recordists"], summary["languages"]), (6, 4, 1))
        self.assertEqual(summary["windows"]["24h"]["records"], 1)
        self.assertEqual(summary["windows"]["7d"]["previous"]["records"], 1)
        self.assertEqual(summary["windows"]["30d"]["records"], 2)


class LanguagesRecordistsStatusTests(ApiTestCase):
    def test_languages(self):
        languages = self.query("languages?prop=qid|records_count")["languages"]
        self.assertEqual(languages[0], {"qid": "Q150", "records_count": 4})
        self.assertEqual(len(self.query("languages?hasrecords=1")["languages"]), 2)
        self.assertEqual([row["qid"] for row in self.query("languages?type=signed")["languages"]], ["Q33765"])
        self.assertEqual([row["qid"] for row in self.query("languages?search=span")["languages"]], ["Q1321"])

    def test_languages_continuation(self):
        body = self.get("languages?limit=2&sort=label").json()
        rest = self.query(f"languages?limit=2&sort=label&continue={body['continue']['continue']}")
        labels = [row["label"] for row in body["query"]["languages"] + rest["languages"]]
        self.assertEqual(labels, ["French", "Nicaraguan Sign Language", "Spanish"])

    def test_language(self):
        self.assertEqual(self.query("languages/Q150")["language"]["label"], "French")
        self.assertEqual(self.get("languages/Q9", status=404).json()["error"]["code"], "nosuchlanguage")

    def test_recordist(self):
        recordist = self.query("recordists/Alice")["recordist"]
        self.assertEqual((recordist["records"], recordist["locutors"], recordist["languages"]), (2, 2, 1))
        self.assertEqual(recordist["languages_list"][0]["label"], "French")
        self.assertEqual(self.query("recordists/Bob?period=202603&language=Q1321")["recordist"]["records"], 1)
        self.assertEqual(self.get("recordists/Nobody", status=404).json()["error"]["code"], "nosuchrecordist")

    def test_status(self):
        status = self.query("status")["status"]
        self.assertEqual(status["records"], 5)
        self.assertEqual(status["languages_with_records"], 2)
        self.assertIsNone(status["last_live_event_at"])

    def test_help_lists_endpoints(self):
        query = self.query("")
        self.assertIn("/api/v1/stats/timeseries", [row["path"] for row in query["endpoints"]])
        self.assertIn("language", query["sharedfilters"])

    def test_openapi_lists_every_route(self):
        paths = self.client.get("/api/v1/openapi.json", HTTP_ACCEPT="application/json").json()["paths"]
        for path in ("/api/v1/records", "/api/v1/stats/groups", "/api/v1/languages/{qid}", "/api/v1/status"):
            self.assertTrue(any(p.rstrip("/") == path for p in paths), path)

    def test_openapi_documents_responses_and_errors(self):
        paths = self.client.get("/api/v1/openapi.json", HTTP_ACCEPT="application/json").json()["paths"]
        for path, operation in paths.items():
            get = operation["get"]
            with self.subTest(path=path):
                self.assertNotIn("Subclasses", get["description"])  # not ApiView's docstring
                self.assertLessEqual({"200", "400", "503"}, set(get["responses"]))
                body = get["responses"]["200"]["content"]["application/json"]["schema"]["properties"]
                self.assertLessEqual({"batchcomplete", "query", "meta"}, set(body))
        meta = paths["/api/v1/stats/timeseries/"]["get"]["responses"]["200"]["content"]["application/json"]
        self.assertIn("table", meta["schema"]["properties"]["meta"]["properties"])
        self.assertIn("404", paths["/api/v1/languages/{qid}/"]["get"]["responses"])

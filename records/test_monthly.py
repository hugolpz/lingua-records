"""Tests of records_monthly (records/monthly.py): its content, its upkeep and stats/timeseries on it."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from records.models import Language, Record, RecordMonth
from records.monthly import rebuild_monthly
from records.test_api import ApiTestCase, at
from records.test_live import row as live_row
from records.tests import ndjson_row


def snapshot():
    return sorted(
        (m.language_id, m.month.strftime("%Y-%m"), m.recordist, m.records) for m in RecordMonth.objects.all()
    )


class MonthlyTableTests(ApiTestCase):
    def test_rows_per_language_month_and_recordist(self):
        self.assertEqual(snapshot(), [
            ("Q1321", "2026-03", "Bob", 1),
            ("Q150", "2025-12", "Alicia", 1),
            ("Q150", "2026-01", "Alice", 2),  # two files, one row
            ("Q150", "2026-03", "Bob", 1),
        ])

    def test_rebuild_replaces_everything(self):
        Record.objects.filter(recordist="Bob").delete()
        self.assertEqual(rebuild_monthly(), 2)
        self.assertEqual([key[2] for key in snapshot()], ["Alicia", "Alice"])

    def test_files_without_a_first_upload_date_are_left_out(self):
        Record.objects.create(title="LL-Q150 (fra)-Carol-x.wav", language_id="Q150", recordist="Carol",
                              locutor="Carol", transcription="x")
        rebuild_monthly()
        self.assertNotIn("Carol", [key[2] for key in snapshot()])


class MonthlyTimeseriesTests(ApiTestCase):
    METRICS = "metric=records|recordists|languages"
    # Each query is answered from records_monthly, then from records (a filter it cannot read, with
    # no effect here, forces records): both must give the same series.
    QUERIES = [
        "",
        "&language=Q150|Q1321",
        "&language=Q150",
        "&groupby=language",
        "&groupby=recordist&top=1",
        "&recordist=Bob",
        "&recordist=Bob&recordistmatch=exact",
        "&type=spoken",
        "&type=signed",
        "&period=2026",
        "&period=202601",
        "&from=2026-01-01&to=2026-02-28",
        "&interval=quarter",
        "&interval=year",
    ]

    def timeseries(self, query):
        body = self.get(f"stats/timeseries?{self.METRICS}{query}").json()
        return body["query"]["timeseries"], body["meta"]["table"]

    def test_same_series_as_records(self):
        for query in self.QUERIES:
            with self.subTest(query=query):
                monthly, table = self.timeseries(query)
                self.assertEqual(table, "records_monthly")
                expected, table = self.timeseries(query + "&locutormatch=exact")
                self.assertEqual(table, "records")
                self.assertEqual(monthly, expected)

    def test_values(self):
        series = self.timeseries("&period=2026")[0]["series"][0]
        self.assertEqual(series["records"][:3], [2, 0, 2])
        self.assertEqual(series["recordists"][:3], [1, 0, 1])  # Alice twice in January: one recordist
        self.assertEqual(series["languages"][:3], [1, 0, 2])

    def test_records_answers_what_the_summary_cannot(self):
        for query in [
            "&interval=day",
            "&interval=week",
            "&dateon=last",
            "&from=2026-01-15",  # cuts a month
            "&to=2026-01-15",
            "&transcription=chat",
            "&locutor=Bob",
            "&iso639_3=fra",
            "&media_type=audio/wav",
            "&haswarnings=0",
            "&recordist=Ali&recordistmatch=prefix",
            "&groupby=locutor",
        ]:
            with self.subTest(query=query):
                self.assertEqual(self.timeseries(query)[1], "records")
        body = self.get("stats/timeseries?metric=locutors").json()
        self.assertEqual(body["meta"]["table"], "records")


class MonthlyUpkeepTests(TestCase):
    def setUp(self):
        Language.objects.create(qid="Q150", label="French", type="spoken", iso639_3="fra")
        Language.objects.create(qid="Q1321", label="Spanish", type="spoken", iso639_3="spa")

    def assert_in_step(self):
        """The table as kept up to date equals a fresh rebuild."""
        kept = snapshot()
        rebuild_monthly()
        self.assertEqual(kept, snapshot())

    def run_ops(self, ops):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ops.ndjson"
            path.write_text("".join(json.dumps(op) + "\n" for op in ops), encoding="utf-8")
            call_command("live_sync", "--input", str(path), stdout=StringIO(), stderr=StringIO())

    def test_import_rebuilds(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "files.ndjson"
            path.write_text(json.dumps(ndjson_row("LL-Q150 (fra)-Alice-chat.wav")) + "\n", encoding="utf-8")
            out = StringIO()
            call_command("import_dump", "--type", "files", "--file", str(path), stdout=out)
        self.assertEqual(snapshot(), [("Q150", "2026-01", "Alice", 1)])
        self.assertIn("records_monthly rebuilt: 1 rows", out.getvalue())

    def test_live_uploads(self):
        self.run_ops([
            {"op": "upsert", "row": live_row("LL-Q150 (fra)-Alice-chat.wav")},
            {"op": "upsert", "row": live_row("LL-Q150 (fra)-Alice-chien.wav")},
            {"op": "upsert", "row": live_row("LL-Q1321 (spa)-Bob-gato.wav", language_qid="Q1321", iso639_3="spa",
                                             recordist="Bob", locutor="Bob")},
        ])
        self.assertEqual(snapshot(), [("Q1321", "2026-12", "Bob", 1), ("Q150", "2026-12", "Alice", 2)])
        self.assert_in_step()

    def test_live_overwrite_keeps_the_first_month(self):
        title = "LL-Q150 (fra)-Alice-chat.wav"
        self.run_ops([{"op": "upsert", "row": live_row(title, first_uploaded_at="2026-11-30T10:00:00Z")}])
        self.run_ops([{"op": "upsert", "row": live_row(title, first_uploaded_at="2026-12-20T10:00:00Z")}])
        self.assertEqual(snapshot(), [("Q150", "2026-11", "Alice", 1)])
        self.assert_in_step()

    def test_live_move_to_another_language_and_recordist(self):
        old, new = "LL-Q150 (fra)-Alice-gato.wav", "LL-Q1321 (spa)-Bob-gato.wav"
        self.run_ops([{"op": "upsert", "row": live_row(old)}])
        self.run_ops([{"op": "move", "from": old, "to": new,
                       "row": live_row(new, language_qid="Q1321", iso639_3="spa", recordist="Bob", locutor="Bob")}])
        self.assertEqual(snapshot(), [("Q1321", "2026-12", "Bob", 1)])
        self.assert_in_step()

    def test_live_move_out_and_delete(self):
        self.run_ops([
            {"op": "upsert", "row": live_row("LL-Q150 (fra)-Alice-chat.wav")},
            {"op": "upsert", "row": live_row("LL-Q150 (fra)-Alice-chien.wav")},
            {"op": "upsert", "row": live_row("LL-Q150 (fra)-Bob-loup.wav", recordist="Bob", locutor="Bob")},
        ])
        self.run_ops([
            {"op": "move", "from": "LL-Q150 (fra)-Alice-chat.wav", "to": "Cat.wav", "row": None},
            {"op": "delete", "title": "LL-Q150 (fra)-Bob-loup.wav"},
        ])
        self.assertEqual(snapshot(), [("Q150", "2026-12", "Alice", 1)])
        self.assert_in_step()

    def test_month_is_utc(self):
        Record.objects.create(title="LL-Q150 (fra)-Alice-x.wav", language_id="Q150", recordist="Alice",
                              locutor="Alice", transcription="x", first_uploaded_at=at("2026-01-31T23:30:00"))
        rebuild_monthly()
        self.assertEqual(snapshot(), [("Q150", "2026-01", "Alice", 1)])

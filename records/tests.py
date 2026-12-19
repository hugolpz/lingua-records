import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from records.models import Language, Record

SAMPLE = {
    "Q150": {"value": "Q150", "label": "French", "type": "spoken", "iso639_1": "fr", "iso639_3": "fra", "lingualibreId": "Q21"},
    "Q33765": {"value": "Q33765", "label": "Nicaraguan Sign Language", "type": "signed", "iso639_3": "ncs"},
}


class ImportLanguagesTests(TestCase):
    def import_file(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "languages.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            call_command("import_dump", "--type", "languages", "--file", str(path), stdout=StringIO())

    def test_imports_fields(self):
        self.import_file(SAMPLE)
        french = Language.objects.get(qid="Q150")
        self.assertEqual(
            (french.label, french.type, french.iso639_3, french.iso639_1, french.lingualibre_id),
            ("French", "spoken", "fra", "fr", "Q21"),
        )
        self.assertIsNone(Language.objects.get(qid="Q33765").iso639_1)
        self.assertTrue(french.db_source.startswith("npm/@hugolpz/lingualibre@"))

    def test_upserts_on_reimport(self):
        self.import_file(SAMPLE)
        changed = {**SAMPLE, "Q150": {**SAMPLE["Q150"], "label": "Français"}}
        self.import_file(changed)
        self.assertEqual(Language.objects.count(), 2)
        self.assertEqual(Language.objects.get(qid="Q150").label, "Français")


class ApiRootTests(TestCase):
    def test_lists_counts_as_json(self):
        Language.objects.create(qid="Q150", label="French", type="spoken")
        response = self.client.get("/api/v1/", HTTP_ACCEPT="application/json")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertTrue(body["batchcomplete"])
        self.assertEqual(body["query"]["counts"], {"records": 0, "languages": 1})

    def test_refuses_writes(self):
        self.assertEqual(self.client.post("/api/v1/").status_code, 405)

    def test_openapi_schema(self):
        self.assertEqual(self.client.get("/api/v1/openapi.json").status_code, 200)

    def test_docs_page(self):
        response = self.client.get("/api/v1/docs/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "swagger")


def ndjson_row(title, **overrides):
    row = {
        "title": title,
        "page_id": abs(hash(title)) % 10**9,
        "language_qid": "Q150",
        "iso639_3": "fra",
        "recordist": "Alice",
        "locutor": "Alice",
        "transcription": title.rsplit("-", 1)[-1].rsplit(".", 1)[0],
        "qualifier": None,
        "media_type": "audio/wav",
        "parse_warnings": [],
        "last_uploader": "Alice",
        "first_uploaded_at": "2026-01-01T10:00:00Z",
        "last_uploaded_at": "2026-01-01T10:00:00Z",
        "url": "https://upload.wikimedia.org/x.wav",
        "size": 1000,
        "commons_category": "Lingua Libre pronunciation-fra",
        "db_source": "API/streamCategoryRecordings",
        "db_source_at": "2026-12-19T00:00:00Z",
    }
    return {**row, **overrides}


class ImportFilesTests(TestCase):
    def setUp(self):
        Language.objects.create(qid="Q150", label="French", type="spoken")

    def import_rows(self, rows):
        out = StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "files.ndjson"
            path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
            call_command("import_dump", "--type", "files", "--file", str(path), stdout=out)
        return out.getvalue()

    def test_imports_and_refreshes_summaries(self):
        self.import_rows([
            ndjson_row("LL-Q150 (fra)-Alice-chat.wav"),
            ndjson_row("LL-Q150 (fra)-Bob-chien.wav", recordist="Bob", locutor="Bob",
                       first_uploaded_at="2026-03-01T10:00:00Z", last_uploaded_at="2026-03-01T10:00:00Z"),
        ])
        record = Record.objects.get(title="LL-Q150 (fra)-Alice-chat.wav")
        self.assertEqual((record.language_id, record.transcription), ("Q150", "chat"))
        french = Language.objects.get(qid="Q150")
        self.assertEqual((french.records_count, french.recordists_count), (2, 2))
        self.assertEqual(french.last_uploaded_at.month, 3)
        self.assertEqual(french.commons_category, "Lingua Libre pronunciation-fra")

    def test_upsert_keeps_first_upload_date(self):
        title = "LL-Q150 (fra)-Alice-chat.wav"
        self.import_rows([ndjson_row(title)])
        self.import_rows([ndjson_row(title, size=2000, last_uploader="Carol",
                                     first_uploaded_at="2026-06-01T10:00:00Z",
                                     last_uploaded_at="2026-06-01T10:00:00Z")])
        record = Record.objects.get(title=title)
        self.assertEqual(Record.objects.count(), 1)
        self.assertEqual((record.size, record.last_uploader), (2000, "Carol"))
        self.assertEqual((record.first_uploaded_at.month, record.last_uploaded_at.month), (1, 6))

    def test_case_differences_are_distinct_titles(self):
        self.import_rows([ndjson_row("LL-Q150 (fra)-Alice-Paris.wav"),
                          ndjson_row("LL-Q150 (fra)-Alice-paris.wav")])
        self.assertEqual(Record.objects.count(), 2)

    def test_skips_invalid_rows(self):
        output = self.import_rows([
            ndjson_row("LL-Q150 (fra)-Alice-chat.wav"),
            ndjson_row("Some other file.jpg"),
            ndjson_row("LL-Q150 (fra)-Alice-x.wav", language_qid="fra"),
            ndjson_row("LL-Q150 (fra)-Alice-y.wav", recordist=""),
        ])
        self.assertEqual(Record.objects.count(), 1)
        self.assertIn("Skipped 3 rows", output)

    def test_reports_unknown_language(self):
        output = self.import_rows([ndjson_row("LL-Q999 (xxx)-Alice-chat.wav", language_qid="Q999")])
        self.assertEqual(Record.objects.count(), 1)
        self.assertIn("QIDs not in languages: Q999", output)

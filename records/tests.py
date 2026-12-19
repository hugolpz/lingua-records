import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from records.models import Language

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

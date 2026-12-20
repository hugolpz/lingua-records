"""Tests of `live_sync` on operation lines, as sync/live.mjs prints them."""

import json
import tempfile
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.test import TestCase

from records.models import Language, Record, SyncState


def row(title, **overrides):
    transcription = title.rsplit("-", 1)[-1].rsplit(".", 1)[0]
    base = {
        "title": title, "page_id": abs(hash(title)) % 10**9, "language_qid": "Q150", "iso639_3": "fra",
        "recordist": "Alice", "locutor": "Alice", "transcription": transcription, "qualifier": None,
        "media_type": "audio/wav", "parse_warnings": [], "last_uploader": "Alice",
        "first_uploaded_at": "2026-12-19T10:00:00Z", "last_uploaded_at": "2026-12-19T10:00:00Z",
        "url": "https://upload.wikimedia.org/x.wav", "size": 1000, "commons_category": None,
        "db_source": "EventStreams/recentchange", "db_source_at": "2026-12-19T10:00:05Z",
    }
    return {**base, **overrides}


class LiveSyncTests(TestCase):
    def setUp(self):
        Language.objects.create(qid="Q150", label="French", type="spoken", iso639_3="fra")

    def run_ops(self, ops):
        out, err = StringIO(), StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ops.ndjson"
            path.write_text("".join(json.dumps(op) + "\n" for op in ops), encoding="utf-8")
            call_command("live_sync", "--input", str(path), stdout=out, stderr=err)
        return out.getvalue(), err.getvalue()

    def test_upload_then_overwrite_keeps_first_upload(self):
        title = "LL-Q150 (fra)-Alice-chat.wav"
        self.run_ops([
            {"op": "upsert", "row": row(title)},
            {"op": "upsert", "row": row(title, last_uploader="Bob", last_uploaded_at="2026-12-20T08:00:00Z",
                                        first_uploaded_at="2026-12-20T08:00:00Z")},
            {"op": "position", "event_at": "2026-12-20T08:00:01Z", "id": "[{\"offset\": 1}]"},
        ])
        record = Record.objects.get(title=title)
        self.assertEqual(record.last_uploader, "Bob")
        self.assertEqual((record.first_uploaded_at.day, record.last_uploaded_at.day), (19, 20))
        self.assertEqual(Language.objects.get(qid="Q150").records_count, 1)

    def test_move_renames_in_place(self):
        self.run_ops([{"op": "upsert", "row": row("LL-Q150 (fra)-Alice-chatt.wav")}])
        original = Record.objects.get()
        new_title = "LL-Q150 (fra)-Alice-chat.wav"
        self.run_ops([{"op": "move", "from": "LL-Q150 (fra)-Alice-chatt.wav", "to": new_title,
                       "row": row(new_title, page_id=original.page_id, first_uploaded_at="2026-12-21T00:00:00Z")}])
        moved = Record.objects.get()
        self.assertEqual((moved.id, moved.title, moved.transcription), (original.id, new_title, "chat"))
        self.assertEqual(moved.first_uploaded_at, original.first_uploaded_at)
        self.assertEqual(moved.db_created_at, original.db_created_at)

    def test_move_out_of_lingua_libre_deletes(self):
        self.run_ops([{"op": "upsert", "row": row("LL-Q150 (fra)-Alice-chat.wav")}])
        self.run_ops([{"op": "move", "from": "LL-Q150 (fra)-Alice-chat.wav", "to": "Cat sound.wav", "row": None}])
        self.assertFalse(Record.objects.exists())
        self.assertEqual(Language.objects.get(qid="Q150").records_count, 0)

    def test_move_into_lingua_libre_inserts(self):
        title = "LL-Q150 (fra)-Alice-chien.wav"
        self.run_ops([{"op": "move", "from": "Dog.wav", "to": title, "row": row(title)}])
        self.assertTrue(Record.objects.filter(title=title).exists())

    def test_delete(self):
        self.run_ops([{"op": "upsert", "row": row("LL-Q150 (fra)-Alice-chat.wav")},
                      {"op": "delete", "title": "LL-Q150 (fra)-Alice-chat.wav"}])
        self.assertFalse(Record.objects.exists())
        self.assertEqual(SyncState.objects.get(name="live").counts["delete"], 1)

    def test_order_of_operations_is_kept(self):
        title = "LL-Q150 (fra)-Alice-chat.wav"
        self.run_ops([{"op": "upsert", "row": row(title)}, {"op": "delete", "title": title},
                      {"op": "upsert", "row": row(title, size=5)}])
        self.assertEqual(Record.objects.get(title=title).size, 5)

    def test_invalid_rows_are_skipped(self):
        _, err = self.run_ops([{"op": "upsert", "row": row("Not a recording.jpg")}, "garbage",
                               {"op": "upsert", "row": row("LL-Q150 (fra)-Alice-chat.wav")}])
        self.assertEqual(Record.objects.count(), 1)
        self.assertEqual(SyncState.objects.get(name="live").counts["skipped"], 1)
        self.assertIn("not a Lingua Libre title", err)

    def test_position_saved_and_shown_in_status(self):
        self.run_ops([{"op": "position", "event_at": "2026-12-19T22:00:00Z", "id": "[{\"offset\": 7}]"}])
        state = SyncState.objects.get(name="live")
        self.assertEqual(state.last_event_at.hour, 22)
        self.assertEqual(state.last_event_id, "[{\"offset\": 7}]")
        status = self.client.get("/api/v1/status", HTTP_ACCEPT="application/json").json()["query"]["status"]
        self.assertEqual(status["last_live_event_at"], "2026-12-19T22:00:00Z")
        self.assertIsNotNone(status["live_heartbeat_at"])

    def test_position_only_moves_forward(self):
        self.run_ops([{"op": "position", "event_at": "2026-12-19T22:00:00Z", "id": "a"}])
        self.run_ops([{"op": "position", "event_at": "2026-12-19T21:59:30Z", "id": "b"}])
        state = SyncState.objects.get(name="live")
        self.assertEqual((state.last_event_at.minute, state.last_event_id), (0, "a"))

    def test_log_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            ops, log = Path(tmp) / "ops.ndjson", Path(tmp) / "live.log"
            ops.write_text(json.dumps({"op": "upsert", "row": row("LL-Q150 (fra)-Alice-chat.wav")}) + "\n"
                           + json.dumps({"op": "delete", "title": "LL-Q150 (fra)-Alice-chat.wav"}) + "\n", encoding="utf-8")
            call_command("live_sync", "--input", str(ops), "--log", str(log), stdout=StringIO())
            lines = [line.split("\t") for line in log.read_text(encoding="utf-8").splitlines()]
        self.assertEqual([line[1:] for line in lines],
                         [["upsert", "LL-Q150 (fra)-Alice-chat.wav"], ["delete", "LL-Q150 (fra)-Alice-chat.wav"]])
        self.assertRegex(lines[0][0], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")


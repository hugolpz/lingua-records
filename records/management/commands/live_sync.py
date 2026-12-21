"""
manage.py live_sync [--since 2026-12-19T20:00:00Z] [--duration 600] [--input ops.ndjson] [--log tmp/live.log]

Live worker (docs/files-database.md, Sync): runs `node sync/live.mjs`, which streams
the Lingua Libre uploads, moves and deletions of Commons from EventStreams, and applies
its operations with the upsert rule (records/sync.py). After each `position` line it
commits, then saves the stream position in `sync_state` (name `live`): a restart resumes
there (EventStreams keeps about 7 days). Upserts are idempotent, so replaying a few
events twice is harmless. The Node process is restarted when it stops.

On Toolforge: `toolforge jobs run live-sync --continuous --command "…manage.py live_sync"`.
"""

import json
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from records.models import SyncState
from records.monthly import refresh_monthly
from records.summaries import refresh_language_summaries
from records.sync import Batch, delete_record, move_record

STATE_NAME = "live"
REPLAY_MARGIN = timedelta(minutes=1)  # resume a little before the saved position
MAX_REPLAY = timedelta(days=7)  # EventStreams retention
SUMMARY_INTERVAL = 60  # seconds between refreshes of the languages' summary columns and records_monthly


class Command(BaseCommand):
    help = "Apply Lingua Libre changes from Commons EventStreams continuously."

    def add_arguments(self, parser):
        parser.add_argument("--since", help="ISO time to start from (default: the saved position, else now)")
        parser.add_argument("--duration", type=float, help="Stop after this many seconds (default: run forever)")
        parser.add_argument("--input", type=Path, help="Read operations from this NDJSON file (- for stdin) instead of Node")
        parser.add_argument("--node", default=shutil.which("node") or "node", help="Node.js executable")
        parser.add_argument("--log", type=Path, help="Append one line per change: time, operation, filename (tab-separated)")

    def handle(self, *args, since, duration, input, node, log, **options):
        self.log_file = open(log, "a", encoding="utf-8", buffering=1) if log else None
        self.state, _ = SyncState.objects.get_or_create(name=STATE_NAME)
        self.state.started_at = timezone.now()
        self.state.counts = {"upsert": 0, "move": 0, "delete": 0, "skipped": 0}
        self.state.save()
        self.deadline = time.monotonic() + duration if duration else None
        self.touched = set()  # (language, month) pairs: language summaries and records_monthly
        self.last_summary = time.monotonic()

        if input:
            stream = sys.stdin if str(input) == "-" else open(input, encoding="utf-8")
            with stream:
                self.consume(stream)
            self.finish()
            return

        start = parse_datetime(since) if since else None
        if since and start is None:
            raise CommandError("--since must be an ISO 8601 time, e.g. 2026-12-19T20:00:00Z")
        failures = 0
        while not self.expired():
            if start is None:
                saved = self.state.last_event_at
                if saved and timezone.now() - saved < MAX_REPLAY:
                    start = saved - REPLAY_MARGIN
                else:
                    if saved:
                        self.stderr.write(f"Saved position {saved} is older than 7 days: run a backfill with --since")
                    start = timezone.now()
            command = [node, str(Path(settings.BASE_DIR) / "sync" / "live.mjs"), "--since", start.isoformat()]
            self.stdout.write(f"Starting the stream since {start.isoformat()}")
            process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1)
            try:
                self.consume(process.stdout)
            finally:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
            self.finish()
            if self.expired():
                break
            failures += 1
            wait = min(60, 2**failures)
            self.stderr.write(f"Node stream stopped (exit {process.returncode}); restart in {wait} s")
            time.sleep(wait)
            start = None  # resume from the saved position

    def expired(self):
        return self.deadline is not None and time.monotonic() >= self.deadline

    def consume(self, lines):
        self.batch = Batch(timezone.now(), size=500)
        for number, line in enumerate(lines, start=1):
            if not line.strip():
                continue
            try:
                op = json.loads(line)
                kind = op["op"]
            except (ValueError, KeyError, TypeError):
                self.stderr.write(f"Bad line {number}: {line[:200]}")
                continue
            if kind == "upsert":
                if self.batch.add(op.get("row") or {}):
                    self.count("upsert")
                    self.log("upsert", (op.get("row") or {}).get("title"))
                else:
                    self.count("skipped")
                    self.stderr.write(f"Skipped: {self.batch.examples[-1] if self.batch.examples else line[:200]}")
            elif kind == "move":
                self.commit()
                try:
                    self.touched |= move_record(op["from"], op.get("row"), timezone.now())
                    self.count("move")
                    self.log("move", f"{op['from']} → {op.get('to')}" + ("" if op.get("row") else " (no longer a recording: deleted)"))
                except (ValueError, KeyError, TypeError) as error:
                    self.count("skipped")
                    self.stderr.write(f"Skipped move {op.get('from')} → {op.get('to')}: {error}")
            elif kind == "delete":
                self.commit()
                self.touched |= delete_record(op["title"])
                self.count("delete")
                self.log("delete", op["title"])
            elif kind == "position":
                self.commit()
                self.save_position(op)
            if self.expired():
                break

    def log(self, kind, title):
        if self.log_file:
            self.log_file.write(f"{timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')}\t{kind}\t{title}\n")

    def count(self, kind):
        self.state.counts[kind] = self.state.counts.get(kind, 0) + 1

    def commit(self):
        """Upserts the buffered rows."""
        self.batch.flush()
        self.touched |= self.batch.keys
        self.batch.keys = set()

    def save_position(self, op):
        moment = parse_datetime(op.get("event_at") or "")
        # Only forward: after a restart the stream replays the minute before the saved position
        if moment and (self.state.last_event_at is None or moment > self.state.last_event_at):
            self.state.last_event_at = moment
            self.state.last_event_id = op.get("id") or ""
        self.state.heartbeat_at = timezone.now()
        self.state.save()
        if self.touched and time.monotonic() - self.last_summary >= SUMMARY_INTERVAL:
            self.refresh_summaries()

    def refresh_summaries(self):
        refresh_language_summaries({qid for qid, _ in self.touched})
        refresh_monthly(self.touched)
        self.touched = set()
        self.last_summary = time.monotonic()

    def finish(self):
        self.commit()
        if self.touched:
            self.refresh_summaries()
        self.state.heartbeat_at = timezone.now()
        self.state.save()
        self.stdout.write(f"Applied: {self.state.counts}")

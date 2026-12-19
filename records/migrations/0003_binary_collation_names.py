"""
Binary collation (utf8mb4_bin) on records.title, recordist, locutor and last_uploader.

The database default, utf8mb4_unicode_ci, ignores case and accents: two Commons titles
that differ only there (`…-Paris.wav`, `…-paris.wav`) would collide on the unique title
index, and the upsert would merge two files. Commons titles and usernames are
case-sensitive, so these columns compare bytes. `transcription` keeps the default, for
case-insensitive searches. MariaDB only; SQLite (tests) compares bytes already.
"""

from django.db import migrations

COLUMNS = {
    "title": "VARCHAR(255) NOT NULL",
    "recordist": "VARCHAR(255) NOT NULL",
    "locutor": "VARCHAR(255) NOT NULL",
    "last_uploader": "VARCHAR(255) NULL",
}


def alter(collation):
    def run(apps, schema_editor):
        if schema_editor.connection.vendor != "mysql":
            return
        changes = ", ".join(
            f"MODIFY {name} {definition.split(' ', 1)[0]} CHARACTER SET utf8mb4 COLLATE {collation} "
            f"{definition.split(' ', 1)[1]}"
            for name, definition in COLUMNS.items()
        )
        schema_editor.execute(f"ALTER TABLE records {changes}")

    return run


class Migration(migrations.Migration):
    atomic = False  # MariaDB cannot run DDL inside a transaction
    dependencies = [("records", "0002_transcription_prefix_index")]

    operations = [migrations.RunPython(alter("utf8mb4_bin"), alter("utf8mb4_unicode_ci"))]

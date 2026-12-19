"""
Prefix index on records.transcription (TEXT) for exact and prefix searches.
MariaDB needs a prefix length on TEXT, which Django indexes cannot express;
other databases (SQLite in tests) skip it.
"""

from django.db import migrations

INDEX = "records_transcription_prefix_idx"


def create_index(apps, schema_editor):
    if schema_editor.connection.vendor == "mysql":
        schema_editor.execute(f"CREATE INDEX {INDEX} ON records (transcription(191))")


def drop_index(apps, schema_editor):
    if schema_editor.connection.vendor == "mysql":
        schema_editor.execute(f"DROP INDEX {INDEX} ON records")


class Migration(migrations.Migration):
    atomic = False  # MariaDB cannot run DDL inside a transaction
    dependencies = [("records", "0001_initial")]

    operations = [migrations.RunPython(create_index, drop_index)]

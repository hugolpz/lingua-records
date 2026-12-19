from django.contrib import admin

from .models import Language, Record, SyncState


@admin.register(Language)
class LanguageAdmin(admin.ModelAdmin):
    list_display = ("qid", "label", "type", "iso639_3", "records_count")
    list_filter = ("type",)
    search_fields = ("qid", "label", "iso639_3")


@admin.register(Record)
class RecordAdmin(admin.ModelAdmin):
    list_display = ("title", "language", "recordist", "locutor", "first_uploaded_at")
    list_filter = ("media_type",)
    search_fields = ("title", "recordist", "locutor")
    raw_id_fields = ("language",)


@admin.register(SyncState)
class SyncStateAdmin(admin.ModelAdmin):
    list_display = ("name", "last_event_at", "heartbeat_at", "started_at", "counts")


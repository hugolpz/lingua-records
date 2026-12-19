"""API v1 routes, with or without a trailing slash (docs/files-database.md, API)."""

from django.urls import re_path

from . import views

urlpatterns = [
    re_path(r"^$", views.HelpView.as_view(), name="api-root"),
    re_path(r"^records/?$", views.RecordsView.as_view(), name="records"),
    re_path(r"^records/count/?$", views.RecordsCountView.as_view(), name="records-count"),
    re_path(r"^stats/timeseries/?$", views.TimeseriesView.as_view(), name="stats-timeseries"),
    re_path(r"^stats/groups/?$", views.GroupsView.as_view(), name="stats-groups"),
    re_path(r"^stats/summary/?$", views.SummaryView.as_view(), name="stats-summary"),
    re_path(r"^languages/?$", views.LanguagesView.as_view(), name="languages"),
    re_path(r"^languages/(?P<qid>[^/]+)/?$", views.LanguageView.as_view(), name="language"),
    re_path(r"^recordists/(?P<name>[^/]+)/?$", views.RecordistView.as_view(), name="recordist"),
    re_path(r"^status/?$", views.StatusView.as_view(), name="status"),
]

"""API v1 routes. Endpoints are listed in docs/files-database.md, section API."""

from django.urls import path

from . import views

urlpatterns = [
    path("", views.api_root, name="api-root"),
]

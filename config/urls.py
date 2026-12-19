"""URLs of lingua-records. The API lives under /api/v1/ (see docs/files-database.md)."""

from django.contrib import admin
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/openapi.json", SpectacularAPIView.as_view(), name="openapi"),
    # Every route, verb and parameter, from the OpenAPI schema (Swagger UI)
    path("api/v1/docs/", SpectacularSwaggerView.as_view(url_name="openapi"), name="docs"),
    path("api/v1/", include("records.urls")),
]

# JSON 404 under /api/
handler404 = "records.api.not_found"

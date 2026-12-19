"""API v1 views: read-only JSON in the spirit of the MediaWiki Action API."""

from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view
from rest_framework.response import Response

from .models import Language, Record


@extend_schema(responses=OpenApiTypes.OBJECT)
@api_view(["GET", "HEAD"])
def api_root(request):
    """Lists the endpoints, like MediaWiki action=help. More come with the API step."""
    return Response(
        {
            "batchcomplete": True,
            "query": {
                "endpoints": {
                    "openapi": request.build_absolute_uri("/api/v1/openapi.json"),
                    "docs": request.build_absolute_uri("/api/v1/docs/"),
                },
                "counts": {"records": Record.objects.count(), "languages": Language.objects.count()},
            },
            "meta": {"curtimestamp": timezone.now().strftime("%Y-%m-%dT%H:%M:%SZ")},
        }
    )

# MPL-2.0
"""Plugin-local URLs for revision-bound public exports."""
from django.urls import include, path

urlpatterns = [
    path("", include("fair_bioheaders_janeway.routes.urls", namespace="fhj_routes")),
]

# MPL-2.0
from django.apps import AppConfig


class FHJRoutesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "fair_bioheaders_janeway.routes"
    label = "fhj_routes"
    verbose_name = "FAIR-bioHeaders Janeway Routes (#15 bounded slice)"

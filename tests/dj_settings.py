# MPL-2.0
"""Minimal Django settings for bounded #15 route integration tests."""
import os
import tempfile

SECRET_KEY = "test-secret-not-for-production"
INSTALLED_APPS = [
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.sessions",
    "fair_bioheaders_janeway.routes.apps.FHJRoutesConfig",
]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
MIGRATION_MODULES = {}
FHJ_ENABLE_FORM_ROUTE = False
FHJ_ENABLE_REFERENCE_ROUTE = False
FHJ_ENABLE_HYBRID_ROUTE = False
# Host-owned attachment root for the tests. The plugin never accepts a path.
FHJ_ATTACHMENT_ROOT = os.environ.get(
    "FHJ_TEST_ATTACHMENT_ROOT", tempfile.mkdtemp(prefix="fhj-dj-attachments-")
)

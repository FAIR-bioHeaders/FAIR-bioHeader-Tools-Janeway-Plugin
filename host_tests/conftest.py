"""Explicitly-invoked Janeway host suite. NOT shared with normal lanes."""
def pytest_configure(config):
    import os
    import pytest
    if os.environ.get("JANEWAY_HOST_TEST") != "1":
        raise pytest.UsageError("Use JANEWAY_HOST_TEST=1 with a seeded Janeway sandbox")
    from utils import load_janeway_settings
    load_janeway_settings()
    import django
    django.setup()

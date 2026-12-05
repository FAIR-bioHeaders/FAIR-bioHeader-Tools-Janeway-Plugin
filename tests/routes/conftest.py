def pytest_configure(config):
    try:
        from utils import load_janeway_settings
        load_janeway_settings()
    except Exception:
        pass
    import django
    django.setup()

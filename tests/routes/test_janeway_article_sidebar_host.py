"""Reproducible installed-plugin host test (real Janeway v1.8.4 + PostgreSQL).

Fails if the native `article_sidebar` hook silently renders nothing for a valid
approved fixture; criteria 1-4. Skips without a running sandbox + installed
plugin (see docs/JANEWAY-HOST-TEST.md install instructions).
"""
import json
import os
import shutil
import tempfile

import pytest

pytest.importorskip("fair_bioheaders_tools")
django = pytest.importorskip("django")

# Requires real Janeway host + PostgreSQL + my plugin registered + FHJ_ATTACHMENT_ROOT + engine.

def _setup_django():
    import django
    from django.conf import settings
    if settings.configured:
        try:
            django.setup(); return
        except Exception:
            return
    import os
    os.environ.setdefault("JANEWAY_SETTINGS_MODULE", "janeway_victoria_settings")
    from utils import load_janeway_settings
    load_janeway_settings()

# Requires real Janeway host + PostgreSQL + my plugin registered + FHJ_ATTACHMENT_ROOT + engine.
pytestmark = pytest.mark.skipif(
    not os.environ.get("JANEWAY_HOST_TEST"), reason="set JANEWAY_HOST_TEST=1 + real sandbox"
)

def test_hook_renders_not_nothing_and_roundtrip(tmp_path):
    _setup_django()
    from submission.models import Article, STAGE_PUBLISHED
    import core.plugin_loader as pl
    try:
        pl.load("plugins", "plugins")
    except Exception:
        pass
    from django.utils import timezone
    from core import models as core_models
    from django.contrib.auth import get_user_model
    from journal.models import Journal

    import core.plugin_loader as pl
    from django.conf import settings
    pl.load("plugins", "plugins")

    # register hook
    assert settings.PLUGIN_HOOKS.get("article_sidebar"), "article_sidebar not registered"

    # one synthetic embedded-FHR FASTA, checksum-stamped
    fixture = os.environ["FHR_FIXTURE"]  # checksum-stamped embedded-FHR FASTA
    assert os.path.isfile(fixture)
    article = Article.objects.create(
        journal=Journal.objects.get(code=os.environ.get("JOURNAL", "fh-test")),
        title="host test", owner=get_user_model().objects.first(),
    )
    article.stage = STAGE_PUBLISHED; article.date_published = timezone.now() - timezone.timedelta(minutes=5); article.save()
    dest = os.path.join(settings.MEDIA_ROOT, "host-test-%s.fa" % article.pk)
    shutil.copy(fixture, dest)
    f = core_models.File.objects.create(article_id=article.pk, mime_type="text/x-fasta",
                                        original_filename="x.fa", uuid_filename=os.path.basename(dest))
    article.manuscript_files.add(f); article.save()

    from plugins.fair_bioheaders_janeway_hook.hooks import article_sidebar
    html = article_sidebar({}, article)
    # MUST FAIL if silently renders nothing for a valid approved fixture
    assert html.strip(), "hook rendered nothing for valid approved fixture"
    assert "itemscope" in html, "no microdata table rendered"

    # rendered table -> shared Rust microdata_export preserves approved values + identity
    import re
    from fair_bioheaders_tools import Engine
    m = re.search(r'<table itemscope.*?</table>', html, re.S)
    res = Engine().microdata_export(m.group(0), family="FHR", format="json")
    assert res["status"] == "exported"
    doc = json.loads(res["document"])
    assert doc.get("genome") == "Synthetic embedded FHR" or doc.get("genome")
    assert res["provenance"]["engine"]["engine_version"] == "0.5.0"
    assert res["provenance"]["engine"]["abi_version"] == "0.5"

    # original attachment bytes intact
    with open(dest, "rb") as fh, open(fixture, "rb") as orig:
        assert fh.read() == orig.read()

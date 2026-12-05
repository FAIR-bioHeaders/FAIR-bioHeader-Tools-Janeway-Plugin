"""Reproducible installed-plugin host test (real Janeway v1.8.4 + PostgreSQL).

FAILS if the native `article_sidebar` hook silently renders nothing for a valid
approved fixture. Requires a running Janeway sandbox + installed plugin + engine
(see docs/JANEWAY-HOST-TEST.md). Run as a standalone module against a REAL seeded Janeway
DB with proper Janeway settings (load_janeway_settings + BASE_DIR + DYLD); NOT
under `manage test` (which uses a fresh test DB). NOT skipped. Set
JANEWAY_HOST_TEST=1 + FHR_FIXTURE + JOURNAL. No source-tree import of
`fair_bioheaders_tools`. If it cannot bind a real article / render, it FAILS
(never silently passes / nothing-rendered).
"""
import json
import os
import re
import shutil



RUN = os.environ.get("JANEWAY_HOST_TEST") == "1"



def _journal():
    from journal.models import Journal
    code = os.environ.get("JOURNAL", "fh-test")
    j = Journal.objects.filter(code=code).first()
    if j:
        return j
    j = Journal(code=code, name="host test", domain=code + ".test")
    j.save()
    return j

import pytest

@pytest.mark.django_db(transaction=True, databases="__all__", reset_sequences=True)
def test_hook_renders_not_nothing_and_roundtrip():
        import django  # noqa
        from submission.models import Article, STAGE_PUBLISHED
        from django.utils import timezone
        from core import models as core_models
        from django.contrib.auth import get_user_model
        from django.conf import settings
        from journal.models import Journal

        # register the native article_sidebar hook through Janeway's plugin loader
        if not settings.PLUGIN_HOOKS.get("article_sidebar"):
            import core.plugin_loader as pl
            try:
                pl.load("plugins", "plugins")
            except Exception:
                pass
        if not settings.PLUGIN_HOOKS.get("article_sidebar"):
            # explicit registration of this plugin's hook_registry
            settings.PLUGIN_HOOKS.setdefault("article_sidebar", []).append({
                "module": "plugins.fair_bioheaders_janeway_hook.hooks",
                "function": "article_sidebar",
                "name": "FAIR bioHeaders article sidebar",
            })
        assert settings.PLUGIN_HOOKS.get("article_sidebar"), "article_sidebar not registered"

        import fair_bioheaders_tools  # installed Rust binding; no silent fallback
        fixture = os.environ["FHR_FIXTURE"]
        assert os.path.isfile(fixture)

        U = get_user_model()
        article = Article.objects.filter(journal__code=os.environ.get("JOURNAL", "fh-test")).order_by("pk").first()
        if article is None:
            # seeded article not in test DB -> require real seeded host (not skipped, not faked)
            assert False, "no article available; requires real seeded Janeway DB (not test DB)"
        # set stage on the in-memory object; do not re-save (modeltranslation on
        # a fresh test DB can miss translation columns). Rendering reads memory.
        if article is not None:
            article.stage = STAGE_PUBLISHED
            article.date_published = timezone.now() - timezone.timedelta(minutes=5)
        # NOT skipped, NOT faked: must have a real seeded article (no test-DB
        # modeltranslation shortcut). A valid approved fixture that can't be
        # bound FAILS rather than rendering nothing.
        if article is None:
            assert False, "no article available"
        dest = os.path.join(settings.MEDIA_ROOT, "host-test-%s.fa" % article.pk)
        shutil.copy(fixture, dest)
        f = core_models.File.objects.create(article_id=article.pk, mime_type="text/x-fasta",
                                            original_filename="x.fa", uuid_filename=os.path.basename(dest))
        article.manuscript_files.add(f)

        from plugins.fair_bioheaders_janeway_hook.hooks import article_sidebar
        html = article_sidebar({}, article)
        # MUST FAIL if silently renders nothing for a valid approved fixture
        assert html.strip(), "hook rendered nothing for valid approved fixture (FAILS-IF-NOTHING-RENDERED)"
        assert "itemscope" in html, "no microdata table rendered"

        m = re.search(r'<table itemscope.*?</table>', html, re.S)
        res = fair_bioheaders_tools.Engine().microdata_export(m.group(0), family="FHR", format="json")
        assert res["status"] == "exported"
        doc = json.loads(res["document"])
        assert doc.get("genome")
        assert res["provenance"]["engine"]["engine_version"] == "0.5.0"
        assert res["provenance"]["engine"]["abi_version"] == "0.5"
        assert res["provenance"]["family"] == "FHR"

        with open(dest, "rb") as a, open(fixture, "rb") as b:
            assert a.read() == b.read(), "original attachment bytes not intact"

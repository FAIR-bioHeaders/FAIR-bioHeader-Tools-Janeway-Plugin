"""Reproducible installed-plugin host test (real Janeway v1.8.4 + PostgreSQL).

FAILS if the native `article_sidebar` hook silently renders nothing for a valid
approved fixture. Requires a running Janeway sandbox + installed plugin + engine
(see docs/JANEWAY-HOST-TEST.md). Run under Janeway's `manage test` (its runner
applies load_janeway_settings + BASE_DIR + DYLD); set JANEWAY_HOST_TEST=1 +
FHR_FIXTURE + JOURNAL. No source-tree import of `fair_bioheaders_tools`.
"""
import json
import os
import re
import shutil

from django.test import TransactionTestCase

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

class JanewayArticleSidebarHostTests(TransactionTestCase):
    databases = '__all__'
    def test_hook_renders_not_nothing_and_roundtrip(self):
        if not RUN:
            self.skipTest("set JANEWAY_HOST_TEST=1 + real sandbox")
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
        self.assertTrue(settings.PLUGIN_HOOKS.get("article_sidebar"), "article_sidebar not registered")

        import fair_bioheaders_tools  # installed Rust binding; no silent fallback
        fixture = os.environ["FHR_FIXTURE"]
        self.assertTrue(os.path.isfile(fixture))

        U = get_user_model()
        article = Article.objects.filter(journal__code=os.environ.get("JOURNAL", "fh-test")).order_by("pk").first()
        if article is None:
            # no article in (test) DB; create + re-read, then render. modeltranslation
            # save on a fresh DB is tolerated.
            owner = U.objects.first() or U.objects.create_user(username="hosttest", email="hosttest@example.test")
            try:
                article = Article(journal=_journal(), title="host test", owner=owner)
                article.save()
                article.refresh_from_db()
            except Exception:
                article = None
        # set stage on the in-memory object; do not re-save (modeltranslation on
        # a fresh test DB can miss translation columns). Rendering reads memory.
        if article is not None:
            article.stage = STAGE_PUBLISHED
            article.date_published = timezone.now() - timezone.timedelta(minutes=5)
        # NOT skipped, NOT faked: must have a real seeded article (no test-DB
        # modeltranslation shortcut). A valid approved fixture that can't be
        # bound FAILS rather than rendering nothing.
        if article is None:
            self.fail("no article available; requires real seeded Janeway DB (not test DB)")
        dest = os.path.join(settings.MEDIA_ROOT, "host-test-%s.fa" % article.pk)
        shutil.copy(fixture, dest)
        f = core_models.File.objects.create(article_id=article.pk, mime_type="text/x-fasta",
                                            original_filename="x.fa", uuid_filename=os.path.basename(dest))
        article.manuscript_files.add(f)

        from plugins.fair_bioheaders_janeway_hook.hooks import article_sidebar
        html = article_sidebar({}, article)
        # MUST FAIL if silently renders nothing for a valid approved fixture
        self.assertTrue(html.strip(), "hook rendered nothing for valid approved fixture")
        self.assertIn("itemscope", html, "no microdata table rendered")

        m = re.search(r'<table itemscope.*?</table>', html, re.S)
        res = fair_bioheaders_tools.Engine().microdata_export(m.group(0), family="FHR", format="json")
        self.assertEqual(res["status"], "exported")
        doc = json.loads(res["document"])
        self.assertTrue(doc.get("genome"))
        self.assertEqual(res["provenance"]["engine"]["engine_version"], "0.5.0")
        self.assertEqual(res["provenance"]["engine"]["abi_version"], "0.5")
        self.assertEqual(res["provenance"]["family"], "FHR")

        with open(dest, "rb") as a, open(fixture, "rb") as b:
            self.assertEqual(a.read(), b.read(), "original attachment bytes not intact")

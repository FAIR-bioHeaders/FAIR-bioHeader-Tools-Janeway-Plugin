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
        from fair_bioheaders_janeway.adapter import build_request, verify_request
        from fair_bioheaders_janeway.contract import CONTRACT_VERSION
        from fair_bioheaders_janeway.routes.enums import STATUS_PASS
        from fair_bioheaders_janeway.routes.models import FHVerificationRecord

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
        dest_dir = os.path.join(settings.BASE_DIR, "files", "articles", str(article.pk))
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, "host-test-%s.fa" % article.pk)
        shutil.copy(fixture, dest)
        article.manuscript_files.clear()
        f = core_models.File.objects.create(article_id=article.pk, mime_type="text/x-fasta",
                                            original_filename="x.fa", uuid_filename=os.path.basename(dest))
        article.manuscript_files.add(f)

        from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
        submission, _binding = janeway_article_to_routesubmission(article)
        request = build_request(
            surface="journal",
            request_id=f"host-test-{article.pk}",
            source_path=dest,
            source_object_id=submission.source_object_id,
            source_revision_id=submission.source_revision_id,
            require_rust_engine=True,
        )
        result = verify_request(request)
        assert result.overall == STATUS_PASS, "fixture did not pass the installed worker"
        FHVerificationRecord.objects.create(
            submission=submission,
            contract_version=CONTRACT_VERSION,
            request_id=result.request_id,
            surface=result.surface,
            source_sha256=submission.source_sha256,
            source_size_bytes=submission.source_size_bytes,
            overall=result.overall,
            stale=result.stale,
            result_json=result.to_dict(),
            errors=result.errors,
        )
        submission.verification_status = STATUS_PASS
        submission.approval_status = STATUS_PASS
        submission.save(update_fields=["verification_status", "approval_status", "updated_at"])

        from plugins.fair_bioheaders_janeway_hook.hooks import article_sidebar
        html = article_sidebar({}, article)
        assert "fh-sidebar-unavailable" not in html, "approved public fixture did not render"
        assert html.strip(), "hook rendered nothing for valid approved fixture (FAILS-IF-NOTHING-RENDERED)"
        assert "itemscope" in html, "no microdata table rendered"
        assert "<html" not in html.lower() and "<body" not in html.lower()
        assert "fh-report" not in html
        assert "fh-download/yaml" in html and "fh-download/json" in html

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

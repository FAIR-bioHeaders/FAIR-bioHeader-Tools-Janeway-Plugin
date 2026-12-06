"""Exercise a seeded Janeway article through the installed plugin and host URLconf."""
import json
import os
from html.parser import HTMLParser
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit



class SidebarLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []

    def handle_starttag(self, tag, attrs):
        url = dict(attrs).get("href", "")
        if tag == "a" and "/fh-download/" in url:
            self.urls.append(url)


def test_hook_renders_not_nothing_and_roundtrip(tmp_path):
    from django.conf import settings
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from django.test import Client, override_settings
    from django.utils import timezone
    from core import models as core_models
    from core import plugin_loader
    from submission.models import Article, STAGE_PUBLISHED
    from fair_bioheaders_janeway.adapter import build_request, janeway_article_to_routesubmission, verify_request
    from fair_bioheaders_janeway.routes.models import RouteSubmission, FHVerificationRecord

    plugin_loader.load()
    assert any(
        hook.get("module") == "plugins.fair_bioheaders_janeway_hook.hooks"
        for hook in settings.PLUGIN_HOOKS.get("article_sidebar", [])
    )
    fixture = Path(os.environ["FHR_FIXTURE"]).read_bytes()
    journal = os.environ.get("JOURNAL", "fh-test")
    with transaction.atomic(), override_settings(FHJ_ATTACHMENT_ROOT=str(tmp_path)):
        article = Article.objects.filter(journal__code=journal).order_by("pk").first()
        assert article, "a seeded fixture article is required"
        editor = get_user_model().objects.get_by_natural_key(os.environ["JANEWAY_TEST_EDITOR"])
        assert editor != article.owner and not article.author_accounts.filter(pk=editor.pk).exists()
        article.stage = STAGE_PUBLISHED
        article.date_published = timezone.now() - timezone.timedelta(minutes=5)
        article.save(update_fields=["stage", "date_published"])
        directory = Path(settings.BASE_DIR, "files", "articles", str(article.pk))
        directory.mkdir(exist_ok=True, parents=True)
        with NamedTemporaryFile(dir=directory, suffix=".fa") as carrier:
            carrier.write(fixture)
            carrier.flush()
            source = core_models.File.objects.create(
                article_id=article.pk, mime_type="text/x-fasta", original_filename="fixture.fa",
                uuid_filename=Path(carrier.name).name,
            )
            article.manuscript_files.set([source])
            captured, _ = janeway_article_to_routesubmission(article)
            result = verify_request(build_request(
                surface="journal", request_id=f"host-{captured.pk}", source_path=carrier.name,
                source_object_id=captured.source_object_id, source_revision_id=captured.source_revision_id,
                require_rust_engine=True,
            ))
            assert result.overall == "pass"
            verified, _ = janeway_article_to_routesubmission(
                article, verification_result=result, expected_host_revision=captured.host_revision_id,
            )
            url = urlsplit(article.url)
            client = Client(HTTP_HOST=url.netloc)
            client.force_login(editor)
            from django.urls import reverse
            approve_url = article.journal.site_url(path=reverse(
                "fhj_routes:fh_approve", args=[article.pk],
            ))
            approval = client.post(urlsplit(approve_url).path)
            print("APPROVAL_CONTENT", approval.content)
            assert approval.status_code == 200
            assert approval.json()["revision"] == verified.host_revision_id

            def counts():
                return (RouteSubmission.objects.count(), FHVerificationRecord.objects.count(),
                        sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*")))

            before = counts()
            for _ in range(2):
                response = client.get(url.path)
                assert response.status_code == 200
                html = response.content.decode()
                assert "fh-metadata" in html and "itemscope" in html
                links = SidebarLinks()
                links.feed(html)
                href, = {link for link in links.urls if "/fh-download/json/" in link}
                assert verified.host_revision_id in href
                download = client.get(href)
                assert download.status_code == 200
                assert json.loads(download.content)["genome"]
                assert counts() == before
            assert Path(carrier.name).read_bytes() == fixture
        transaction.set_rollback(True)

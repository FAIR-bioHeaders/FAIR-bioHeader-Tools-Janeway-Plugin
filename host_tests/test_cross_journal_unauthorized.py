"""Cross-journal privileged editor + unauthorized user denied; stored counts unchanged."""
def test_cross_journal_and_unauthorized_denied(tmp_path):
    from django.contrib.auth import get_user_model
    from django.db import transaction
    from django.test import Client, override_settings
    from django.urls import reverse
    from urllib.parse import urlsplit
    from journal.models import Journal
    from submission.models import Article, STAGE_PUBLISHED
    from django.utils import timezone
    from django.contrib.auth.models import Permission
    from fair_bioheaders_janeway.routes.models import RouteSubmission, FHVerificationRecord

    journal = Journal.objects.filter(code="fh-test").first()
    assert journal
    article = Article.objects.filter(journal=journal).order_by("pk").first()
    assert article
    article.stage = STAGE_PUBLISHED
    article.date_published = timezone.now() - timezone.timedelta(minutes=5)
    article.save(update_fields=["stage", "date_published"])
    other, _ = Journal.objects.get_or_create(code="other", defaults={"name": "Other", "domain": "other.test"})

    User = get_user_model()
    editor_other = User.objects.filter(email="editor-other@example.test").first() or User.objects.create_user(username="editor-other", email="editor-other@example.test")
    perm = Permission.objects.get(content_type__app_label="fhj_routes", codename="fhj_manage_verification")
    editor_other.user_permissions.add(perm)
    no_perm = User.objects.filter(email="nobody@example.test").first() or User.objects.create_user(username="nobody", email="nobody@example.test")

    def counts():
        return RouteSubmission.objects.count(), FHVerificationRecord.objects.count()

    approve_rev = reverse("fhj_routes:fh_approve", args=[article.pk])
    download_rev = reverse("fhj_routes:fh_download", args=[article.pk, "header", "x"])

    with transaction.atomic(), override_settings(FHJ_ATTACHMENT_ROOT=str(tmp_path)):
        before = counts()
        # privileged editor on OTHER journal route cannot act on fh-test article
        client = Client(HTTP_HOST=other.domain or "other.test"); client.force_login(editor_other)
        assert client.post(urlsplit(other.site_url(path=approve_rev)).path).status_code in (400, 403, 404)
        assert client.get(urlsplit(other.site_url(path=download_rev)).path).status_code in (400, 403, 404)
        assert counts() == before
        # privileged editor on fh-test is article-scoped (not tested here); no-perm user denied on fh-test
        client = Client(); client.force_login(no_perm)
        assert client.post(urlsplit(journal.site_url(path=approve_rev)).path).status_code in (400, 403, 404)
        assert client.get(urlsplit(journal.site_url(path=download_rev)).path).status_code in (400, 403, 404)
        assert counts() == before
        transaction.set_rollback(True)

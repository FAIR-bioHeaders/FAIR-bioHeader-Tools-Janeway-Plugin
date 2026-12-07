"""Exercise native route denials through the seeded Janeway middleware."""
import os
from urllib.parse import urlsplit
from uuid import uuid4


def test_cross_journal_and_unauthorized_denied():
    from django.contrib.auth import get_user_model
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType
    from django.db import transaction
    from django.test import Client
    from django.urls import reverse
    from journal.models import Journal
    from submission.models import Article

    from fair_bioheaders_janeway.routes.models import FHVerificationRecord, RouteSubmission
    from fair_bioheaders_janeway.routes.permissions import (
        PERM_MANAGE_VERIFICATION,
        PERM_VIEW_EVIDENCE,
    )

    journal = Journal.objects.get(code=os.environ.get("JOURNAL", "fh-test"))
    article = Article.objects.filter(journal=journal).order_by("pk").first()
    assert article, "a seeded fixture article is required"
    key = uuid4().hex[:12]
    user_model = get_user_model()

    with transaction.atomic():
        other = Journal.objects.create(code=f"fh-{key}", name="Other fixture journal")
        editor = user_model.objects.create_user(email=f"editor-{key}@example.test")
        denied = user_model.objects.create_user(email=f"denied-{key}@example.test")
        for codename in (PERM_MANAGE_VERIFICATION, PERM_VIEW_EVIDENCE):
            permission, _ = Permission.objects.get_or_create(
                content_type=ContentType.objects.get_for_model(RouteSubmission),
                codename=codename,
                defaults={"name": codename},
            )
            editor.user_permissions.add(permission)

        def snapshot():
            return list(RouteSubmission.objects.order_by("pk").values()), FHVerificationRecord.objects.count()

        before = snapshot()
        routes = (
            ("post", "fhj_routes:fh_approve", [article.pk], b"not an authorized editor"),
            ("post", "fhj_routes:fh_invalidate", [article.pk], b"not an authorized editor"),
            ("get", "fhj_routes:fh_download", [article.pk, "header", "fixture"], b"unauthorized"),
        )
        # Resolve all URLs before middleware changes Django's script prefix.
        requests = []
        for method, name, args, denial in routes:
            path = reverse(name, args=args)
            requests.append((method, urlsplit(other.site_url(path=path)),
                             urlsplit(journal.site_url(path=path)), denial))

        wrong_journal = Client(HTTP_HOST=requests[0][1].netloc)
        wrong_journal.force_login(editor)
        unprivileged = Client(HTTP_HOST=requests[0][2].netloc)
        unprivileged.force_login(denied)
        for method, cross_url, same_url, denial in requests:
            assert getattr(wrong_journal, method)(cross_url.path).status_code == 404
            response = getattr(unprivileged, method)(same_url.path)
            assert response.status_code == 403
            assert response.content == denial
        assert snapshot() == before
        transaction.set_rollback(True)

# MPL-2.0
"""Bounded local demo views for article workflow rendering.

Not a production Janeway integration. No Q3b/production claim.
"""

from __future__ import annotations

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden
from django.views.decorators.http import require_GET

from .article import ArticleRenderError, build_download_artifact, render_article_html
from .models import RouteSubmission
from .permissions import PERM_VIEW_EVIDENCE
from .source import SourceUnavailable, source_snapshot


@require_GET
def article_demo(request, submission_id: int):
    if not getattr(settings, "FHJ_ENABLE_ARTICLE_DEMO", False):
        raise Http404("article demo disabled")
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not user.has_perm(PERM_VIEW_EVIDENCE):
        return HttpResponseForbidden("Evidence access required")
    try:
        submission = RouteSubmission.objects.get(pk=submission_id)
    except RouteSubmission.DoesNotExist as exc:
        raise Http404("submission not found") from exc
    # Host integration must implement object-scoped evidence authorization.
    if not user.has_perm(PERM_VIEW_EVIDENCE, submission):
        raise Http404("submission not found")

    fmt = request.GET.get("download")
    if fmt == "source":
        try:
            source = source_snapshot(submission)
        except SourceUnavailable:
            return HttpResponse("Selected source revision unavailable", status=409)
        return FileResponse(
            source,
            as_attachment=True,
            filename=f"submission-{submission.pk}-source.bin",
            content_type="application/octet-stream",
        )
    if fmt:
        try:
            art = build_download_artifact(submission, fmt)
        except ArticleRenderError as exc:
            return HttpResponse(
                str(exc), status=400, content_type="text/plain; charset=utf-8"
            )
        resp = HttpResponse(art.content, content_type=art.media_type)
        resp["Content-Disposition"] = f'attachment; filename="{art.filename}"'
        return resp

    try:
        html = render_article_html(submission)
    except ArticleRenderError as exc:
        return HttpResponse(
            str(exc), status=400, content_type="text/plain; charset=utf-8"
        )
    return HttpResponse(html, content_type="text/html; charset=utf-8")

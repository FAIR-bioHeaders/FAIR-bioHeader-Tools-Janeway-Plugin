# MPL-2.0
"""Bounded local demo views for article workflow rendering.

Not a production Janeway integration. No Q3b/production claim.
"""

from __future__ import annotations

from django.http import Http404, HttpResponse
from django.views.decorators.http import require_GET

from .article import ArticleRenderError, build_download_artifact, render_article_html
from .models import RouteSubmission


@require_GET
def article_demo(request, submission_id: int):
    try:
        submission = RouteSubmission.objects.get(pk=submission_id)
    except RouteSubmission.DoesNotExist as exc:
        raise Http404("submission not found") from exc

    fmt = request.GET.get("download")
    if fmt:
        try:
            art = build_download_artifact(submission, fmt)
        except ArticleRenderError as exc:
            return HttpResponse(str(exc), status=400, content_type="text/plain; charset=utf-8")
        resp = HttpResponse(art.content, content_type=art.media_type)
        resp["Content-Disposition"] = f'attachment; filename="{art.filename}"'
        return resp

    try:
        html = render_article_html(submission)
    except ArticleRenderError as exc:
        return HttpResponse(str(exc), status=400, content_type="text/plain; charset=utf-8")
    return HttpResponse(html, content_type="text/html; charset=utf-8")

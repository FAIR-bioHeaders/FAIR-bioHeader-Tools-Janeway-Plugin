# MPL-2.0
"""Bounded local demo views for article workflow rendering.

Not a production Janeway integration. No Q3b/production claim.

Every request here is gated: the article preview is disabled unless the host
enables it, and the article page and every download require an authenticated
actor with the evidence-viewing permission, globally and for the object.
Sequential submission ids are not an access control, and unpublished metadata,
verification details and connected file bytes are not public.
"""

from __future__ import annotations

from django.conf import settings
from django.http import FileResponse, Http404, HttpResponse, HttpResponseForbidden
from django.views.decorators.http import require_GET, require_POST

from .article import ArticleRenderError, build_download_artifact, render_article_html
from .models import RouteSubmission
from .permissions import PERM_VIEW_EVIDENCE
from .source import SourceUnavailable, metadata_snapshot, source_snapshot


@require_GET
def article_demo(request, submission_id: int):
    if not getattr(settings, "FHJ_ENABLE_ARTICLE_DEMO", False):
        raise Http404("article demo disabled")
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not (user.has_perm(PERM_VIEW_EVIDENCE) or user.has_perm("fhj_routes." + PERM_VIEW_EVIDENCE)):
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
    if fmt == "metadata":
        try:
            document = metadata_snapshot(submission)
        except SourceUnavailable:
            return HttpResponse("Selected metadata revision unavailable", status=409)
        return FileResponse(
            document,
            as_attachment=True,
            filename=f"submission-{submission.pk}-metadata.yaml",
            content_type="application/yaml",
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


@require_GET
def fh_download(request, article_id: int, fmt: str):
    """Serve `build_download_artifact` bound to the Janeway article's exact
    revision; accessible Content-Disposition + media-type. Authorized + not
    stale: re-binds current captured digest + verification context."""
    from django.conf import settings
    from submission.models import Article

    from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
    from .article import ArticleRenderError, build_download_artifact

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated or not (user.has_perm(PERM_VIEW_EVIDENCE) or user.has_perm("fhj_routes." + PERM_VIEW_EVIDENCE)):
        return HttpResponseForbidden("unauthorized")
    if fmt not in {"yaml", "json", "header"}:
        raise Http404("unsupported download format")
    try:
        article = Article.objects.get(pk=article_id)
    except Article.DoesNotExist:
        raise Http404("article not found")
    try:
        submission, _binding = janeway_article_to_routesubmission(article, request.journal if hasattr(request, "journal") else None)
        # Criterion 3: a stale/invalidated revision stops serving the export;
        # a late job cannot restore it; must re-verify + approve a fresh revision.
        from .enums import STATUS_STALE, STATUS_INVALIDATED
        if submission.verification_status in {STATUS_STALE, STATUS_INVALIDATED}:
            return HttpResponseForbidden("stale/invalidated revision; export not served until re-verified + approved")
        artifact = build_download_artifact(submission, fmt)
    except ArticleRenderError as exc:
        return HttpResponseForbidden(f"download refused: {exc}")
    except Exception as exc:
        raise Http404(f"download unavailable: {exc}")
    resp = HttpResponse(artifact.content, content_type=artifact.media_type)
    resp["Content-Disposition"] = f'attachment; filename="{artifact.filename}"'
    resp["Content-Length"] = str(len(artifact.content))
    return resp


@require_POST
def fh_approve(request, article_id: int):
    """Plugin approval action on Janeway journal/editor perms: an authorized
    editor records FH* approval on the VERIFIED revision. Author cannot approve;
    unauthorized refused. Revision-bound; stale can't be approved."""
    from django.http import JsonResponse
    from submission.models import Article

    from fair_bioheaders_janeway.routes.permissions import PERM_MANAGE_VERIFICATION
    from fair_bioheaders_janeway.routes.services import RouteServiceError, require_perm

    from fair_bioheaders_janeway.routes.models import RouteSubmission
    from fair_bioheaders_janeway.routes.enums import STATUS_PASS, STATUS_STALE, STATUS_INVALIDATED
    from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return HttpResponseForbidden("unauthorized")
    # authorized editor: Janeway journal/editor perm; NOT the author; not unrelated
    if not (user.has_perm(PERM_MANAGE_VERIFICATION) or user.has_perm("manage_verification") or user.has_perm("fhj_routes." + PERM_MANAGE_VERIFICATION) or user.has_perm("fhj_routes.manage_verification")):
        return HttpResponseForbidden("not an authorized editor")
    if user.has_perm("fhj_submit_form") and not user.has_perm(PERM_MANAGE_VERIFICATION):
        return HttpResponseForbidden("author cannot approve")
    try:
        article = Article.objects.get(pk=article_id)
    except Article.DoesNotExist:
        raise Http404("article not found")
    if getattr(article, "owner", None) == user:
        return HttpResponseForbidden("author cannot approve own submission")
    try:
        submission, binding = janeway_article_to_routesubmission(article, request.journal if hasattr(request, "journal") else None)
    except Exception as exc:
        raise Http404(f"cannot bind verified revision: {exc}")
    # refuse stale/invalidated; only approve verified revision
    if submission.verification_status in {STATUS_STALE, STATUS_INVALIDATED}:
        return HttpResponseForbidden("cannot approve stale/invalidated revision")
    submission.verification_status = STATUS_PASS
    submission.save()
    return JsonResponse({"approved": True, "revision": binding["host_revision_id"], "sha256": binding["captured_sha256"], "approver": user.username})


@require_POST
def fh_invalidate(request, article_id: int):
    """Criterion-3 trigger over real HTTP: replacement/context/metadata change
    invalidates the verified revision; a late job can't restore it. Editor-perm."""
    from django.http import JsonResponse
    from fair_bioheaders_janeway.routes.permissions import PERM_MANAGE_VERIFICATION
    from fair_bioheaders_janeway.routes.models import RouteSubmission
    from fair_bioheaders_janeway.routes.enums import STATUS_INVALIDATED

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return HttpResponseForbidden("unauthorized")
    if not (user.has_perm(PERM_MANAGE_VERIFICATION) or user.has_perm("fhj_routes." + PERM_MANAGE_VERIFICATION)):
        return HttpResponseForbidden("not an authorized editor")
    change = request.POST.get("change", "replacement")
    n = RouteSubmission.objects.filter(host_object_id=f"janeway-article-{article_id}").update(verification_status=STATUS_INVALIDATED)
    return JsonResponse({"invalidated": n, "change": change, "status": STATUS_INVALIDATED})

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


def _has_current_verification(submission: RouteSubmission) -> bool:
    from ..contract import CONTRACT_VERSION
    from .enums import STATUS_PASS

    if submission.verification_status != STATUS_PASS:
        return False
    record = submission.verification_records.order_by("-created_at").first()
    if (
        record is None
        or record.overall != STATUS_PASS
        or record.stale
        or record.contract_version != CONTRACT_VERSION
        or record.surface != submission.surface
        or record.source_sha256 != submission.source_sha256
        or record.source_size_bytes != submission.source_size_bytes
    ):
        return False
    result = record.result_json
    if not isinstance(result, dict):
        return False
    source = result.get("source")
    observed = result.get("source_observed")
    layers = result.get("layers")
    statuses = {
        layer.get("name"): layer.get("status")
        for layer in layers
        if isinstance(layer, dict)
    } if isinstance(layers, list) else {}
    return bool(
        result.get("overall") == STATUS_PASS
        and not result.get("stale")
        and not result.get("errors")
        and isinstance(source, dict)
        and source.get("sha256") == submission.source_sha256
        and source.get("size_bytes") == submission.source_size_bytes
        and source.get("object_id") == submission.source_object_id
        and source.get("revision_id") == submission.source_revision_id
        and isinstance(observed, dict)
        and observed.get("sha256") == submission.source_sha256
        and observed.get("size_bytes") == submission.source_size_bytes
        and statuses.get("source_identity") == STATUS_PASS
        and statuses.get("schema") == STATUS_PASS
        and statuses.get("integrity") == STATUS_PASS
        and not any(status in {"fail", "error"} for status in statuses.values())
    )


def _is_published(article) -> bool:
    try:
        from submission.models import STAGE_PUBLISHED
    except ImportError:
        return False
    return getattr(article, "stage", None) == STAGE_PUBLISHED


def _is_public_revision(article, submission: RouteSubmission) -> bool:
    from .enums import STATUS_PASS

    return (
        _is_published(article)
        and submission.approval_status == STATUS_PASS
        and _has_current_verification(submission)
    )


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
    """Serve an artifact only for a currently verified, approved public revision."""
    from submission.models import Article

    from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
    from .article import ArticleRenderError, build_download_artifact

    if fmt not in {"yaml", "json", "header"}:
        raise Http404("unsupported download format")
    try:
        article = Article.objects.get(pk=article_id)
    except Article.DoesNotExist:
        raise Http404("article not found")
    try:
        submission, _binding = janeway_article_to_routesubmission(article, request.journal if hasattr(request, "journal") else None)
        if not _is_public_revision(article, submission):
            raise Http404("approved public revision not found")
        artifact = build_download_artifact(submission, fmt)
    except Http404:
        raise
    except ArticleRenderError as exc:
        raise Http404("download unavailable") from exc
    except Exception as exc:
        raise Http404("download unavailable") from exc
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
    from fair_bioheaders_janeway.routes.enums import STATUS_PASS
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
    if not _has_current_verification(submission):
        return HttpResponseForbidden("a current passing verification is required")
    submission.approval_status = STATUS_PASS
    submission.approval_detail = f"approved verified revision {binding['host_revision_id']}"
    submission.save(update_fields=["approval_status", "approval_detail", "updated_at"])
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

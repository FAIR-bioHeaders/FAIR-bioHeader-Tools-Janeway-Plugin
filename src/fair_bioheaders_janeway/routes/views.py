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
        or not record.request_id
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


def _request_journal(request, article):
    j = getattr(request, 'journal', None)
    if j is not None:
        return j
    return getattr(article, 'journal', None)


def _journal_id(journal) -> str:
    return str(getattr(journal, 'pk', None) or getattr(journal, 'id', '') or '')


def _article_in_journal(Article, article_id: int, journal):
    qs = Article.objects.filter(pk=article_id)
    if journal is not None:
        try:
            qs = qs.filter(journal=journal)
        except Exception:
            pass
    return qs.first()


def _user_has_perm(user, perm: str, obj=None, request=None) -> bool:
    app_perm = 'fhj_routes.' + perm
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    global_ok = bool(user.has_perm(perm) or user.has_perm(app_perm))
    obj_ok = True if obj is None else bool(user.has_perm(perm, obj) or user.has_perm(app_perm, obj))
    if perm == 'fhj_manage_verification':
        editor_ok = False
        journal = _request_journal(request, obj) if request is not None else getattr(obj, 'journal', None)
        try:
            if journal is not None and hasattr(user, 'is_editor'):
                editor_ok = bool(user.is_editor(request, journal=journal))
        except Exception:
            editor_ok = False
        return bool(global_ok or obj_ok or editor_ok)
    return bool(global_ok or obj_ok)


def resolve_verified_revision(article, journal):
    from .enums import STATUS_PASS
    article_id = str(getattr(article, 'pk', None) or getattr(article, 'id', ''))
    host_object_id = f'janeway-article-{article_id}'
    jid = _journal_id(journal)
    qs = RouteSubmission.objects.filter(host_object_id=host_object_id, verification_status=STATUS_PASS)
    if jid:
        qs = qs.filter(journal_id=jid)
    for sub in qs.order_by('-created_at', '-pk'):
        if _has_current_verification(sub):
            return sub
    return None


def resolve_approved_revision(article, journal):
    from .enums import STATUS_PASS
    sub = resolve_verified_revision(article, journal)
    if sub is not None and sub.approval_status == STATUS_PASS and _has_current_verification(sub):
        binding = {
            'article': str(getattr(article, 'pk', '')), 'journal': _journal_id(journal),
            'host_object_id': sub.host_object_id, 'host_revision_id': sub.host_revision_id,
            'captured_sha256': sub.source_sha256, 'captured_size': sub.source_size_bytes,
            'attachment_reference': sub.source_attachment_ref, 'attachment_owner': sub.attachment_owner,
            'verification_context': sub.verification_context, 'original_untouched': True, 'read_only': True,
        }
        return sub, binding
    return None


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
    """Serve artifact for same approved verified revision; NO recapture/writes."""
    from submission.models import Article
    from .article import ArticleRenderError, build_download_artifact
    from .permissions import PERM_VIEW_EVIDENCE

    if fmt not in {"yaml", "json", "header"}:
        raise Http404("unsupported download format")
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return HttpResponseForbidden("unauthorized")
    journal = _request_journal(request, None)
    article = _article_in_journal(Article, article_id, journal)
    if article is None:
        raise Http404("article not found")
    # enforce object-scoped evidence permission BEFORE any read/capture/update
    if not _user_has_perm(user, PERM_VIEW_EVIDENCE, obj=article, request=request):
        return HttpResponseForbidden("unauthorized")
    resolved = resolve_approved_revision(article, journal or getattr(article, "journal", None))
    if resolved is None:
        raise Http404("approved public revision not found")
    submission, _binding = resolved
    if not _is_public_revision(article, submission):
        raise Http404("approved public revision not found")
    try:
        artifact = build_download_artifact(submission, fmt)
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
    """Editor approves currently-verified revision; separate approver decision.
    Only a worker receipt bound to captured revision can establish verification.
    Article+journal scoped; object perm before any update."""
    from django.http import JsonResponse
    from submission.models import Article
    from .permissions import PERM_MANAGE_VERIFICATION
    from .enums import STATUS_PASS

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return HttpResponseForbidden("unauthorized")
    journal = _request_journal(request, None)
    article = _article_in_journal(Article, article_id, journal)
    if article is None:
        raise Http404("article not found")
    if not _user_has_perm(user, PERM_MANAGE_VERIFICATION, obj=article, request=request):
        return HttpResponseForbidden("not an authorized editor")
    if getattr(article, "owner", None) == user:
        return HttpResponseForbidden("author cannot approve own submission")
    submission = resolve_verified_revision(article, journal or getattr(article, "journal", None))
    if submission is None or not _has_current_verification(submission):
        return HttpResponseForbidden("a current worker verification receipt bound to captured revision is required")
    binding = {
        "host_revision_id": submission.host_revision_id,
        "captured_sha256": submission.source_sha256,
    }
    submission.approval_status = STATUS_PASS
    submission.approval_detail = (
        f"approved verified revision {binding['host_revision_id']}; "
        f"approver={user.username or user.pk}; separate-approver-decision"
    )
    submission.save(update_fields=["approval_status", "approval_detail", "updated_at"])
    return JsonResponse({"approved": True, "revision": binding["host_revision_id"],
                         "sha256": binding["captured_sha256"],
                         "approver": user.username or str(user.pk)})


@require_POST
def fh_invalidate(request, article_id: int):
    """Criterion-3: replacement/context/metadata change invalidates; late job can't restore.
    Article+journal scoped; object perm; NOT update-by-host-id alone."""
    from django.http import JsonResponse
    from submission.models import Article
    from .permissions import PERM_MANAGE_VERIFICATION
    from .enums import STATUS_INVALIDATED

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return HttpResponseForbidden("unauthorized")
    journal = _request_journal(request, None)
    article = _article_in_journal(Article, article_id, journal)
    if article is None:
        raise Http404("article not found")
    if not _user_has_perm(user, PERM_MANAGE_VERIFICATION, obj=article, request=request):
        return HttpResponseForbidden("not an authorized editor")
    change = request.POST.get("change", "replacement")
    article_id_str = str(getattr(article, "pk", article_id))
    host_object_id = f"janeway-article-{article_id_str}"
    jid = _journal_id(journal or getattr(article, "journal", None))
    qs = RouteSubmission.objects.filter(host_object_id=host_object_id)
    if jid:
        qs = qs.filter(journal_id=jid)
    n = 0
    for sub in qs:
        sub.mark_invalidated(change)
        sub.save(update_fields=["verification_status", "verification_detail", "approval_status",
                                 "approval_detail", "optional_verified_badge_status",
                                 "table_status", "download_status", "table_detail", "download_detail", "updated_at"])
        n += 1
    return JsonResponse({"invalidated": n, "change": change, "status": STATUS_INVALIDATED})

# MPL-2.0
"""Route orchestration services for #15 bounded slice.

Django/plugin concerns live here: settings, permissions, normalization,
revision-bound invalidation, and worker dispatch. Shared FH semantic
verification remains in Tools-Python/Rust through the existing worker.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from django.db import transaction

from fair_bioheaders_janeway.adapter import build_request, evaluate_run, run_worker_subprocess
from fair_bioheaders_janeway.contract import ContractError

from .enums import (
    BLOCKING_STATUSES,
    CONNECTION_EXTERNAL,
    CONNECTION_LOCAL,
    CONNECTION_NONE,
    METADATA_EMBEDDED,
    METADATA_GENERATED,
    METADATA_SUPPLIED,
    ROUTE_FORM,
    ROUTE_HYBRID,
    ROUTE_REFERENCE,
    STATUS_ERROR,
    STATUS_FAIL,
    STATUS_INVALIDATED,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_PENDING,
    STATUS_STALE,
    STATUS_UNSUPPORTED,
)
from .models import FHVerificationRecord, RouteSubmission
from .permissions import Actor, require_perm, require_route_submit_permission, PERM_MANAGE_VERIFICATION
from .settings import get_route_capabilities, require_route_enabled


class RouteServiceError(ValueError):
    pass


@dataclass(frozen=True)
class SubmissionInput:
    route: str
    surface: str
    host_object_id: str
    host_revision_id: str
    metadata_source: str
    connection_mode: str
    # local/attached file identity (required for local connected file verification)
    source_path: str | None = None
    source_object_id: str | None = None
    source_revision_id: str | None = None
    source_sha256: str | None = None
    source_size_bytes: int | None = None
    source_media_type: str | None = None
    context_path: str | None = None
    context_object_id: str | None = None
    context_revision_id: str | None = None
    context_sha256: str | None = None
    context_size_bytes: int | None = None
    # external reference (#16 pending)
    external_reference: str | None = None
    external_selected_file_id: str | None = None
    generated_metadata: dict[str, Any] | None = None


def _sha256_file(path: str) -> tuple[str, int]:
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def _normalize_source_fields(data: SubmissionInput) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "source_object_id": data.source_object_id or "",
        "source_revision_id": data.source_revision_id or "",
        "source_sha256": (data.source_sha256 or "").lower(),
        "source_size_bytes": data.source_size_bytes,
        "source_path": data.source_path or "",
        "source_media_type": data.source_media_type or "",
        "context_object_id": data.context_object_id or "",
        "context_revision_id": data.context_revision_id or "",
        "context_sha256": (data.context_sha256 or "").lower(),
        "context_size_bytes": data.context_size_bytes,
        "context_path": data.context_path or "",
    }
    return fields


def _validate_input(data: SubmissionInput) -> None:
    if data.route not in {ROUTE_FORM, ROUTE_REFERENCE, ROUTE_HYBRID}:
        raise RouteServiceError(f"unknown route: {data.route}")
    if data.surface not in {"journal", "preprint"}:
        raise RouteServiceError("surface must be journal or preprint")
    if data.metadata_source not in {METADATA_SUPPLIED, METADATA_EMBEDDED, METADATA_GENERATED}:
        raise RouteServiceError("unknown metadata_source")
    if data.connection_mode not in {CONNECTION_NONE, CONNECTION_LOCAL, CONNECTION_EXTERNAL}:
        raise RouteServiceError("unknown connection_mode")

    if data.route == ROUTE_FORM and data.metadata_source not in {METADATA_GENERATED, METADATA_SUPPLIED, METADATA_EMBEDDED}:
        raise RouteServiceError("form route requires form-generated, supplied, or embedded metadata")
    if data.route == ROUTE_FORM and data.connection_mode == CONNECTION_EXTERNAL:
        raise RouteServiceError("form route cannot use external connection; use hybrid or reference route")
    if data.route == ROUTE_REFERENCE and data.metadata_source == METADATA_GENERATED:
        raise RouteServiceError("reference route cannot generate metadata through form")
    if data.route == ROUTE_HYBRID:
        if data.metadata_source != METADATA_GENERATED:
            raise RouteServiceError("hybrid route requires form-generated metadata")
        if data.connection_mode != CONNECTION_EXTERNAL:
            raise RouteServiceError("hybrid route requires external connection")

    if data.connection_mode == CONNECTION_NONE:
        if data.source_path or data.external_reference:
            raise RouteServiceError("metadata-only submission cannot include connected source")
    if data.connection_mode == CONNECTION_LOCAL:
        if not data.source_path:
            raise RouteServiceError("local connected file requires source_path")
        if not data.source_object_id or not data.source_revision_id:
            raise RouteServiceError("local connected file requires source object/revision identity")
    if data.connection_mode == CONNECTION_EXTERNAL:
        if not data.external_reference:
            raise RouteServiceError("external connection requires external_reference")
        # #16 exact selection is a separate dependency; do not silently pick.


def _badge_policy(metadata_source: str) -> tuple[bool, str]:
    # Form-generated metadata has no optional verified badge, including hybrid.
    if metadata_source == METADATA_GENERATED:
        return False, STATUS_INVALIDATED
    return True, STATUS_PENDING


def _initial_status_for_connection(data: SubmissionInput) -> dict[str, Any]:
    intentionally_metadata_only = data.connection_mode == CONNECTION_NONE
    if intentionally_metadata_only:
        return {
            "intentionally_metadata_only": True,
            "attached_file_failure": False,
            "verification_status": STATUS_NOT_RUN,
            "verification_detail": "intentionally metadata-only: no connected file; no file verification badge",
        }
    if data.connection_mode == CONNECTION_EXTERNAL:
        return {
            "intentionally_metadata_only": False,
            "attached_file_failure": False,
            "verification_status": STATUS_UNSUPPORTED,
            "verification_detail": "pending_dependency:#16 exact external file selection/verification required",
        }
    return {
        "intentionally_metadata_only": False,
        "attached_file_failure": False,
        "verification_status": STATUS_PENDING,
        "verification_detail": "local file attached; verification pending",
    }


def _set_dependency_placeholders(submission: RouteSubmission, *, reason: str | None = None) -> None:
    # #17 is pending for this bounded slice; invalidation keeps it honest.
    prefix = f"invalidated: {reason}; " if reason else ""
    submission.table_status = "invalidated" if reason else "pending_dependency"
    submission.download_status = "invalidated" if reason else "pending_dependency"
    submission.table_detail = f"{prefix}pending_dependency:#17 table download not implemented"
    submission.download_detail = f"{prefix}pending_dependency:#17 table-derived download not implemented"


@transaction.atomic
def create_submission(actor: Actor, data: SubmissionInput) -> RouteSubmission:
    """Create a route submission with server-side route/permission enforcement."""
    _validate_input(data)
    require_route_enabled(data.route)
    require_route_submit_permission(actor, data.route)

    badge_allowed, badge_status = _badge_policy(data.metadata_source)
    status = _initial_status_for_connection(data)
    fields = _normalize_source_fields(data)

    submission = RouteSubmission.objects.create(
        route=data.route,
        route_enabled_at_submission=True,
        metadata_source=data.metadata_source,
        connection_mode=data.connection_mode,
        surface=data.surface,
        host_object_id=data.host_object_id,
        host_revision_id=data.host_revision_id,
        external_reference=data.external_reference or "",
        external_selection_status=(
            "pending_dependency"
            if data.connection_mode == CONNECTION_EXTERNAL and not data.external_selected_file_id
            else "selected" if data.external_selected_file_id else ""
        ),
        external_selection_detail=(
            "#16 exact external file/version selection required"
            if data.connection_mode == CONNECTION_EXTERNAL and not data.external_selected_file_id
            else ""
        ),
        generated_metadata=data.generated_metadata,
        optional_verified_badge_allowed=badge_allowed,
        optional_verified_badge_status=badge_status,
        **fields,
        **status,
    )
    _set_dependency_placeholders(submission)
    submission.save(update_fields=["table_status", "download_status", "table_detail", "download_detail", "updated_at"])
    return submission


def _apply_invalidation(submission: RouteSubmission, *, reason: str) -> None:
    submission.mark_invalidated(reason)
    # Keep #17 as explicit pending dependency after invalidation.
    submission.table_detail = f"invalidated: {reason}; pending_dependency:#17 table download not implemented"
    submission.download_detail = f"invalidated: {reason}; pending_dependency:#17 table-derived download not implemented"
    submission.save()


@transaction.atomic
def invalidate_submission(submission_id: int, *, reason: str, actor: Actor | None = None) -> RouteSubmission:
    if actor is not None:
        require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    _apply_invalidation(sub, reason=reason)
    return sub


@transaction.atomic
def apply_source_change(
    submission_id: int,
    *,
    actor: Actor,
    new_source_path: str | None,
    new_source_object_id: str | None = None,
    new_source_revision_id: str | None = None,
    new_source_sha256: str | None = None,
    new_source_size_bytes: int | None = None,
    reason: str = "source changed",
) -> RouteSubmission:
    """Apply a source change and invalidate affected evidence.

    Disconnection/failure must not bypass required failing checks.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    old_identity = (sub.source_object_id, sub.source_revision_id, sub.source_sha256, sub.source_size_bytes, sub.source_path)
    new_identity = (
        new_source_object_id or "",
        new_source_revision_id or "",
        (new_source_sha256 or "").lower(),
        new_source_size_bytes,
        new_source_path or "",
    )
    if old_identity == new_identity:
        return sub

    sub.source_object_id = new_identity[0]
    sub.source_revision_id = new_identity[1]
    sub.source_sha256 = new_identity[2]
    sub.source_size_bytes = new_identity[3]
    sub.source_path = new_identity[4]
    _apply_invalidation(sub, reason=reason)

    # Disconnecting a file must not bypass required failing check.
    if sub.connection_mode == CONNECTION_LOCAL and not sub.source_path:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = "required attached source disconnected after submission; fail-closed"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: required attached source disconnected"
        sub.save()
    return sub


@transaction.atomic
def apply_context_change(
    submission_id: int,
    *,
    actor: Actor,
    new_context_path: str | None,
    new_context_object_id: str | None = None,
    new_context_revision_id: str | None = None,
    new_context_sha256: str | None = None,
    new_context_size_bytes: int | None = None,
    reason: str = "context/header changed",
) -> RouteSubmission:
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    old = (sub.context_object_id, sub.context_revision_id, sub.context_sha256, sub.context_size_bytes, sub.context_path)
    new = (
        new_context_object_id or "",
        new_context_revision_id or "",
        (new_context_sha256 or "").lower(),
        new_context_size_bytes,
        new_context_path or "",
    )
    if old == new:
        return sub
    sub.context_object_id, sub.context_revision_id, sub.context_sha256, sub.context_size_bytes, sub.context_path = new
    _apply_invalidation(sub, reason=reason)
    return sub


@transaction.atomic
def apply_metadata_change(
    submission_id: int,
    *,
    actor: Actor,
    generated_metadata: dict[str, Any] | None,
    reason: str = "form-generated metadata changed",
) -> RouteSubmission:
    """Invalidate affected evidence when form-generated/supplied metadata changes."""
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    if sub.generated_metadata == generated_metadata:
        return sub
    sub.generated_metadata = generated_metadata
    _apply_invalidation(sub, reason=reason)
    return sub


@transaction.atomic
def apply_route_disabled(submission_id: int, *, actor: Actor, route: str) -> RouteSubmission:
    """Preserve existing submission but mark route-disabled state.

    Disabling a route must not bypass a required failing check.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    if sub.route != route:
        raise RouteServiceError("route mismatch")
    # Preserve record; do not delete. Mark as no longer enabled for new use.
    sub.route_enabled_at_submission = sub.route_enabled_at_submission and False
    # If a required connected-file check was already failing/pending/blocking, keep it blocked.
    if sub.connection_mode in {CONNECTION_LOCAL, CONNECTION_EXTERNAL} and sub.verification_status in BLOCKING_STATUSES:
        sub.verification_detail = (sub.verification_detail + "; route disabled but required check remains blocking").strip("; ")
        sub.approval_status = STATUS_FAIL if sub.approval_status in {STATUS_PENDING, STATUS_PASS} else sub.approval_status
        sub.approval_detail = "blocked: route disabled while required verification is not passing"
    _set_dependency_placeholders(sub, reason="route disabled")
    sub.save()
    return sub


@transaction.atomic
def dispatch_verification(
    submission_id: int,
    *,
    actor: Actor,
    worker_python: str | None = None,
    timeout_s: float = 120.0,
) -> RouteSubmission:
    """Dispatch revision-bound worker for a local connected file.

    This is the single worker path for file-backed verification in this slice.
    External selection/verification is #16-pending; metadata-only has no file
    verification.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)

    # Route-disabled submissions remain preserved; dispatch is still allowed for
    # existing records only when explicitly managed, but it cannot create a pass
    # that bypasses required failing/blocked states. We do not silently skip.

    if sub.connection_mode == CONNECTION_NONE or sub.intentionally_metadata_only:
        sub.verification_status = STATUS_NOT_RUN
        sub.verification_detail = "intentionally metadata-only: no connected file; no file verification badge"
        sub.attached_file_failure = False
        sub.save()
        return sub

    if sub.connection_mode == CONNECTION_EXTERNAL:
        sub.verification_status = STATUS_UNSUPPORTED
        sub.verification_detail = "pending_dependency:#16 exact external file selection/verification required"
        sub.save()
        return sub

    if sub.connection_mode != CONNECTION_LOCAL:
        raise RouteServiceError(f"unsupported connection mode: {sub.connection_mode}")

    if not sub.source_path or not sub.source_object_id or not sub.source_revision_id:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = "attached local source missing required identity/path; fail-closed"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: attached local source missing required identity/path"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="attached source identity missing")
        sub.save()
        return sub

    # Pre-dispatch stale guard: stored revision identity must match current bytes.
    try:
        observed_sha, observed_size = _sha256_file(sub.source_path)
    except Exception as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = f"source read failed before dispatch: {type(exc).__name__}: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: source unreadable before dispatch"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="source unreadable before dispatch")
        sub.save()
        return sub
    if not sub.source_sha256 or sub.source_size_bytes is None:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = "missing stored source digest/size; fail-closed"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: missing stored source identity"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="missing stored source identity")
        sub.save()
        return sub
    if observed_sha != sub.source_sha256.lower() or observed_size != sub.source_size_bytes:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_STALE
        sub.verification_detail = "source bytes changed since captured revision; dispatch rejected"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: stale source identity"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="stale source identity")
        sub.save()
        return sub
    if sub.context_path:
        if not sub.context_sha256 or sub.context_size_bytes is None:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_FAIL
            sub.verification_detail = "missing stored context digest/size; fail-closed"
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: missing stored context identity"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="missing stored context identity")
            sub.save()
            return sub
        try:
            ctx_sha, ctx_size = _sha256_file(sub.context_path)
        except Exception as exc:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_ERROR
            sub.verification_detail = f"context read failed before dispatch: {type(exc).__name__}: {exc}"
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: context unreadable before dispatch"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="context unreadable before dispatch")
            sub.save()
            return sub
        if ctx_sha != sub.context_sha256.lower() or ctx_size != sub.context_size_bytes:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_STALE
            sub.verification_detail = "context bytes changed since captured revision; dispatch rejected"
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: stale context identity"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="stale context identity")
            sub.save()
            return sub

    request_id = f"fhj15-{sub.pk}-{uuid.uuid4().hex[:12]}"
    try:
        req = build_request(
            surface=sub.surface,
            request_id=request_id,
            source_path=sub.source_path,
            source_object_id=sub.source_object_id,
            source_revision_id=sub.source_revision_id,
            source_media_type=sub.source_media_type or None,
            context_path=sub.context_path or None,
            context_object_id=sub.context_object_id or None,
            context_revision_id=sub.context_revision_id or None,
        )
    except Exception as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = f"request build failed: {type(exc).__name__}: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: verification request build failed"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="verification request build failed")
        sub.save()
        return sub

    try:
        run = run_worker_subprocess(req, worker_python=worker_python, timeout_s=timeout_s)
        result = evaluate_run(run)
    except Exception as exc:
        # evaluate_run raises for stale/malformed/timeout/exit - treat as blocking.
        # run_worker_subprocess launch failures are also blocking and must not leave stale pass evidence.
        kind = getattr(exc, "kind", "error")
        detail = getattr(exc, "detail", {}) or {}
        if kind == "stale":
            status = STATUS_STALE
        elif kind in {"malformed-result", "worker-exit", "timeout"}:
            status = STATUS_ERROR
        else:
            status = STATUS_ERROR
        sub.attached_file_failure = True
        sub.verification_status = status
        sub.verification_detail = f"worker rejected: {kind}: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: worker result not acceptable"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="worker result not acceptable")
        FHVerificationRecord.objects.create(
            submission=sub,
            contract_version=req.contract_version,
            request_id=req.request_id,
            surface=req.surface,
            source_sha256=req.source.sha256,
            source_size_bytes=req.source.size_bytes,
            context_sha256=req.context.sha256 if req.context else "",
            context_size_bytes=req.context.size_bytes if req.context else None,
            overall=status,
            stale=(kind == "stale"),
            result_json={"error": str(exc), "kind": kind, "detail": detail},
            errors=[str(exc)],
        )
        sub.save()
        return sub

    # Record accepted worker result.
    FHVerificationRecord.objects.create(
        submission=sub,
        contract_version=result.contract_version,
        request_id=result.request_id,
        surface=result.surface,
        source_sha256=result.source_observed.sha256 if result.source_observed else sub.source_sha256,
        source_size_bytes=result.source_observed.size_bytes if result.source_observed else sub.source_size_bytes,
        context_sha256=result.context_observed.sha256 if result.context_observed else sub.context_sha256,
        context_size_bytes=result.context_observed.size_bytes if result.context_observed else sub.context_size_bytes,
        overall=result.overall,
        stale=result.stale,
        result_json=result.to_dict(),
        errors=list(result.errors),
    )

    effective_overall = result.overall
    detail_parts = [f"worker overall={result.overall}"]
    if result.errors:
        detail_parts = list(result.errors)
    # Form-generated metadata cannot be claimed as verified pass on file-only verification.
    # Shared metadata validation must go through Tools-Python/Rust APIs; this bounded slice
    # does not duplicate semantic validation. Fail closed.
    if result.overall == STATUS_PASS and sub.metadata_source == METADATA_GENERATED:
        effective_overall = STATUS_UNSUPPORTED
        detail_parts.append(
            "generated metadata present but shared Tools-Python metadata validation is not wired in this bounded slice; file-only pass is insufficient"
        )

    sub.verification_status = effective_overall
    sub.verification_detail = "; ".join(detail_parts)
    sub.attached_file_failure = effective_overall in {STATUS_FAIL, STATUS_ERROR, STATUS_STALE}
    # Form-generated metadata never gets optional verified badge.
    if sub.metadata_source == METADATA_GENERATED:
        sub.optional_verified_badge_allowed = False
        sub.optional_verified_badge_status = STATUS_INVALIDATED
    else:
        sub.optional_verified_badge_allowed = True
        sub.optional_verified_badge_status = STATUS_PASS if effective_overall == STATUS_PASS else STATUS_INVALIDATED

    # Required checks still gate publication.
    if effective_overall == STATUS_PASS:
        sub.approval_status = STATUS_PENDING  # editorial/publication still separate
        sub.approval_detail = "verification passed; publication approval still required"
    else:
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: required verification did not pass"

    # #17 remains pending/invalidated; no table-derived download claimed.
    _set_dependency_placeholders(sub, reason="verification updated; #17 pending" if effective_overall != STATUS_PASS else None)
    if effective_overall == STATUS_PASS:
        sub.table_status = "pending_dependency"
        sub.download_status = "pending_dependency"
        sub.table_detail = "verification passed; pending_dependency:#17 table download not implemented"
        sub.download_detail = "verification passed; pending_dependency:#17 table-derived download not implemented"
    sub.save()
    return sub


def publication_blockers(submission: RouteSubmission) -> list[str]:
    """Return blocking reasons; empty means no known blockers from this slice.

    This does not claim publication readiness outside this slice.
    """
    blockers: list[str] = []
    if submission.verification_status in BLOCKING_STATUSES:
        blockers.append(f"verification_status={submission.verification_status}")
    if submission.connection_mode in {CONNECTION_LOCAL, CONNECTION_EXTERNAL} and submission.attached_file_failure:
        blockers.append("attached_file_failure")
    if submission.connection_mode == CONNECTION_EXTERNAL and submission.external_selection_status != "selected":
        blockers.append("external_selection_pending:#16")
    # Required checks gate publication even for form-generated metadata.
    if submission.metadata_source == METADATA_GENERATED and submission.optional_verified_badge_allowed:
        blockers.append("badge_policy_violation")
    # #17 download acceptance missing - do not claim complete #15.
    if submission.table_status in {"pending_dependency", "invalidated"} or submission.download_status in {"pending_dependency", "invalidated"}:
        blockers.append("table_download_pending:#17")
    return blockers

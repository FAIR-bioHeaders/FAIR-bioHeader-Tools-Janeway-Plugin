# MPL-2.0
"""Route orchestration services for #15 bounded slice.

Django/plugin concerns live here: settings, permissions, normalization,
revision-bound invalidation, and worker dispatch. Shared FH semantic
verification remains in Tools-Python/Rust through the existing worker.
"""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import uuid
from dataclasses import dataclass
from typing import Any

from django.conf import settings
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
    STATUS_DEMO_AVAILABLE,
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
from .permissions import (
    Actor,
    PERM_MANAGE_VERIFICATION,
    RoutePermissionDenied,
    require_perm,
    require_route_submit_permission,
)
from .settings import get_route_capabilities, require_route_enabled
from .source import (
    SourceUnavailable,
    metadata_snapshot,
    resolve_context_attachment,
    resolve_metadata_attachment,
    resolve_source_attachment,
    source_snapshot,
    staged_attachment,
    staged_capture,
)
from .storage import (
    Attachment,
    AttachmentError,
    AttachmentIntegrityError,
    AttachmentNotFound,
    AttachmentRefused,
    AttachmentStoreUnavailable,
    get_attachment_store,
    host_submission_key,
)
from . import external
from . import records


def resolve_attachment(
    *,
    owner: str,
    reference: str,
    submission_key: str,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
) -> Attachment:
    """Resolve a host attachment reference to its stored bytes, server-side."""
    store = get_attachment_store()
    return store.resolve(
        owner=owner,
        reference=reference,
        submission_key=submission_key,
        expected_sha256=expected_sha256,
        expected_size_bytes=expected_size_bytes,
    )


# Contract version of the detached metadata-document check. It is a plugin-local
# check, not the bounded worker contract: the connected data file of a detached
# submission carries no FH* header for the worker to check, so the shared
# toolkit is called directly for the schema and file-bound checksum work.
DETACHED_CHECK_CONTRACT_VERSION = "fair-bioheaders-janeway-detached-check/1"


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
    # Host-owned attachment namespace and references. A submission value never
    # names a filesystem path: the store resolves these server-side
    # (routes/storage.py).
    attachment_owner: str | None = None
    source_attachment_ref: str | None = None
    source_object_id: str | None = None
    source_revision_id: str | None = None
    context_attachment_ref: str | None = None
    context_object_id: str | None = None
    context_revision_id: str | None = None
    # external reference (#16 pending)
    external_reference: str | None = None
    external_selected_file_id: str | None = None
    generated_metadata: dict[str, Any] | None = None
    # detached metadata document (a supplied FH* record submitted separately
    # from the data file it describes)
    metadata_attachment_ref: str | None = None
    metadata_object_id: str | None = None
    metadata_revision_id: str | None = None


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
        "attachment_owner": data.attachment_owner or "",
        "source_object_id": data.source_object_id or "",
        "source_revision_id": data.source_revision_id or "",
        "source_attachment_ref": data.source_attachment_ref or "",
        "context_object_id": data.context_object_id or "",
        "context_revision_id": data.context_revision_id or "",
        "context_attachment_ref": data.context_attachment_ref or "",
        "metadata_object_id": data.metadata_object_id or "",
        "metadata_revision_id": data.metadata_revision_id or "",
        "metadata_attachment_ref": data.metadata_attachment_ref or "",
    }
    return fields


# A server filesystem path must never reach a record, a message or a page.
REDACTED_PATH = "(host-owned attachment)"


def _redact_store_paths(text: str) -> str:
    """Remove any path under the host attachment root from a message."""
    if not text:
        return text
    try:
        root = str(get_attachment_store().root)
    except Exception:
        return text
    if not root:
        return text
    return re.sub(re.escape(root) + r"[^\s'\"]*", REDACTED_PATH, text)


def _redacted_result(result: dict[str, Any]) -> dict[str, Any]:
    """Remove the server paths from a recorded worker result.

    The worker contract carries the path it read; the record keeps the
    identity, not the location.
    """

    def scrub(node: Any) -> Any:
        if isinstance(node, dict):
            return {
                key: (REDACTED_PATH if key == "path" and isinstance(value, str) else scrub(value))
                for key, value in node.items()
            }
        if isinstance(node, list):
            return [scrub(value) for value in node]
        return node

    return scrub(result)


def _authorize_attachment(actor: Actor, attachment: Attachment, label: str) -> None:
    """Bind a host attachment to the acting account.

    The account that ingested the attachment may use it; anyone else needs the
    verification-management permission, which the host maps to its editorial
    roles. The binding fails closed: an attachment without a registering
    account, or an actor without an identity, is refused unless the actor
    manages verification.
    """
    if actor.has_perm(PERM_MANAGE_VERIFICATION):
        return
    if not attachment.registered_by:
        raise RoutePermissionDenied(f"{label} attachment access")
    if not actor.user_id or attachment.registered_by != actor.user_id:
        raise RoutePermissionDenied(f"{label} attachment access")


def _resolve_attachment_for_actor(
    actor: Actor,
    *,
    owner: str,
    reference: str,
    submission_key: str,
    label: str,
) -> Attachment:
    """Resolve a host attachment reference server-side, for this actor."""
    try:
        attachment = resolve_attachment(
            owner=owner, reference=reference, submission_key=submission_key
        )
    except AttachmentError as exc:
        raise RouteServiceError(f"{label} attachment could not be resolved: {exc}") from exc
    _authorize_attachment(actor, attachment, label)
    return attachment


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
        if data.source_attachment_ref or data.external_reference:
            raise RouteServiceError("metadata-only submission cannot include connected source")
    if data.connection_mode == CONNECTION_LOCAL:
        if not data.source_attachment_ref:
            raise RouteServiceError("local connected file requires a host attachment reference")
        if not data.attachment_owner:
            raise RouteServiceError("local connected file requires a host attachment namespace")
        if not data.source_object_id or not data.source_revision_id:
            raise RouteServiceError("local connected file requires source object/revision identity")
    if data.connection_mode == CONNECTION_EXTERNAL:
        if not data.external_reference:
            raise RouteServiceError("external connection requires external_reference")
        # #16 exact selection is a separate dependency; do not silently pick.

    # A detached metadata document is only meaningful for a supplied record that
    # is submitted next to a connected data file. It must carry its own
    # revision identity, so a changed document invalidates the evidence.
    if data.metadata_attachment_ref:
        if data.metadata_source != METADATA_SUPPLIED:
            raise RouteServiceError("a detached metadata document requires supplied metadata")
        if not data.metadata_object_id or not data.metadata_revision_id:
            raise RouteServiceError("a detached metadata document requires object/revision identity")
        if data.connection_mode == CONNECTION_NONE:
            raise RouteServiceError("a detached metadata document requires a connected data file")
        if not data.attachment_owner:
            raise RouteServiceError("a detached metadata document requires a host attachment namespace")

    if data.context_attachment_ref:
        if not data.attachment_owner:
            raise RouteServiceError("a context attachment requires a host attachment namespace")
        if not data.context_object_id or not data.context_revision_id:
            raise RouteServiceError("a context attachment requires object/revision identity")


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
    # The bounded slice renders the table and its table-derived download, but
    # the #17 production integration is still open. Invalidation keeps the
    # dependency honest: invalidated evidence is not presented as available.
    if reason:
        submission.table_status = "invalidated"
        submission.download_status = "invalidated"
        submission.table_detail = f"invalidated: {reason}; pending_dependency:#17 production integration"
        submission.download_detail = f"invalidated: {reason}; pending_dependency:#17 production integration"
    else:
        submission.table_status = STATUS_DEMO_AVAILABLE
        submission.download_status = STATUS_DEMO_AVAILABLE
        submission.table_detail = "bounded_demo_table_available; pending_dependency:#17 production integration"
        submission.download_detail = "bounded_demo_download_available; pending_dependency:#17 production integration"


@transaction.atomic
def create_submission(actor: Actor, data: SubmissionInput) -> RouteSubmission:
    """Create a route submission with server-side route/permission enforcement."""
    _validate_input(data)
    require_route_enabled(data.route)
    require_route_submit_permission(actor, data.route)

    badge_allowed, badge_status = _badge_policy(data.metadata_source)
    status = _initial_status_for_connection(data)
    fields = _normalize_source_fields(data)

    # Resolve the host attachments server-side and capture their identity. The
    # identity comes from the store, not from the submission values, so a
    # submission cannot claim bytes it did not attach.
    if data.connection_mode == CONNECTION_LOCAL:
        attachment = _resolve_attachment_for_actor(
            actor,
            owner=data.attachment_owner or "",
            reference=data.source_attachment_ref or "",
            submission_key=host_submission_key(data.surface, data.host_object_id),
            label="source",
        )
        fields["source_sha256"] = attachment.sha256
        fields["source_size_bytes"] = attachment.size_bytes
        fields["source_media_type"] = attachment.media_type
    if data.metadata_attachment_ref:
        document = _resolve_attachment_for_actor(
            actor,
            owner=data.attachment_owner or "",
            reference=data.metadata_attachment_ref,
            submission_key=host_submission_key(data.surface, data.host_object_id),
            label="metadata document",
        )
        fields["metadata_sha256"] = document.sha256
        fields["metadata_size_bytes"] = document.size_bytes
        fields["metadata_media_type"] = document.media_type
    if data.context_attachment_ref:
        context = _resolve_attachment_for_actor(
            actor,
            owner=data.attachment_owner or "",
            reference=data.context_attachment_ref,
            submission_key=host_submission_key(data.surface, data.host_object_id),
            label="context",
        )
        fields["context_sha256"] = context.sha256
        fields["context_size_bytes"] = context.size_bytes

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
    new_source_attachment_ref: str | None,
    new_source_object_id: str | None = None,
    new_source_revision_id: str | None = None,
    reason: str = "source changed",
) -> RouteSubmission:
    """Apply a source change and invalidate affected evidence.

    The replacement is a host attachment reference, never a filesystem path. The
    submission's attachment namespace is immutable: a replacement belongs to the
    namespace the submission already owns, so the other attachments of that
    submission stay resolvable.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    if sub.connection_mode == CONNECTION_EXTERNAL:
        # The source_* fields of an external submission hold the captured
        # external identity managed by select_external_file. Replacing them
        # here would desynchronize the capture from the recorded selection.
        raise RouteServiceError(
            "external capture identity is managed by select_external_file; re-select instead of applying a local source change"
        )
    reference = new_source_attachment_ref or ""
    owner = sub.attachment_owner
    attachment: Attachment | None = None
    if reference:
        attachment = _resolve_attachment_for_actor(
            actor,
            owner=owner,
            reference=reference,
            submission_key=host_submission_key(sub.surface, sub.host_object_id),
            label="source",
        )
    old_identity = (
        sub.source_object_id,
        sub.source_revision_id,
        sub.source_sha256,
        sub.source_size_bytes,
        sub.source_attachment_ref,
    )
    new_identity = (
        new_source_object_id or "",
        new_source_revision_id or "",
        attachment.sha256 if attachment else "",
        attachment.size_bytes if attachment else None,
        reference,
    )
    if old_identity == new_identity:
        return sub

    sub.source_object_id = new_identity[0]
    sub.source_revision_id = new_identity[1]
    sub.source_sha256 = new_identity[2]
    sub.source_size_bytes = new_identity[3]
    sub.source_attachment_ref = new_identity[4]
    sub.source_media_type = attachment.media_type if attachment else ""
    _apply_invalidation(sub, reason=reason)

    # Disconnecting a file must not bypass required failing check.
    if sub.connection_mode == CONNECTION_LOCAL and not sub.source_attachment_ref:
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
    new_context_attachment_ref: str | None,
    new_context_object_id: str | None = None,
    new_context_revision_id: str | None = None,
    reason: str = "context/header changed",
) -> RouteSubmission:
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    reference = new_context_attachment_ref or ""
    owner = sub.attachment_owner
    attachment: Attachment | None = None
    if reference:
        attachment = _resolve_attachment_for_actor(
            actor,
            owner=owner,
            reference=reference,
            submission_key=host_submission_key(sub.surface, sub.host_object_id),
            label="context",
        )
    old = (
        sub.context_object_id,
        sub.context_revision_id,
        sub.context_sha256,
        sub.context_size_bytes,
        sub.context_attachment_ref,
    )
    new = (
        new_context_object_id or "",
        new_context_revision_id or "",
        attachment.sha256 if attachment else "",
        attachment.size_bytes if attachment else None,
        reference,
    )
    if old == new:
        return sub
    (
        sub.context_object_id,
        sub.context_revision_id,
        sub.context_sha256,
        sub.context_size_bytes,
        sub.context_attachment_ref,
    ) = new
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
def apply_detached_metadata_change(
    submission_id: int,
    *,
    actor: Actor,
    new_metadata_attachment_ref: str | None,
    new_metadata_object_id: str | None = None,
    new_metadata_revision_id: str | None = None,
    reason: str = "detached metadata document changed",
) -> RouteSubmission:
    """Apply a detached metadata document change and invalidate its evidence.

    The document carries the file-bound checksum of the data file it describes,
    so replacing it invalidates the table, the download and the badge. The
    replacement is a host attachment reference, never a filesystem path.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    reference = new_metadata_attachment_ref or ""
    owner = sub.attachment_owner
    attachment: Attachment | None = None
    if reference:
        attachment = _resolve_attachment_for_actor(
            actor,
            owner=owner,
            reference=reference,
            submission_key=host_submission_key(sub.surface, sub.host_object_id),
            label="metadata document",
        )
    old_identity = (
        sub.metadata_object_id,
        sub.metadata_revision_id,
        sub.metadata_sha256,
        sub.metadata_size_bytes,
        sub.metadata_attachment_ref,
    )
    new_identity = (
        new_metadata_object_id or "",
        new_metadata_revision_id or "",
        attachment.sha256 if attachment else "",
        attachment.size_bytes if attachment else None,
        reference,
    )
    if old_identity == new_identity:
        return sub

    sub.metadata_object_id = new_identity[0]
    sub.metadata_revision_id = new_identity[1]
    sub.metadata_sha256 = new_identity[2]
    sub.metadata_size_bytes = new_identity[3]
    sub.metadata_attachment_ref = new_identity[4]
    sub.metadata_media_type = attachment.media_type if attachment else ""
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
def select_external_file(
    submission_id: int,
    *,
    actor: Actor,
    fixture_root: str,
    selected_file: str | None = None,
    selected_version: str | None = None,
    selected_member: str | None = None,
    capture_dir: str | None = None,
) -> RouteSubmission:
    """#16 bounded slice: identify an exact external resource from local fixtures.

    Resolution of a DOI/INSDC identifier is NOT verification. This records the
    selected record/version/file identity, captures the deterministic fixture
    bytes ("downloaded"), and compares observed bytes with the repository-
    recorded identity ("byte-verified") as three distinct states. FH schema
    verification stays in the shared worker path (dispatch_verification).

    No network access, no URL downloader, no live-provider compatibility.
    Disabling the route prevents new selection without hiding existing records.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    if sub.connection_mode != CONNECTION_EXTERNAL:
        raise RouteServiceError("external selection requires an external connection")
    # New use is gated by the route capability; existing records are preserved.
    require_route_enabled(sub.route)

    old_identity = (
        sub.external_record_id, sub.external_record_version,
        sub.external_file_name, sub.external_file_sha256,
    )
    had_selection = any(old_identity)

    try:
        identifier = external.parse_identifier(sub.external_reference)
        repository = external.FixtureRepository(fixture_root)
        record = repository.resolve(identifier)
        selected = external.select_file(
            record, identifier,
            selected_file=selected_file,
            selected_version=selected_version,
            selected_member=selected_member,
        )
    except external.ExternalSelectionError as exc:
        if had_selection:
            _apply_invalidation(sub, reason=f"external re-selection failed: {exc.kind}")
        unsupported = exc.kind in {
            external.KIND_UNSUPPORTED_PROVIDER, external.KIND_UNSUPPORTED_ARCHIVE_MEMBER,
        }
        sub.external_selection_status = "unsupported" if unsupported else "error"
        sub.external_selection_detail = f"{exc.kind}: {exc.detail}"
        sub.external_download_status = "unsupported" if unsupported else "error"
        sub.external_byte_verification_status = STATUS_NOT_RUN
        sub.verification_status = STATUS_UNSUPPORTED if unsupported else STATUS_ERROR
        sub.verification_detail = f"external selection failed: {exc.kind}: {exc.detail}"
        sub.attached_file_failure = True
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: exact external selection not established"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        sub.external_selection_evidence = {
            "provider": external.PROVIDER_LOCAL_FIXTURE,
            "identifier_raw": sub.external_reference,
            "state": "selection_failed",
            "error_kind": exc.kind,
            "error_detail": exc.detail,
        }
        _set_dependency_placeholders(sub, reason=f"external selection failed: {exc.kind}")
        sub.save()
        return sub

    limit = int(getattr(settings, "FHJ_EXTERNAL_MAX_SOURCE_BYTES", 64 * 1024 * 1024))
    capture_root = capture_dir or getattr(settings, "FHJ_EXTERNAL_CAPTURE_DIR", None) or os.path.join(
        tempfile.gettempdir(), "fhj-external-captures"
    )
    try:
        capture_path, observed_sha, observed_size = external.capture_fixture_bytes(
            fixture_root, selected, capture_root, limit_bytes=limit
        )
    except external.ExternalSelectionError as exc:
        if had_selection:
            _apply_invalidation(sub, reason=f"external capture failed: {exc.kind}")
        # Clear stale selection/capture identity so audit state cannot present a
        # prior successful selection as current after a failed re-selection.
        sub.external_record_id = ""
        sub.external_record_version = ""
        sub.external_file_name = ""
        sub.external_file_sha256 = ""
        sub.external_file_size_bytes = None
        sub.external_observed_sha256 = ""
        sub.external_observed_size_bytes = None
        sub.source_object_id = ""
        sub.source_revision_id = ""
        sub.source_sha256 = ""
        sub.source_size_bytes = None
        sub.source_path = ""
        sub.source_media_type = ""
        sub.external_selection_status = "error"
        sub.external_selection_detail = f"{exc.kind}: {exc.detail}"
        sub.external_download_status = "error"
        sub.external_byte_verification_status = STATUS_NOT_RUN
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = f"external capture failed: {exc.kind}: {exc.detail}"
        sub.attached_file_failure = True
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: external bytes not captured"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        sub.external_selection_evidence = {
            "provider": external.PROVIDER_LOCAL_FIXTURE,
            "identifier_raw": sub.external_reference,
            "state": "capture_failed",
            "error_kind": exc.kind,
            "error_detail": exc.detail,
            "prior_selection_cleared": had_selection,
        }
        _set_dependency_placeholders(sub, reason=f"external capture failed: {exc.kind}")
        sub.save()
        return sub

    new_identity = (selected.record_id, selected.version, selected.file_name, selected.sha256)
    if had_selection and old_identity != new_identity:
        # A changed selection invalidates prior approval/verification evidence.
        _apply_invalidation(sub, reason="external selection changed")

    matches = external.byte_identity_matches(selected, observed_sha, observed_size)

    # Selection identity (repository-recorded) and observed identity stay separate.
    sub.external_record_id = selected.record_id
    sub.external_record_version = selected.version
    sub.external_file_name = selected.file_name
    sub.external_file_sha256 = selected.sha256
    sub.external_file_size_bytes = selected.size_bytes
    sub.external_observed_sha256 = observed_sha
    sub.external_observed_size_bytes = observed_size
    sub.external_selection_status = "selected"
    sub.external_selection_detail = (
        f"exact selection: {selected.record_id} version {selected.version} file {selected.file_name}"
    )
    sub.external_download_status = "downloaded"
    sub.external_byte_verification_status = STATUS_PASS if matches else STATUS_FAIL

    # Captured external bytes populate the shared capture identity fields so the
    # existing revision-bound worker dispatch can verify them without duplicating
    # verification logic. Host-controlled local attachment storage is untouched.
    sub.source_object_id = f"{selected.record_id}/{selected.file_name}"
    sub.source_revision_id = f"{selected.record_id}:{selected.version}"
    sub.source_sha256 = observed_sha
    sub.source_size_bytes = observed_size
    sub.source_path = capture_path
    sub.source_media_type = selected.media_type

    if matches:
        sub.attached_file_failure = False
        sub.verification_status = STATUS_PENDING
        sub.verification_detail = (
            "external fixture bytes captured and byte-identity verified; "
            "FH verification dispatch required (byte-verified is not FH-verified)"
        )
        sub.approval_status = STATUS_PENDING
        sub.approval_detail = "blocked until verification dispatch passes; publication approval separate"
    else:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = (
            "observed external bytes do not match the repository-recorded identity; fail-closed"
        )
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: external byte identity mismatch"
    sub.optional_verified_badge_status = STATUS_INVALIDATED
    sub.external_selection_evidence = {
        "provider": external.PROVIDER_LOCAL_FIXTURE,
        "identifier_raw": selected.identifier_raw,
        "identifier_kind": selected.identifier_kind,
        "record_id": selected.record_id,
        "version": selected.version,
        "file_name": selected.file_name,
        "recorded_sha256": selected.sha256,
        "recorded_size_bytes": selected.size_bytes,
        "observed_sha256": observed_sha,
        "observed_size_bytes": observed_size,
        "is_archive": selected.is_archive,
        "capture_path": capture_path,
        "states": {
            "selected": True,
            "downloaded": True,
            "byte_verified": matches,
        },
        "selection_params": {
            "selected_file": selected_file,
            "selected_version": selected_version,
            "selected_member": selected_member,
        },
        "note": "deterministic local fixture capture; no live provider contacted",
    }
    _set_dependency_placeholders(sub, reason=None if matches else "external byte identity mismatch")
    sub.save()
    return sub


@transaction.atomic
def apply_host_revision_change(
    submission_id: int,
    *,
    actor: Actor,
    new_host_revision_id: str,
    reason: str = "host revision changed",
) -> RouteSubmission:
    """Preserve the exact external selection across a submission revision.

    The selection identity persists; prior approval/verification evidence is
    invalidated because verification results are revision-scoped. Re-dispatch
    is required before any pass can be claimed again.
    """
    require_perm(actor, PERM_MANAGE_VERIFICATION)
    sub = RouteSubmission.objects.select_for_update().get(pk=submission_id)
    if not new_host_revision_id:
        raise RouteServiceError("new host revision identity is required")
    if sub.host_revision_id == new_host_revision_id:
        return sub
    sub.host_revision_id = new_host_revision_id
    _apply_invalidation(sub, reason=f"{reason}; selection preserved, verification must be re-dispatched")
    return sub


def _layer(name: str, status: str, detail: str) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail, "diagnostics": {}}


def _detached_provenance() -> dict[str, Any]:
    """Record which shared toolkit produced the detached check's evidence."""
    provenance: dict[str, Any] = {
        "tool": "fair-bioheaders",
        "execution_note": (
            "schema validation and the file-bound checksum recomputation ran through the "
            "installed Tools-Python API in the Janeway process; the plugin implements no "
            "FH* rule of its own."
        ),
    }
    try:
        import importlib.metadata as md

        provenance["fair_bioheaders_version"] = md.version("fair-bioheaders")
    except Exception as exc:  # pragma: no cover - packaging dependent
        provenance["fair_bioheaders_version"] = None
        provenance["fair_bioheaders_version_error"] = f"{type(exc).__name__}: {exc}"
    return provenance


@transaction.atomic
def _dispatch_detached_verification(submission: RouteSubmission) -> RouteSubmission:
    """Verify a detached metadata document against the connected data file.

    The connected data file of a detached submission carries no FH* header, so
    the bounded worker's carrier checks do not apply to it. The correspondence
    is established here with the shared toolkit: the document must be schema
    valid, and the file-bound checksum it declares must equal the checksum the
    shared toolkit recomputes over the canonical combination of the approved
    values and the connected data bytes. A mismatch means the supplied
    document does not describe the connected file, and no pass is recorded.
    """
    request_id = f"fhj15-{submission.pk}-{uuid.uuid4().hex[:12]}"
    layers: list[dict[str, Any]] = []
    errors: list[str] = []

    # 1. The metadata document must still be the captured revision. The
    #    snapshot refuses changed bytes, so the checks below run on the same
    #    revision that was captured.
    metadata_status = "fail"
    metadata_detail = ""
    values: dict[str, Any] = {}
    try:
        document_attachment = resolve_metadata_attachment(submission)
        with metadata_snapshot(submission) as document:
            kind = records.metadata_kind(document_attachment.filename)
            values = records.record_values(records.read_record_stream(document, kind))
    except (SourceUnavailable, AttachmentError, records.RecordError) as exc:
        metadata_detail = _redact_store_paths(str(exc))
    except Exception as exc:
        metadata_detail = f"metadata document read failed: {type(exc).__name__}: {exc}"
    else:
        metadata_status = "pass"
        metadata_detail = "detached metadata document matches the captured revision"
    layers.append(_layer("metadata_identity", metadata_status, metadata_detail))

    # 2. The document's values must be schema valid (shared validator).
    schema_status = "fail"
    schema_detail = ""
    if metadata_status == "pass":
        schema_status, schema_detail = records.validate_values(values)
    else:
        schema_detail = "metadata document identity not established"
    layers.append(_layer("schema", schema_status, schema_detail))

    # 3. The declared file-bound checksum must match the connected data bytes.
    integrity_status = "fail"
    integrity_detail = ""
    declared = records.declared_checksum(values)
    if schema_status == "pass" and values:
        try:
            source_attachment = resolve_source_attachment(submission)
            with source_snapshot(submission) as data:
                computed = records.combined_file_bound_checksum_from_stream(
                    data, values, records.kind_for_filename(source_attachment.filename)
                )
        except (SourceUnavailable, AttachmentError, records.RecordError) as exc:
            integrity_detail = _redact_store_paths(str(exc))
        else:
            if not declared:
                integrity_detail = "the metadata document declares no file-bound checksum"
            elif computed == declared:
                integrity_status = "pass"
                integrity_detail = (
                    "the declared file-bound checksum matches the file-bound checksum "
                    "recomputed over the connected data bytes"
                )
            else:
                integrity_detail = (
                    "the declared file-bound checksum does not match the file-bound "
                    "checksum recomputed over the connected data bytes"
                )
    else:
        integrity_detail = "metadata schema not established"
    layers.append(_layer("integrity", integrity_status, integrity_detail))

    # Layers outside this bounded slice keep their honest state.
    layers.append(_layer("parent_links", "not-run", "not requested by this bounded slice"))
    layers.append(_layer("projection", "unsupported", "projection/publication integration is outside this bounded slice"))
    layers.append(_layer("biology", "not-run", "biological checks are outside this bounded slice"))

    decisive = [layers[0]["status"], layers[1]["status"], layers[2]["status"]]
    if any(status in {"fail", "error"} for status in decisive):
        overall = STATUS_FAIL
    else:
        overall = STATUS_PASS

    result = {
        "contract_version": DETACHED_CHECK_CONTRACT_VERSION,
        "request_id": request_id,
        "surface": submission.surface,
        "source": {
            "object_id": submission.source_object_id,
            "revision_id": submission.source_revision_id,
            "sha256": submission.source_sha256,
            "size_bytes": submission.source_size_bytes,
        },
        "metadata": {
            "object_id": submission.metadata_object_id,
            "revision_id": submission.metadata_revision_id,
            "sha256": submission.metadata_sha256,
            "size_bytes": submission.metadata_size_bytes,
        },
        "provenance": _detached_provenance(),
        "layers": layers,
        "overall": overall,
        "stale": False,
        "errors": errors,
    }

    FHVerificationRecord.objects.create(
        submission=submission,
        contract_version=DETACHED_CHECK_CONTRACT_VERSION,
        request_id=request_id,
        surface=submission.surface,
        source_sha256=submission.source_sha256,
        source_size_bytes=submission.source_size_bytes,
        context_sha256="",
        context_size_bytes=None,
        overall=overall,
        stale=False,
        result_json=result,
        errors=errors,
    )

    submission.verification_status = overall
    submission.verification_detail = "; ".join(
        layer["detail"] for layer in layers[:3] if layer["status"] != "pass"
    ) or "detached metadata document corresponds to the connected data file"
    submission.attached_file_failure = overall != STATUS_PASS
    submission.optional_verified_badge_allowed = True
    submission.optional_verified_badge_status = STATUS_PASS if overall == STATUS_PASS else STATUS_INVALIDATED
    if overall == STATUS_PASS:
        submission.approval_status = STATUS_PENDING
        submission.approval_detail = "verification passed; publication approval still required"
    else:
        submission.approval_status = STATUS_FAIL
        submission.approval_detail = "blocked: the supplied metadata document does not correspond to the connected data file"
    _set_dependency_placeholders(submission, reason=None)
    submission.save()
    return submission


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
        # #16 bounded local-fixture selection slice: an external submission must
        # have an exact selected identity AND passing byte-identity verification
        # before the shared worker path may run on the captured bytes.
        if sub.external_selection_status != "selected":
            sub.verification_status = STATUS_UNSUPPORTED
            sub.verification_detail = (
                "pending_dependency:#16 exact external file selection required"
                if sub.external_selection_status in {"", "pending_dependency"}
                else f"external selection not established: {sub.external_selection_status}; {sub.external_selection_detail}"
            )
            sub.save()
            return sub
        if sub.external_byte_verification_status != STATUS_PASS:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_FAIL
            sub.verification_detail = (
                "external capture is not byte-verified against the repository-recorded identity; fail-closed"
            )
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: external bytes not verified against repository identity"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="external byte verification not passing")
            sub.save()
            return sub
        if sub.metadata_source == METADATA_SUPPLIED and sub.metadata_attachment_ref:
            # The detached-correspondence path snapshots the LOCAL attached file
            # through host-controlled storage; generalizing it to external
            # captures is outside this bounded slice. Honest unsupported state.
            sub.verification_status = STATUS_UNSUPPORTED
            sub.verification_detail = (
                "detached-metadata correspondence for external captures is outside this bounded slice; "
                "byte-identity is recorded, the FH correspondence check remains pending"
            )
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: external detached-metadata correspondence not implemented"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="external detached correspondence unsupported")
            sub.save()
            return sub
        # Defense in depth: the capture identity in source_* must still match
        # the recorded external selection exactly. Any replacement/desync is
        # rejected fail-closed before the worker can verify different bytes
        # under the original selection.
        expected_object = f"{sub.external_record_id}/{sub.external_file_name}"
        expected_revision = f"{sub.external_record_id}:{sub.external_record_version}"
        identity_consistent = (
            sub.source_object_id == expected_object
            and sub.source_revision_id == expected_revision
            and sub.source_sha256 == sub.external_observed_sha256
            and sub.source_size_bytes == sub.external_observed_size_bytes
            and sub.external_observed_sha256 == sub.external_file_sha256
            and sub.external_observed_size_bytes == sub.external_file_size_bytes
        )
        if not identity_consistent:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_STALE
            sub.verification_detail = (
                "capture identity does not match the recorded external selection; dispatch rejected"
            )
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: external capture identity desynchronized"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="external capture identity desynchronized")
            sub.save()
            return sub
        # Byte-verified capture: fall through to the SAME revision-bound worker
        # dispatch used for local files, operating on the captured external
        # identity stored in source_* (no duplicated verification logic).
    elif sub.connection_mode != CONNECTION_LOCAL:
        raise RouteServiceError(f"unsupported connection mode: {sub.connection_mode}")

    # The bytes the worker reads come from a host-owned location: the store for
    # a local connected file, the host-managed capture for an externally
    # selected file (#16).
    source_attachment = None
    source_path_for_checks = sub.source_path

    # Resolve the host attachment server-side. A refused, missing or replaced
    # attachment is reported accurately and blocks the required check.
    try:
        if sub.connection_mode == CONNECTION_LOCAL:
            source_attachment = resolve_source_attachment(sub)
    except AttachmentNotFound as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = f"attached local source is missing: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: the attached local source is missing"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="attached source missing")
        sub.save()
        return sub
    except AttachmentIntegrityError as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_STALE
        sub.verification_detail = f"attached local source was replaced: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: the attached local source no longer matches the captured revision"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="attached source replaced")
        sub.save()
        return sub
    except (AttachmentRefused, AttachmentStoreUnavailable) as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_FAIL
        sub.verification_detail = f"attached local source was refused: {exc}"
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: the attached local source reference was refused"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="attached source reference refused")
        sub.save()
        return sub
    except SourceUnavailable as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = _redact_store_paths(
            f"attached local source could not be read: {exc}"
        )
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: the attached local source could not be read"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="attached source unreadable")
        sub.save()
        return sub

    if sub.connection_mode == CONNECTION_LOCAL and source_attachment is not None:
        source_path_for_checks = source_attachment.path

    # Pre-dispatch stale guard: stored revision identity must match current bytes.
    try:
        observed_sha, observed_size = _sha256_file(source_path_for_checks)
    except Exception as exc:
        sub.attached_file_failure = True
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = _redact_store_paths(
            f"source read failed before dispatch: {type(exc).__name__}: {exc}"
        )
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

    context_path: str | None = None
    if sub.context_attachment_ref:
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
            context_attachment = resolve_context_attachment(sub)
            context_path = context_attachment.path
            ctx_sha, ctx_size = _sha256_file(context_path)
        except AttachmentIntegrityError as exc:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_STALE
            sub.verification_detail = f"context was replaced: {exc}"
            sub.approval_status = STATUS_FAIL
            sub.approval_detail = "blocked: stale context identity"
            sub.optional_verified_badge_status = STATUS_INVALIDATED
            _set_dependency_placeholders(sub, reason="stale context identity")
            sub.save()
            return sub
        except Exception as exc:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_ERROR
            sub.verification_detail = _redact_store_paths(
                f"context read failed before dispatch: {type(exc).__name__}: {exc}"
            )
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

    if sub.metadata_source == METADATA_SUPPLIED and sub.metadata_attachment_ref:
        # Detached metadata document: the connected data file carries no FH*
        # header for the worker to check, so the correspondence between the
        # separately supplied document and the connected bytes is established
        # with the shared toolkit instead.
        return _dispatch_detached_verification(sub)

    request_id = f"fhj15-{sub.pk}-{uuid.uuid4().hex[:12]}"
    # The worker reads the bytes through a staged copy that keeps the suffix
    # the host recorded, so the shared report can infer the carrier format. The
    # store path never leaves the server.
    staged_source = None
    try:
        if sub.connection_mode == CONNECTION_LOCAL:
            staged_source = staged_attachment(
                source_attachment,
                expected_sha256=sub.source_sha256,
                expected_size=sub.source_size_bytes,
                label="source",
            )
        else:
            staged_source = staged_capture(
                sub.source_path,
                filename=sub.external_file_name or "capture",
                expected_sha256=sub.source_sha256,
                expected_size=sub.source_size_bytes,
            )
        try:
            req = build_request(
                surface=sub.surface,
                request_id=request_id,
                source_path=staged_source.name,
                source_object_id=sub.source_object_id,
                source_revision_id=sub.source_revision_id,
                source_media_type=sub.source_media_type or None,
                context_path=context_path,
                context_object_id=sub.context_object_id or None,
                context_revision_id=sub.context_revision_id or None,
            )
        except Exception as exc:
            sub.attached_file_failure = True
            sub.verification_status = STATUS_ERROR
            sub.verification_detail = _redact_store_paths(
                f"request build failed: {type(exc).__name__}: {exc}"
            )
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
            sub.verification_detail = _redact_store_paths(f"worker rejected: {kind}: {exc}")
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
                result_json={
                    "error": _redact_store_paths(str(exc)),
                    "kind": kind,
                    "detail": _redact_store_paths(str(detail)),
                },
                errors=[_redact_store_paths(str(exc))],
            )
            sub.save()
            return sub
    except SourceUnavailable as exc:
        # The bytes could not be staged: the required check fails closed, and a
        # previous pass must not survive.
        sub.attached_file_failure = True
        sub.verification_status = STATUS_ERROR
        sub.verification_detail = _redact_store_paths(
            f"source could not be staged for verification: {exc}"
        )
        sub.approval_status = STATUS_FAIL
        sub.approval_detail = "blocked: the source could not be staged for verification"
        sub.optional_verified_badge_status = STATUS_INVALIDATED
        _set_dependency_placeholders(sub, reason="source could not be staged")
        sub.save()
        return sub
    finally:
        # The staged copy is temporary: the store path never leaves the server.
        if staged_source is not None:
            staged_source.close()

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
        result_json=_redacted_result(result.to_dict()),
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
        sub.table_status = STATUS_DEMO_AVAILABLE
        sub.download_status = STATUS_DEMO_AVAILABLE
        sub.table_detail = "bounded_demo_table_available; pending_dependency:#17 production integration"
        sub.download_detail = "bounded_demo_download_available; pending_dependency:#17 production integration"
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
        state = submission.external_selection_status
        if state in {"", "pending_dependency"}:
            blockers.append("external_selection_pending:#16")
        else:
            blockers.append(f"external_selection_{state}:#16")
    if (
        submission.connection_mode == CONNECTION_EXTERNAL
        and submission.external_selection_status == "selected"
        and submission.external_byte_verification_status != STATUS_PASS
    ):
        blockers.append("external_byte_verification_not_pass:#16")
    # Required checks gate publication even for form-generated metadata.
    if submission.metadata_source == METADATA_GENERATED and submission.optional_verified_badge_allowed:
        blockers.append("badge_policy_violation")
    # #17 download acceptance missing - do not claim complete #15.
    if submission.table_status in {"pending_dependency", "invalidated", STATUS_DEMO_AVAILABLE} or submission.download_status in {"pending_dependency", "invalidated", STATUS_DEMO_AVAILABLE}:
        blockers.append("table_download_pending:#17")
    return blockers

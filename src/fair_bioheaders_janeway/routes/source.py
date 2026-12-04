# MPL-2.0
"""Capture bounded, identity-checked host attachments before use.

The connected file, the detached metadata document and the context file are
addressed by a host attachment reference. The store resolves the reference
server-side (routes/storage.py); this module turns the resolved attachment
into a bounded snapshot of the captured bytes, so no caller ever holds or
sees a server path.
"""

import hashlib
import tempfile
from pathlib import Path

from django.conf import settings

from .enums import CONNECTION_LOCAL
from .storage import Attachment, AttachmentError, get_attachment_store, host_submission_key


class SourceUnavailable(ValueError):
    pass


def resolve_source_attachment(submission) -> Attachment:
    """Resolve the connected file's host attachment reference, server-side."""
    if submission.connection_mode != CONNECTION_LOCAL:
        raise SourceUnavailable("Selected local source revision is unavailable")
    if not submission.attachment_owner or not submission.source_attachment_ref:
        raise SourceUnavailable("Selected local source revision is unavailable")
    store = get_attachment_store()
    return store.resolve(
        owner=submission.attachment_owner,
        reference=submission.source_attachment_ref,
        submission_key=host_submission_key(submission.surface, submission.host_object_id),
        expected_sha256=submission.source_sha256 or None,
        expected_size_bytes=submission.source_size_bytes,
    )


def resolve_metadata_attachment(submission) -> Attachment:
    """Resolve the detached metadata document's host attachment reference."""
    if not submission.attachment_owner or not submission.metadata_attachment_ref:
        raise SourceUnavailable("Selected metadata document revision is unavailable")
    store = get_attachment_store()
    return store.resolve(
        owner=submission.attachment_owner,
        reference=submission.metadata_attachment_ref,
        submission_key=host_submission_key(submission.surface, submission.host_object_id),
        expected_sha256=submission.metadata_sha256 or None,
        expected_size_bytes=submission.metadata_size_bytes,
    )


def resolve_context_attachment(submission) -> Attachment:
    """Resolve the context file's host attachment reference."""
    if not submission.attachment_owner or not submission.context_attachment_ref:
        raise SourceUnavailable("Selected context revision is unavailable")
    store = get_attachment_store()
    return store.resolve(
        owner=submission.attachment_owner,
        reference=submission.context_attachment_ref,
        submission_key=host_submission_key(submission.surface, submission.host_object_id),
        expected_sha256=submission.context_sha256 or None,
        expected_size_bytes=submission.context_size_bytes,
    )


def _snapshot(path: str, expected_sha256: str, expected_size: int, label: str):
    """Return a caller-owned snapshot of the captured revision, never a live path."""
    limit = getattr(settings, "FHJ_DEMO_MAX_SOURCE_BYTES", 64 * 1024 * 1024)
    snapshot = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                size += len(chunk)
                if size > limit:
                    raise SourceUnavailable(
                        f"Selected {label} exceeds the local demo size limit"
                    )
                digest.update(chunk)
                snapshot.write(chunk)
        if size != expected_size or digest.hexdigest() != expected_sha256.lower():
            raise SourceUnavailable(f"Selected {label} revision has changed")
        snapshot.seek(0)
        return snapshot
    except Exception as exc:
        snapshot.close()
        if isinstance(exc, SourceUnavailable):
            raise
        raise SourceUnavailable(
            f"Selected {label} revision is unavailable"
        ) from exc


def source_snapshot(submission):
    """Return a caller-owned snapshot of the selected revision, never a live path."""
    try:
        attachment = resolve_source_attachment(submission)
    except AttachmentError as exc:
        raise SourceUnavailable(str(exc)) from exc
    return _snapshot(
        attachment.path,
        submission.source_sha256,
        submission.source_size_bytes,
        "source",
    )


def _carrier_suffix(filename: str) -> str:
    """The suffixes of a recorded file name, so the format stays inferable.

    The shared report infers the carrier format from the file suffix, so a
    compressed carrier keeps every suffix it was recorded with.
    """
    suffixes = "".join(Path(filename).suffixes)
    if len(suffixes) > 32 or "/" in suffixes or "\\" in suffixes:
        return ""
    return suffixes


def staged_attachment(
    attachment,
    *,
    expected_sha256: str,
    expected_size: int,
    label: str,
):
    """Stage the verified bytes under the host-recorded file name.

    The shared report infers the carrier format from the file suffix, so the
    staged copy keeps the suffix the host recorded when it ingested the
    attachment. The store path itself never leaves the server.
    """
    suffix = _carrier_suffix(attachment.filename)
    staged = tempfile.NamedTemporaryFile(prefix="fhj-attachment-", suffix=suffix)
    try:
        with _snapshot(attachment.path, expected_sha256, expected_size, label) as snapshot:
            staged.write(snapshot.read())
        staged.flush()
        staged.seek(0)
    except Exception:
        staged.close()
        raise
    return staged


def staged_capture(path: str, *, filename: str, expected_sha256: str, expected_size: int):
    """Stage host-managed captured bytes under the recorded file name.

    The externally selected file keeps the suffix the repository recorded, so
    the shared report can infer the carrier format from the staged copy.
    """
    suffix = _carrier_suffix(filename)
    staged = tempfile.NamedTemporaryFile(prefix="fhj-capture-", suffix=suffix)
    try:
        with _snapshot(path, expected_sha256, expected_size, "external capture") as snapshot:
            staged.write(snapshot.read())
        staged.flush()
        staged.seek(0)
    except Exception:
        staged.close()
        raise
    return staged


def metadata_snapshot(submission):
    """Return a caller-owned snapshot of the detached metadata document.

    The document is captured with the same bound and identity check as the
    connected source, so a changed document is refused instead of displayed.
    """
    try:
        attachment = resolve_metadata_attachment(submission)
    except AttachmentError as exc:
        raise SourceUnavailable(str(exc)) from exc
    return _snapshot(
        attachment.path,
        submission.metadata_sha256,
        submission.metadata_size_bytes,
        "metadata document",
    )


def context_snapshot(submission):
    """Return a caller-owned snapshot of the context file."""
    try:
        attachment = resolve_context_attachment(submission)
    except AttachmentError as exc:
        raise SourceUnavailable(str(exc)) from exc
    return _snapshot(
        attachment.path,
        submission.context_sha256,
        submission.context_size_bytes,
        "context",
    )

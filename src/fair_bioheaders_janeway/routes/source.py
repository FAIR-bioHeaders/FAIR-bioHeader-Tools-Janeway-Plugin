# MPL-2.0
"""Capture bounded, identity-checked local demo attachments before use."""

import hashlib
import tempfile

from django.conf import settings

from .enums import CONNECTION_LOCAL


class SourceUnavailable(ValueError):
    pass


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
    if (
        submission.connection_mode != CONNECTION_LOCAL
        or not submission.source_path
        or not submission.source_object_id
        or not submission.source_revision_id
        or not submission.source_sha256
        or submission.source_size_bytes is None
    ):
        raise SourceUnavailable("Selected local source revision is unavailable")
    return _snapshot(
        submission.source_path,
        submission.source_sha256,
        submission.source_size_bytes,
        "source",
    )


def metadata_snapshot(submission):
    """Return a caller-owned snapshot of the detached metadata document.

    The document is captured with the same bound and identity check as the
    connected source, so a changed document is refused instead of displayed.
    """
    if (
        not submission.metadata_path
        or not submission.metadata_object_id
        or not submission.metadata_revision_id
        or not submission.metadata_sha256
        or submission.metadata_size_bytes is None
    ):
        raise SourceUnavailable("Selected metadata document revision is unavailable")
    return _snapshot(
        submission.metadata_path,
        submission.metadata_sha256,
        submission.metadata_size_bytes,
        "metadata document",
    )

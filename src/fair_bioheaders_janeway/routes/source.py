# MPL-2.0
"""Capture bounded, identity-checked local demo attachments before use."""

import hashlib
import tempfile

from django.conf import settings

from .enums import CONNECTION_LOCAL


class SourceUnavailable(ValueError):
    pass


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
    limit = getattr(settings, "FHJ_DEMO_MAX_SOURCE_BYTES", 64 * 1024 * 1024)
    snapshot = tempfile.SpooledTemporaryFile(max_size=1024 * 1024)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(submission.source_path, "rb") as source:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                size += len(chunk)
                if size > limit:
                    raise SourceUnavailable(
                        "Selected source exceeds the local demo size limit"
                    )
                digest.update(chunk)
                snapshot.write(chunk)
        if (
            size != submission.source_size_bytes
            or digest.hexdigest() != submission.source_sha256
        ):
            raise SourceUnavailable("Selected source revision has changed")
        snapshot.seek(0)
        return snapshot
    except Exception as exc:
        snapshot.close()
        if isinstance(exc, SourceUnavailable):
            raise
        raise SourceUnavailable(
            "Selected local source revision is unavailable"
        ) from exc

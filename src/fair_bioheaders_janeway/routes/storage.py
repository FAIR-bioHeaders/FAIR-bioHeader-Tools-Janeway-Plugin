# MPL-2.0
"""Host-owned attachment boundary for local connected files.

Submission values never carry a filesystem path. A connected file, a detached
metadata document and a context file are addressed by an opaque *storage
reference* that only the host-owned store understands. The store resolves a
reference server-side to bytes inside a server-controlled root and binds the
resolution to

- the **namespace**: a server-generated owner token, so no submission value can
  choose which namespace it reads from,
- the **revision**: the byte identity the store recorded when it ingested the
  attachment, compared with the identity captured on the submission,
- the **actor**: the account that ingested the attachment.

This is a bounded local adapter, not a production storage integration. A
Janeway deployment plugs its own store in through ``FHJ_ATTACHMENT_STORE``; the
remaining integration gate is documented in docs/attachment-boundary.md.
"""

from __future__ import annotations

import abc
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from django.conf import settings
from django.utils.module_loading import import_string

try:  # pragma: no cover - POSIX only
    import fcntl
except ImportError:  # pragma: no cover - the lock degrades to a no-op
    fcntl = None  # type: ignore[assignment]

# A storage reference is a single path component with a conservative
# character set. Separators, traversal segments and absolute paths cannot
# satisfy it, so a reference is never usable as a path.
_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
# The manifest lives in its own sub-directory, so an attachment reference can
# never name it. The name is refused as well, because a case-insensitive
# filesystem would let "MANIFEST.JSON" reach the same file.
MANIFEST_DIRECTORY = ".store"
MANIFEST_NAME = "manifest.json"
RESERVED_REFERENCES = {MANIFEST_NAME.casefold(), MANIFEST_DIRECTORY.casefold()}
DEFAULT_MAX_BYTES = 64 * 1024 * 1024


class AttachmentError(ValueError):
    """The attachment could not be used."""


class AttachmentStoreUnavailable(AttachmentError):
    """No host attachment store is configured or reachable."""


class AttachmentRefused(AttachmentError):
    """The reference is not acceptable, or resolves outside the store."""


class AttachmentNotFound(AttachmentError):
    """No attachment is registered under that reference."""


class AttachmentIntegrityError(AttachmentError):
    """The stored bytes no longer match the captured revision."""


@dataclass(frozen=True)
class Attachment:
    """A resolved, host-owned attachment.

    ``path`` is the server-resolved location. It is never rendered, never
    stored on a submission and never returned to a client.

    ``submission_key`` is the host's identity of the submission the attachment
    belongs to. It binds the namespace to one host submission, so a namespace
    cannot be reused for another submission.
    """

    owner: str
    reference: str
    filename: str
    path: str
    sha256: str
    size_bytes: int
    registered_by: str
    media_type: str = ""
    submission_key: str = ""


def safe_component(value: str, label: str) -> str:
    """Validate one path component of a storage reference.

    A reference is a single component with a conservative character set, so it
    can never be an absolute path, a traversal segment or a nested path.
    """
    if not isinstance(value, str) or not value:
        raise AttachmentRefused(f"the {label} reference is empty")
    if "\x00" in value:
        raise AttachmentRefused(f"the {label} reference contains a NUL byte")
    if not _COMPONENT.match(value):
        raise AttachmentRefused(f"the {label} reference is not an acceptable storage reference")
    if value in {".", ".."} or value.startswith("."):
        raise AttachmentRefused(f"the {label} reference is not an acceptable storage reference")
    if value.casefold() in RESERVED_REFERENCES:
        raise AttachmentRefused(f"the {label} reference is reserved by the store")
    return value


def host_submission_key(surface: str, host_object_id: str) -> str:
    """The host identity of the submission an attachment belongs to.

    The key binds an attachment namespace to one host submission, so a
    namespace cannot be reused for a different submission. It is derived from
    the host-assigned submission identity, never from a submitted file.
    """
    if not isinstance(surface, str) or not surface:
        raise AttachmentRefused("the host submission identity is incomplete")
    if not isinstance(host_object_id, str) or not host_object_id:
        raise AttachmentRefused("the host submission identity is incomplete")
    return f"{surface}:{host_object_id}"


def _is_within(candidate: Path, root: Path) -> bool:
    """True when ``candidate`` is ``root`` or lives under it."""
    try:
        candidate.relative_to(root)
    except ValueError:
        return False
    return True


class AttachmentStore(abc.ABC):
    """The contract a host storage adapter implements.

    ``register`` is the host's ingestion step: it takes the bytes the host
    received and returns the reference the plugin may be given. ``resolve`` is
    the plugin's only way to reach those bytes, and it is server-side.
    """

    @abc.abstractmethod
    def new_owner(self) -> str:
        """Return a fresh server-generated namespace token."""

    @abc.abstractmethod
    def register(
        self,
        *,
        owner: str,
        reference: str,
        actor_id: str,
        submission_key: str,
        upload_path: str,
        filename: str | None = None,
        media_type: str = "",
    ) -> Attachment:
        """Ingest host-provided bytes and record them under a reference."""

    @abc.abstractmethod
    def resolve(
        self,
        *,
        owner: str,
        reference: str,
        submission_key: str,
        expected_sha256: str | None = None,
        expected_size_bytes: int | None = None,
    ) -> Attachment:
        """Resolve a reference to its stored bytes, server-side."""


class LocalAttachmentStore(AttachmentStore):
    """A filesystem adapter that keeps attachments under a controlled root.

    The root is server-configured. Attachments live in a per-owner namespace
    directory; a reference is a single component, and the resolved file must be
    a regular file that stays inside its namespace after symlink resolution.
    """

    def __init__(self, root: str, *, max_bytes: int = DEFAULT_MAX_BYTES):
        self.root = Path(root).expanduser().resolve()
        self.max_bytes = int(max_bytes)

    # -- helpers ---------------------------------------------------------
    def _namespace(self, owner: str) -> Path:
        owner = safe_component(owner, "owner")
        directory = self.root / owner
        if directory.is_symlink():
            # A namespace must be a real directory: a symlink could make two
            # namespaces share one directory.
            raise AttachmentRefused("the attachment namespace is a symbolic link")
        real = Path(os.path.realpath(directory))
        if not _is_within(real, self.root):
            raise AttachmentRefused("the attachment namespace resolves outside the store root")
        return real

    def _manifest_directory(self, directory: Path) -> Path:
        return directory / MANIFEST_DIRECTORY

    def _manifest_path(self, directory: Path) -> Path:
        return self._manifest_directory(directory) / MANIFEST_NAME

    def _read_manifest(self, directory: Path) -> dict:
        path = self._manifest_path(directory)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise AttachmentStoreUnavailable(
                f"the attachment manifest for this namespace is unreadable: {type(exc).__name__}"
            ) from exc
        if not isinstance(data, dict):
            raise AttachmentStoreUnavailable("the attachment manifest is malformed")
        return data

    def _write_manifest(self, directory: Path, manifest: dict) -> None:
        store_dir = self._manifest_directory(directory)
        if store_dir.is_symlink():
            raise AttachmentRefused("the attachment manifest directory is a symbolic link")
        store_dir.mkdir(mode=0o700, exist_ok=True)
        path = self._manifest_path(directory)
        tmp = store_dir / f".manifest-{uuid.uuid4().hex}.part"
        try:
            tmp.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                tmp.unlink()

    def _namespace_lock(self, directory: Path):
        """Serialize the manifest read-modify-write for one namespace.

        Without the lock, two concurrent registrations into the same namespace
        could each read the manifest before either wrote it, and the second
        write would discard the first registration.
        """
        store_dir = self._manifest_directory(directory)
        store_dir.mkdir(mode=0o700, exist_ok=True)
        lock_path = store_dir / "namespace.lock"
        if fcntl is None:  # pragma: no cover - POSIX only
            return None
        handle = lock_path.open("a+")
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except Exception:  # pragma: no cover - locking is best effort
            handle.close()
            return None
        return handle

    def _stored_path(self, owner: str, reference: str) -> Path:
        directory = self._namespace(owner)
        path = directory / safe_component(reference, "attachment")
        real = Path(os.path.realpath(path))
        if not _is_within(real, directory):
            raise AttachmentRefused("the attachment reference resolves outside its namespace")
        if path.is_symlink():
            raise AttachmentRefused("the attachment is a symbolic link")
        if not real.is_file():
            raise AttachmentNotFound("the attachment file is missing")
        return real

    # -- contract --------------------------------------------------------
    def new_owner(self) -> str:
        return uuid.uuid4().hex

    def register(
        self,
        *,
        owner: str,
        reference: str,
        actor_id: str,
        submission_key: str,
        upload_path: str,
        filename: str | None = None,
        media_type: str = "",
    ) -> Attachment:
        owner = safe_component(owner, "owner")
        reference = safe_component(reference, "attachment")
        if not isinstance(actor_id, str) or not actor_id:
            # The registering account is part of the binding: an attachment
            # without one could not be authorized later.
            raise AttachmentRefused("the attachment must record the account that ingested it")
        if not isinstance(submission_key, str) or not submission_key:
            # The namespace is bound to one host submission.
            raise AttachmentRefused("the attachment must record the host submission it belongs to")
        upload = Path(upload_path)
        if not upload.is_file():
            raise AttachmentNotFound("the uploaded file is missing")

        self.root.mkdir(parents=True, exist_ok=True)
        directory = self.root / owner
        if directory.is_symlink():
            raise AttachmentRefused("the attachment namespace is a symbolic link")
        directory.mkdir(mode=0o700, exist_ok=True)
        real_dir = Path(os.path.realpath(directory))
        if not _is_within(real_dir, self.root):
            raise AttachmentRefused("the attachment namespace resolves outside the store root")

        # The namespace manifest is read before anything is written: two
        # references that differ only in case would share one file on a
        # case-insensitive filesystem, so the second one is refused. The read
        # and the write are serialized, so a concurrent registration cannot
        # discard this one.
        lock = self._namespace_lock(real_dir)
        try:
            manifest = self._read_manifest(real_dir)
            folded = reference.casefold()
            for existing in manifest:
                if existing.casefold() == folded and existing != reference:
                    raise AttachmentRefused(
                        "the attachment reference differs only in case from a stored attachment"
                    )

            digest = hashlib.sha256()
            size = 0
            target = real_dir / reference
            # A fixed-length temporary name: a long reference would exceed the
            # component limit of the filesystem.
            tmp = real_dir / f".ingest-{uuid.uuid4().hex}.part"
            try:
                with upload.open("rb") as source, tmp.open("wb") as sink:
                    for chunk in iter(lambda: source.read(1024 * 1024), b""):
                        size += len(chunk)
                        if size > self.max_bytes:
                            raise AttachmentRefused("the attachment exceeds the store size limit")
                        digest.update(chunk)
                        sink.write(chunk)
                os.replace(tmp, target)
            except Exception:
                if tmp.exists():
                    tmp.unlink()
                raise
            finally:
                if tmp.exists():
                    tmp.unlink()

            record = {
                "filename": filename or upload.name,
                "media_type": media_type or "",
                "registered_by": actor_id,
                "submission_key": submission_key,
                "sha256": digest.hexdigest(),
                "size_bytes": size,
            }
            manifest[reference] = record
            self._write_manifest(real_dir, manifest)
        finally:
            if lock is not None:
                lock.close()
        return Attachment(
            owner=owner,
            reference=reference,
            filename=record["filename"],
            path=str(target),
            sha256=record["sha256"],
            size_bytes=record["size_bytes"],
            registered_by=record["registered_by"],
            media_type=record["media_type"],
            submission_key=record.get("submission_key", ""),
        )

    def resolve(
        self,
        *,
        owner: str,
        reference: str,
        submission_key: str,
        expected_sha256: str | None = None,
        expected_size_bytes: int | None = None,
    ) -> Attachment:
        owner = safe_component(owner, "owner")
        reference = safe_component(reference, "attachment")
        directory = self._namespace(owner)
        record = self._read_manifest(directory).get(reference)
        if not isinstance(record, dict):
            raise AttachmentNotFound("the attachment reference is not registered in this namespace")
        # The namespace belongs to one host submission: a reference may not be
        # used for a different submission.
        registered_for = str(record.get("submission_key", ""))
        if not submission_key or registered_for != submission_key:
            raise AttachmentRefused(
                "the attachment belongs to a different host submission"
            )
        path = self._stored_path(owner, reference)
        if expected_sha256 and str(record.get("sha256", "")).lower() != expected_sha256.lower():
            raise AttachmentIntegrityError(
                "the stored attachment no longer matches the captured revision"
            )
        if expected_size_bytes is not None and record.get("size_bytes") != expected_size_bytes:
            raise AttachmentIntegrityError(
                "the stored attachment no longer matches the captured revision"
            )
        return Attachment(
            owner=owner,
            reference=reference,
            filename=str(record.get("filename", reference)),
            path=str(path),
            sha256=str(record.get("sha256", "")),
            size_bytes=int(record.get("size_bytes", 0)),
            registered_by=str(record.get("registered_by", "")),
            media_type=str(record.get("media_type", "")),
            submission_key=registered_for,
        )


def get_attachment_store() -> AttachmentStore:
    """Return the configured host attachment store.

    A deployment may plug in its own adapter with ``FHJ_ATTACHMENT_STORE``. The
    bundled local adapter is used otherwise and requires ``FHJ_ATTACHMENT_ROOT``
    to name a server-controlled directory.
    """
    factory_path = getattr(settings, "FHJ_ATTACHMENT_STORE", "")
    if factory_path:
        factory = import_string(factory_path)
        return factory()
    root = getattr(settings, "FHJ_ATTACHMENT_ROOT", "")
    if not root:
        raise AttachmentStoreUnavailable(
            "no host attachment store is configured (FHJ_ATTACHMENT_ROOT)"
        )
    max_bytes = int(getattr(settings, "FHJ_ATTACHMENT_MAX_BYTES", DEFAULT_MAX_BYTES))
    return LocalAttachmentStore(root, max_bytes=max_bytes)

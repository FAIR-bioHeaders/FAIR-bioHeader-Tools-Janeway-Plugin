# MPL-2.0
"""Exact external-file selection for #16 (bounded local slice).

A submission must identify an exact external resource; resolving a DOI or
INSDC accession is NOT verification. This module implements deterministic
selection against **local repository-response fixtures only**:

- ``FixtureRepository`` reads a local ``records.json`` mapping submitted
  identifiers to repository record responses, plus local fixture byte files.
  It performs no network access and implements no URL downloader.
- ``select_file`` requires an explicit choice when a record/version contains
  multiple eligible files, rejects ambiguous versions and missing files, and
  rejects archive-member selection with an accurate unsupported result
  (member extraction is outside this slice).
- ``capture_fixture_bytes`` copies the selected fixture file into a
  plugin-owned capture directory with a size bound and path confinement, and
  reports the OBSERVED byte identity. "selected", "downloaded" (captured) and
  "byte-verified" (observed digest equals the repository-recorded digest) are
  distinct states; none of them is FH schema verification.

Shared FH semantics (schema/integrity) stay in the installed Tools-Python /
Rust worker path; this module only establishes exact resource identity and
observed-byte identity. Live DOI/INSDC providers are NOT implemented and no
live-provider compatibility is implied.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

PROVIDER_LOCAL_FIXTURE = "local-fixture"

# Error kinds (accurate, fail-closed; never a silent default choice).
KIND_INVALID_IDENTIFIER = "invalid_identifier"
KIND_UNSUPPORTED_PROVIDER = "unsupported_provider"
KIND_RECORD_UNAVAILABLE = "record_unavailable"
KIND_VERSION_AMBIGUOUS = "version_ambiguous"
KIND_VERSION_NOT_FOUND = "version_not_found"
KIND_AMBIGUOUS_SELECTION = "ambiguous_selection"
KIND_MISSING_FILE = "missing_file"
KIND_UNSUPPORTED_ARCHIVE_MEMBER = "unsupported_archive_member"
KIND_CAPTURE_UNAVAILABLE = "capture_unavailable"
KIND_CAPTURE_LIMIT = "capture_limit_exceeded"

_DOI_BARE = re.compile(r"^10\.\d{4,9}/\S+$")
_INSDC_ACCESSION = re.compile(r"^[A-Z]{1,6}_?[0-9]{4,12}(\.[0-9]+)?$", re.IGNORECASE)


class ExternalSelectionError(ValueError):
    """Selection failed with an accurate kind; callers record it fail-closed."""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"{kind}: {detail}")
        self.kind = kind
        self.detail = detail


@dataclass(frozen=True)
class ParsedIdentifier:
    raw: str          # submitted identifier, preserved verbatim
    kind: str         # "doi" | "insdc"
    normalized: str   # bare DOI / accession for fixture lookup
    version: str | None  # INSDC accession version when present


def parse_identifier(raw: str) -> ParsedIdentifier:
    """Parse a DOI or INSDC accession WITHOUT resolving it.

    The submitted string is preserved verbatim; normalization only strips a
    DOI resolver prefix for lookup. Unknown schemes/identifiers are rejected
    as unsupported rather than fetched.
    """
    if not raw or not raw.strip():
        raise ExternalSelectionError(KIND_INVALID_IDENTIFIER, "empty identifier")
    value = raw.strip()
    lowered = value.lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/"):
        if lowered.startswith(prefix):
            value = value[len(prefix):]
            break
    else:
        if "://" in value:
            raise ExternalSelectionError(
                KIND_UNSUPPORTED_PROVIDER,
                "only DOI and INSDC identifiers are supported in this slice; no URL retrieval is implemented",
            )
    if _DOI_BARE.match(value):
        return ParsedIdentifier(raw=raw, kind="doi", normalized=value, version=None)
    if _INSDC_ACCESSION.match(value):
        version = None
        normalized = value
        if "." in value:
            normalized, version = value.rsplit(".", 1)
        return ParsedIdentifier(raw=raw, kind="insdc", normalized=normalized, version=version)
    raise ExternalSelectionError(KIND_INVALID_IDENTIFIER, f"not a DOI or INSDC accession: {raw!r}")


class FixtureRepository:
    """Deterministic local repository-response fixtures. No network access.

    Layout under ``root``:
      records.json          { "<identifier>": { record response }, ... }
      files/<record_id>/<version>/<file name>   fixture bytes

    A record response carries: provider ("local-fixture"), record_id,
    version (single) or versions (list), and files: [{name, size_bytes,
    sha256, media_type?, archive?, members?}]. Only the local-fixture provider
    is supported; anything else is an accurate unsupported result.
    """

    def __init__(self, root: str | os.PathLike):
        self.root = Path(root).resolve()
        self._records_path = self.root / "records.json"

    def resolve(self, identifier: ParsedIdentifier) -> dict:
        if not self._records_path.is_file():
            raise ExternalSelectionError(KIND_RECORD_UNAVAILABLE, "fixture records.json not present")
        try:
            records = json.loads(self._records_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ExternalSelectionError(KIND_RECORD_UNAVAILABLE, f"fixture records unreadable: {exc}") from exc
        record = records.get(identifier.raw) or records.get(identifier.normalized)
        if record is None:
            raise ExternalSelectionError(
                KIND_RECORD_UNAVAILABLE, f"no fixture record for identifier {identifier.raw!r}"
            )
        provider = record.get("provider")
        if provider != PROVIDER_LOCAL_FIXTURE:
            raise ExternalSelectionError(
                KIND_UNSUPPORTED_PROVIDER,
                f"provider {provider!r} is not implemented; only deterministic local fixtures are supported",
            )
        if not record.get("record_id"):
            raise ExternalSelectionError(KIND_RECORD_UNAVAILABLE, "fixture record lacks record_id")
        return record


@dataclass(frozen=True)
class SelectedExternal:
    identifier_raw: str
    identifier_kind: str
    record_id: str
    version: str
    file_name: str
    size_bytes: int
    sha256: str
    media_type: str
    is_archive: bool


def _record_versions(record: dict) -> list[str]:
    versions = record.get("versions")
    if versions is None:
        single = record.get("version")
        versions = [single] if single else []
    return [str(v) for v in versions]


def _files_for_version(record: dict, version: str) -> list[dict]:
    if "versions" in record and isinstance(record.get("files_by_version"), dict):
        return list(record["files_by_version"].get(version, []))
    return list(record.get("files", []))


def select_file(
    record: dict,
    identifier: ParsedIdentifier,
    *,
    selected_file: str | None = None,
    selected_version: str | None = None,
    selected_member: str | None = None,
) -> SelectedExternal:
    """Require an unambiguous exact file/version selection.

    Never silently chooses the first attachment or the latest version.
    Archive-member selection is rejected with an accurate unsupported result;
    member extraction is outside this slice.
    """
    if selected_member:
        raise ExternalSelectionError(
            KIND_UNSUPPORTED_ARCHIVE_MEMBER,
            "archive-member selection/extraction is not implemented in this slice; "
            "select a concrete whole file or choose a different resource",
        )
    versions = _record_versions(record)
    if not versions:
        raise ExternalSelectionError(KIND_RECORD_UNAVAILABLE, "fixture record has no version identity")
    version = selected_version or identifier.version
    if version is None:
        if len(versions) > 1:
            raise ExternalSelectionError(
                KIND_VERSION_AMBIGUOUS,
                f"record {record['record_id']} has multiple versions {versions}; an explicit version is required",
            )
        version = versions[0]
    if version not in versions:
        raise ExternalSelectionError(
            KIND_VERSION_NOT_FOUND, f"version {version!r} not present in record {record['record_id']}"
        )
    files = _files_for_version(record, version)
    if not files:
        raise ExternalSelectionError(KIND_MISSING_FILE, f"record version {version!r} has no files")
    chosen: dict | None = None
    if selected_file is not None:
        for entry in files:
            if entry.get("name") == selected_file:
                chosen = entry
                break
        if chosen is None:
            raise ExternalSelectionError(
                KIND_MISSING_FILE,
                f"selected file {selected_file!r} not present in record {record['record_id']} version {version!r}",
            )
    else:
        if len(files) > 1:
            names = [entry.get("name") for entry in files]
            raise ExternalSelectionError(
                KIND_AMBIGUOUS_SELECTION,
                f"record version {version!r} has multiple eligible files {names}; an explicit file selection is required",
            )
        chosen = files[0]
    name = chosen.get("name")
    sha = (chosen.get("sha256") or "").lower()
    size = chosen.get("size_bytes")
    if not name or not sha or size is None:
        raise ExternalSelectionError(KIND_RECORD_UNAVAILABLE, "fixture file entry lacks name/sha256/size identity")
    return SelectedExternal(
        identifier_raw=identifier.raw,
        identifier_kind=identifier.kind,
        record_id=str(record["record_id"]),
        version=str(version),
        file_name=str(name),
        size_bytes=int(size),
        sha256=sha,
        media_type=str(chosen.get("media_type") or ""),
        is_archive=bool(chosen.get("archive")),
    )


def fixture_file_path(root: str | os.PathLike, selected: SelectedExternal) -> Path:
    """Resolve the fixture byte path with confinement to the fixture root."""
    base = Path(root).resolve()
    candidate = (base / "files" / selected.record_id / selected.version / selected.file_name).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise ExternalSelectionError(KIND_CAPTURE_UNAVAILABLE, "fixture file path escapes the fixture root") from exc
    if not candidate.is_file():
        raise ExternalSelectionError(KIND_CAPTURE_UNAVAILABLE, f"fixture bytes for {selected.file_name!r} are not present")
    return candidate


def capture_fixture_bytes(
    root: str | os.PathLike,
    selected: SelectedExternal,
    capture_dir: str | os.PathLike,
    *,
    limit_bytes: int,
) -> tuple[str, str, int]:
    """Copy the selected fixture bytes into a plugin-owned capture directory.

    Returns (capture_path, observed_sha256, observed_size). This is the
    "downloaded" state for the local-fixture slice: bytes captured from a
    deterministic local fixture, NOT from a live provider. The observed
    identity is reported separately from the repository-recorded identity so
    "byte-verified" remains a distinct comparison.

    Each capture allocates an EXCLUSIVE private file (mkstemp): distinct
    selections can never share or overwrite a capture path, and failure
    cleanup removes only the newly allocated file, never an earlier capture.
    Destination-setup failures are translated to ExternalSelectionError so the
    service records them fail-closed.
    """
    source = fixture_file_path(root, selected)
    dest_dir = Path(capture_dir).resolve()
    dest_path: Path | None = None
    digest = hashlib.sha256()
    size = 0
    try:
        dest_dir.mkdir(parents=True, exist_ok=True)
        prefix = re.sub(r"[^A-Za-z0-9._-]", "_", f"{selected.record_id}_{selected.version}_{selected.file_name}")[:80]
        # Preserve the original extension(s) so shared format classification of
        # the captured bytes keeps working; mkstemp guarantees an exclusive path.
        suffix = "".join(Path(selected.file_name).suffixes) or ".capture"
        # Open the source first: if it cannot be opened, no temp file is
        # allocated; if allocation succeeds, the fd is closed on any failure
        # before os.fdopen takes ownership (no fd leak on the error path).
        with open(source, "rb") as src:
            fd, dest_name = tempfile.mkstemp(prefix=f"{prefix}_", suffix=suffix, dir=str(dest_dir))
            dest_path = Path(dest_name)
            try:
                out = os.fdopen(fd, "wb")
            except OSError:
                os.close(fd)
                raise
            with out:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    size += len(chunk)
                    if size > limit_bytes:
                        raise ExternalSelectionError(
                            KIND_CAPTURE_LIMIT, f"selected fixture file exceeds the capture limit ({limit_bytes} bytes)"
                        )
                    digest.update(chunk)
                    out.write(chunk)
    except ExternalSelectionError:
        if dest_path is not None:
            dest_path.unlink(missing_ok=True)
        raise
    except OSError as exc:
        if dest_path is not None:
            dest_path.unlink(missing_ok=True)
        raise ExternalSelectionError(KIND_CAPTURE_UNAVAILABLE, f"fixture capture failed: {exc}") from exc
    return str(dest_path), digest.hexdigest(), size


def byte_identity_matches(selected: SelectedExternal, observed_sha256: str, observed_size: int) -> bool:
    """Observed-byte identity comparison (not FH schema verification)."""
    return observed_sha256.lower() == selected.sha256.lower() and observed_size == selected.size_bytes

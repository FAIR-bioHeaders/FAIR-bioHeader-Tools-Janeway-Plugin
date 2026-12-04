# MPL-2.0
"""Shared FH* record access for the Janeway article and verification layers.

Every FH* operation performed here is executed by the installed Tools-Python
package (``fair-bioheaders``). This module only chooses the shared entry point,
feeds it the captured bytes and reports its outcome; it implements no FH* rule of
its own (no checksum algorithm, no schema validator, no header parser, no
exporter).

Boundary: this is the Janeway-facing adapter to the shared core. When the Rust
engine is active the shared package routes the corresponding read paths through
it; the shared writers and microdata stay in Python.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Iterable, Iterator

from bioheaders import cli
from bioheaders import fhr as fhr_record
from bioheaders import metadata as shared_metadata


class RecordError(ValueError):
    """The approved record could not be read or validated by shared code."""


def sha256_file(path: str | Path) -> tuple[str, int]:
    """Return the SHA-256 digest and size of a file's exact bytes."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def read_record(path: str | Path, format_name: str | None = None) -> fhr_record:
    """Read a metadata document or a carrier's embedded header through shared code.

    The shared reader detects the format from the file suffix, so the same call
    covers a detached YAML/JSON metadata document and a carrier with an embedded
    FH* header.
    """
    try:
        return cli.read_metadata(str(path), format_name=format_name)
    except Exception as exc:  # shared code rejected the bytes
        raise RecordError(f"shared reader rejected {Path(path).name}: {exc}") from exc


def read_record_stream(stream: Any, format_name: str) -> fhr_record:
    """Read a record from an already captured byte stream through shared code.

    The caller supplies the captured bytes (an identity-checked snapshot), so
    the shared reader never touches a live path.
    """
    try:
        return cli.read_metadata("", content=stream, format_name=format_name)
    except Exception as exc:
        raise RecordError(f"shared reader rejected the captured revision: {exc}") from exc


def record_values(record: fhr_record) -> dict[str, Any]:
    """Return a record's values as a plain mapping."""
    return dict(record.__dict__)


def validate_values(values: dict[str, Any]) -> tuple[str, str]:
    """Validate approved values with the shared validators.

    A record that carries a file-bound checksum is validated by the shared
    schema validator, which also checks the checksum's canonical encoding. A
    record without a file-bound checksum (a bare metadata document) is validated
    by the shared metadata checker, which validates a copy with a stand-in
    value. Both are shared validators.
    """
    if not isinstance(values, dict) or not values:
        return "fail", "no approved metadata values to validate"
    try:
        if "checksum" in values:
            fhr_record(**values).fhr_validate()
            return "pass", "schema and checksum encoding valid (shared validator)"
        shared_metadata.check_record(values)
        return "pass", "schema valid (shared metadata checker; no file-bound checksum)"
    except Exception as exc:
        return "fail", f"shared validation failed: {exc}"


def carrier_kind(path: str | Path) -> str:
    """Return the shared carrier kind for a file ('fasta', 'gfa', 'gff3')."""
    try:
        return cli.file_format(str(path))
    except Exception as exc:
        raise RecordError(f"shared code cannot classify {Path(path).name}: {exc}") from exc


def kind_for_filename(filename: str) -> str:
    """Return the shared kind for a stored attachment's filename.

    The filename is the one the host recorded when it ingested the
    attachment, so the classification cannot be changed by a later submission
    value.
    """
    try:
        return cli.file_format(filename)
    except Exception as exc:
        raise RecordError(f"shared code cannot classify the attachment {filename!r}: {exc}") from exc


def metadata_kind(path: str | Path) -> str:
    """Return the shared metadata-document kind for a file ('yaml', 'json')."""
    kind = carrier_kind(path)
    if kind not in {"yaml", "json", "jsonld"}:
        raise RecordError(f"{Path(path).name} is not a metadata document")
    return kind


def declared_checksum(values: dict[str, Any]) -> str:
    """Return the file-bound checksum a record declares, if any."""
    value = values.get("checksum")
    return value if isinstance(value, str) else ""


def canonical_header_bytes(values: dict[str, Any]) -> bytes:
    """Render the canonical FH* header bytes for approved values.

    The shared writer decides the rendering. The declared checksum in the
    approved values is preserved, so the rendered header keeps naming the bytes
    the values were approved for.
    """
    try:
        return fhr_record(**values).output_fasta().encode("utf-8")
    except Exception as exc:
        raise RecordError(f"shared writer rejected the approved values: {exc}") from exc


def carrier_header_bytes(content: bytes, kind: str) -> bytes:
    """Return a carrier's own FH* header bytes, unmodified.

    The shared reader identifies the header lines; the bytes are returned
    exactly as they occur in the file, so the author's original header is
    preserved. For GFF3 the leading ``##gff-version`` line is returned with the
    header block, because it precedes the FH* header in the file.
    """
    try:
        body = cli.strip_header(content, kind)
    except Exception as exc:
        raise RecordError(f"shared code could not separate the FH* header: {exc}") from exc
    header = content[: len(content) - len(body)]
    if not header:
        raise RecordError("the carrier has no FH* header block")
    return header


def file_bound_checksum(content: bytes, kind: str) -> str:
    """Recompute a carrier's file-bound FH* checksum through shared code."""
    try:
        return cli.checksum(content, kind)
    except Exception as exc:
        raise RecordError(f"shared code could not recompute the file-bound checksum: {exc}") from exc


def _chain(first: Iterable[bytes], rest: Iterable[bytes]) -> Iterator[bytes]:
    yield from first
    yield from rest


def _carrier_parts(path: str | Path, kind: str) -> tuple[bytes, Iterator[bytes]]:
    """Return the format lead and the body chunks of a carrier/data file."""
    handle = open(path, "rb")
    try:
        chunks = cli.read_chunks(handle)
        if kind == "gff3":
            lead, rest = cli.split_lead(chunks, kind)
            body = cli.strip_parts(rest, kind)
        else:
            lead, body = b"", cli.strip_parts(chunks, kind)
    except Exception:
        handle.close()
        raise
    return lead, _close_after(handle, body)


def _close_after(handle, body: Iterator[bytes]) -> Iterator[bytes]:
    try:
        yield from body
    finally:
        handle.close()


def combined_file_bound_checksum(
    values: dict[str, Any],
    data_path: str | Path,
    kind: str | None = None,
) -> str:
    """Recompute the file-bound FH* checksum of approved values over data bytes.

    The shared toolkit combines the approved values with the data bytes into the
    canonical FH* carrier and computes the file-bound checksum over it; the
    recomputed value is then read back through the shared scanner. The plugin
    only arranges the inputs: it never hashes anything itself.
    """
    kind = kind or carrier_kind(data_path)
    try:
        record = fhr_record(**values)
    except Exception as exc:
        raise RecordError(f"approved values are not a shared FH* record: {exc}") from exc
    try:
        lead, body = _carrier_parts(data_path, kind)
        header = cli.combined_header(record, body, kind, lead)
        _, body_again = _carrier_parts(data_path, kind)
        return cli.SequenceScan(_chain([header], body_again), kind).checksum()
    except Exception as exc:
        raise RecordError(f"shared code could not recompute the file-bound checksum: {exc}") from exc


def combined_file_bound_checksum_from_stream(
    stream: Any,
    values: dict[str, Any],
    kind: str,
) -> str:
    """Recompute the file-bound FH* checksum over an already captured stream.

    The caller supplies the captured bytes (an identity-checked snapshot), so
    the recomputation runs on the same revision that was captured.
    """
    try:
        record = fhr_record(**values)
    except Exception as exc:
        raise RecordError(f"approved values are not a shared FH* record: {exc}") from exc
    try:
        stream.seek(0)
        header = cli.combined_header(record, cli.strip_parts(cli.read_chunks(stream), kind), kind)
        stream.seek(0)
        body = cli.strip_parts(cli.read_chunks(stream), kind)
        return cli.SequenceScan(_chain([header], body), kind).checksum()
    except Exception as exc:
        raise RecordError(f"shared code could not recompute the file-bound checksum: {exc}") from exc

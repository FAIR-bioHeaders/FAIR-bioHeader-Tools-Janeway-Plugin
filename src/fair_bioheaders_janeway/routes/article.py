# MPL-2.0
"""Bounded local article/demo rendering for Goal 2.

This module renders a reviewable article workflow surface for a RouteSubmission:
- always-present metadata table (HTML microdata generated via Tools-Python)
- downloadable metadata export generated from the rendered table's
  machine-readable microdata (microdata -> shared Rust ``microdata_export``
  -> YAML/JSON), not from scraped visible text
- downloadable file-bound FH* header when a file is connected
- supplementary file links when data are connected
- muted "(verified)" indicator only after byte-level verification PASS

Boundaries:
- No #16 external byte verification implementation.
- No #17-complete Janeway production integration/JATS-to-HTML claim.
- No plugin-local FH semantic parser/checksum/schema/export implementation;
  table-derived YAML/JSON export uses the shared Rust ``microdata_export``
  binding (`fair_bioheaders_tools`); no silent fall back to the Python
  parser. Table rendering and file-bound header handling use Tools-Python.
- Metadata-only downloads are metadata exports, not file-bound FH* headers.
- Local filesystem paths are never rendered; connected files are served
  through the permission-checked HTTP endpoints of views.py.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from typing import Any

from bioheaders import extensions
from bioheaders import fhr as fhr_class

from . import records
from .enums import (
    CONNECTION_EXTERNAL,
    CONNECTION_LOCAL,
    CONNECTION_NONE,
    METADATA_EMBEDDED,
    METADATA_SUPPLIED,
    STATUS_PASS,
)
from .microdata import MicrodataError, parse_item_scope
from .models import RouteSubmission
from .source import (
    SourceUnavailable,
    metadata_snapshot,
    resolve_metadata_attachment,
    resolve_source_attachment,
    source_snapshot,
)
from .storage import AttachmentError


class ArticleRenderError(ValueError):
    pass


@dataclass(frozen=True)
class DownloadArtifact:
    filename: str
    media_type: str
    content: bytes
    label: str
    # Shared Rust provenance/loss/refusal reporting (metadata exports only;
    # None/empty for carrier header bytes). Served download bytes are unaffected.
    provenance: dict[str, Any] | None = None
    losses: tuple = ()
    warnings: tuple = ()


@dataclass(frozen=True)
class ArticleLinks:
    """The hrefs used by the rendered article page.

    The default builder points at the plugin's own permission-checked HTTP
    endpoints. The local demo writes real export files instead and passes
    relative file names, so the saved page works offline.
    """

    yaml_url: str = "?download=yaml"
    json_url: str = "?download=json"
    header_url: str = "?download=header"
    source_url: str = "?download=source"
    metadata_url: str = "?download=metadata"

    @staticmethod
    def for_page() -> "ArticleLinks":
        return ArticleLinks()


def _fhr_from_metadata(metadata: dict[str, Any]) -> fhr_class:
    # Use Tools-Python FHR object as the adapter surface.
    return fhr_class(**metadata)


def _embedded_values(submission: RouteSubmission, *, required: bool = True) -> dict[str, Any]:
    """Read the connected carrier's own FH* header through Tools-Python.

    The bytes come from an identity-checked snapshot of the selected source
    revision, never from a live path, and the caller's replacement payload is
    never consulted for an embedded record.
    """
    if not submission.source_attachment_ref:
        if required:
            raise ArticleRenderError("no connected carrier revision to read")
        return {}
    try:
        attachment = resolve_source_attachment(submission)
        with source_snapshot(submission) as snapshot:
            kind = records.kind_for_filename(attachment.filename)
            record = records.read_record_stream(snapshot, kind)
            values = records.record_values(record)
    except Exception as exc:
        if not required:
            # The connected file may carry no FH* header of its own; that is not
            # an error when the approved values come from somewhere else.
            return {}
        if isinstance(exc, (SourceUnavailable, records.RecordError, AttachmentError)):
            raise ArticleRenderError(str(exc)) from exc
        raise ArticleRenderError(
            "Cannot extract metadata from the selected embedded revision"
        ) from exc
    if not values and required:
        raise ArticleRenderError("the connected carrier carries no FH* header values")
    return values


def _detached_values(submission: RouteSubmission) -> dict[str, Any]:
    """Read the separately supplied metadata document through Tools-Python."""
    if not submission.metadata_attachment_ref:
        raise ArticleRenderError("no detached metadata document revision to read")
    try:
        attachment = resolve_metadata_attachment(submission)
        with metadata_snapshot(submission) as snapshot:
            kind = records.metadata_kind(attachment.filename)
            record = records.read_record_stream(snapshot, kind)
            values = records.record_values(record)
    except (SourceUnavailable, AttachmentError) as exc:
        raise ArticleRenderError(str(exc)) from exc
    except records.RecordError as exc:
        raise ArticleRenderError(str(exc)) from exc
    except Exception as exc:
        raise ArticleRenderError(
            "Cannot read the detached metadata document revision"
        ) from exc
    if not values:
        raise ArticleRenderError("the detached metadata document carries no values")
    return values


def approved_metadata(submission: RouteSubmission) -> dict[str, Any]:
    """Return the approved metadata values for the table and the downloads.

    The values are read from the revision they were approved in:
    - embedded: the connected carrier's own FH* header,
    - supplied with a detached document: that document's values,
    - supplied with a connected carrier: the carrier's own header, so the
      visible table always states the values of the verified bytes,
    - otherwise: the stored payload.
    """
    values, _note = approved_metadata_with_note(submission)
    return values


def approved_metadata_with_note(submission: RouteSubmission) -> tuple[dict[str, Any], str]:
    """Return the approved values and a note when a payload is superseded."""
    if submission.metadata_source == METADATA_EMBEDDED:
        return _embedded_values(submission), ""

    if submission.metadata_source == METADATA_SUPPLIED and submission.metadata_attachment_ref:
        return _detached_values(submission), ""

    payload = submission.generated_metadata
    if not isinstance(payload, dict) or not payload:
        raise ArticleRenderError("no approved metadata values available for table/download")

    if submission.connection_mode == CONNECTION_LOCAL and submission.source_attachment_ref:
        embedded = _embedded_values(submission, required=False)
        if embedded:
            if embedded == payload:
                return embedded, ""
            return embedded, (
                "The connected file carries its own FH* header. The table states that "
                "header, because it is the verified revision; the separately supplied "
                "payload differs from it and is not shown."
            )
    return payload, ""


def _table_values(submission: RouteSubmission) -> tuple[str, dict[str, Any], str]:
    """One shared microdata round trip defines both visible and exported values."""
    try:
        metadata, note = approved_metadata_with_note(submission)
        microdata = _fhr_from_metadata(metadata).output_microdata()
        if not isinstance(microdata, str) or "itemscope" not in microdata:
            raise ArticleRenderError("Tools-Python did not return HTML microdata")
        warning = extensions.left_out_message(metadata, "microdata")
        return microdata, metadata, "\n".join(part for part in (note, warning) if part)
    except ArticleRenderError:
        raise
    except Exception as exc:
        raise ArticleRenderError("Shared metadata conversion failed") from exc


def render_metadata_microdata_table(submission: RouteSubmission) -> str:
    """Render the always-present metadata table as labelled, accessible rows.

    The machine-readable microdata is produced by Tools-Python. The table adds
    the visible field/value rows and the accessible headers around it; the
    shared microdata stays inside the cells, so the shared parser reads the
    rendered table back to the same approved values.
    """
    microdata, _metadata, note = _table_values(submission)
    try:
        scope = parse_item_scope(microdata)
    except MicrodataError as exc:
        raise ArticleRenderError(f"Tools-Python microdata could not be read: {exc}") from exc
    if not scope.children:
        raise ArticleRenderError("Tools-Python microdata carries no properties")

    rows = "".join(
        "<tr><th scope=\"row\">"
        + html.escape(prop)
        + "</th><td>"
        + markup
        + "</td></tr>"
        for prop, markup in scope.children
    )
    note_html = f'<p class="fh-export-warning">{html.escape(note)}</p>' if note else ""
    return (
        '<section class="fh-metadata" aria-label="FAIR bioHeaders metadata">'
        "<h2>FAIR bioHeaders metadata</h2>"
        '<div class="fh-metadata-table" data-fh-approved-revision="'
        + html.escape(submission.host_revision_id)
        + '">'
        + note_html
        + '<table itemscope itemtype="'
        + html.escape(scope.itemtype, quote=True)
        + '">'
        "<caption>FH metadata fields</caption>"
        "<thead><tr>"
        '<th scope="col">Field</th><th scope="col">Value</th>'
        "</tr></thead>"
        "<tbody>"
        + rows
        + "</tbody></table></div></section>"
    )


# Table-derived export target families supported by the shared Rust API.
SUPPORTED_EXPORT_FAMILY = "FHR"


def _rust_microdata_export(table: str, fmt: str) -> dict[str, Any]:
    """Export the rendered table through the shared Rust ``microdata_export``.

    Requires the installed Rust binding (`fair_bioheaders_tools`); there is no
    silent fall back to the legacy Tools-Python `input_microdata` + `output_*`
    route. Refusals (malformed table, unsupported family/container, contradictory
    approved values, limits) propagate. Returns the full Rust result including
    document bytes, warnings, losses and provenance.
    """
    try:
        import fair_bioheaders_tools  # noqa: F401
    except Exception as exc:  # pragma: no cover - exercised by missing-runtime tests
        raise ArticleRenderError(
            "table-derived export requires the installed Rust binding "
            f"`fair_bioheaders_tools` (microdata_export); no Python fallback: {exc}"
        ) from exc
    if not hasattr(fair_bioheaders_tools, "Engine"):
        raise ArticleRenderError(  # pragma: no cover - defensive
            "installed fair_bioheaders_tools has no Engine; microdata_export unavailable"
        )
    try:
        engine = fair_bioheaders_tools.Engine()
    except Exception as exc:
        raise ArticleRenderError(
            f"could not construct the Rust microdata engine: {exc}"
        ) from exc
    microdata_export = getattr(engine, "microdata_export", None)
    if not callable(microdata_export):
        raise ArticleRenderError(
            "installed fair_bioheaders_tools Engine has no microdata_export; "
            "requires a Tools engine containing Tools #276; no Python fallback"
        )
    try:
        result = engine.microdata_export(
            table, family=SUPPORTED_EXPORT_FAMILY, format=fmt
        )
    except Exception as exc:
        raise ArticleRenderError(
            f"shared Rust microdata_export refused the rendered table: {exc}"
        ) from exc
    document = result.get("document") if isinstance(result, dict) else None
    if not isinstance(document, (bytes, bytearray)):
        raise ArticleRenderError(
            "shared Rust microdata_export returned no document bytes"
        )
    return result


def _rust_table_export(submission: RouteSubmission, fmt: str) -> dict[str, Any]:
    """Render the article table, then export it through shared Rust."""
    table = render_metadata_microdata_table(submission)
    return _rust_microdata_export(table, fmt)


def build_download_artifact(submission: RouteSubmission, fmt: str) -> DownloadArtifact:
    """Build a download from the rendered table (or the connected carrier).

    The metadata exports are generated from the machine-readable microdata of
    the table the reader sees via the shared Rust ``microdata_export`` binding
    (not by scraping visible cell text, not via the legacy Python serializer).
    The FH checksum in a file-bound header follows combine semantics; the
    metadata-only export invents no checksum. The header download is the
    connected carrier's own FH* header bytes, unmodified.
    """
    if fmt in {"yaml", "json"}:
        result = _rust_table_export(submission, fmt)
        content = bytes(result["document"])
        return DownloadArtifact(
            filename=f"fh-metadata-submission-{submission.pk}.{fmt}",
            media_type=f"application/{fmt}",
            content=content,
            label=f"Download metadata ({fmt.upper()})",
            provenance=result.get("provenance") if isinstance(result, dict) else None,
            losses=tuple(result.get("losses") or ()) if isinstance(result, dict) else (),
            warnings=tuple(result.get("warnings") or ()) if isinstance(result, dict) else (),
        )

    if fmt == "header":
        content = header_bytes(submission)
        return DownloadArtifact(
            filename=f"fh-header-submission-{submission.pk}.txt",
            media_type="text/plain",
            content=content,
            label="Download FH* header (file-bound)",
            # Honest scope (c): `fmt=header` returns the connected carrier's
            # OWN header bytes OR shared canonical rendering of approved values
            # preserving the declared checksum; NOT re-derived. Shared Rust
            # `microdata_export` powers table-derived YAML/JSON; Rust
            # `microdata_embed` is available + tested but NOT routed here.
        )

    raise ArticleRenderError(f"unsupported download format: {fmt}")


def header_bytes(submission: RouteSubmission) -> bytes:
    """Return the file-bound FH* header bytes for the connected file.

    For a carrier with an embedded header the author's own header bytes are
    returned unmodified. For a detached metadata document the shared canonical
    rendering of the approved values is returned; its checksum is the one the
    document declares for the connected data file. A metadata-only submission
    has no connected file and therefore no file-bound header.
    """
    if submission.connection_mode == CONNECTION_NONE or submission.intentionally_metadata_only:
        raise ArticleRenderError(
            "this submission has no connected file, so it has no file-bound FH* header"
        )
    if not submission.source_attachment_ref:
        raise ArticleRenderError("no connected file revision to take the header from")

    if submission.connection_mode == CONNECTION_LOCAL:
        try:
            attachment = resolve_source_attachment(submission)
            with source_snapshot(submission) as snapshot:
                content = snapshot.read()
                kind = records.kind_for_filename(attachment.filename)
                block = records.carrier_header_bytes(content, kind)
        except (SourceUnavailable, AttachmentError) as exc:
            raise ArticleRenderError(str(exc)) from exc
        except records.RecordError:
            block = b""
        if block:
            return block

    metadata = approved_metadata(submission)
    try:
        return records.canonical_header_bytes(metadata)
    except records.RecordError as exc:
        raise ArticleRenderError(str(exc)) from exc


def verification_badge_html(submission: RouteSubmission) -> str:
    """Muted (verified) link only after byte-level verification PASS.

    Metadata-only submissions never show a data-verification badge.
    Form-generated metadata cannot be presented as verified by file-only checks;
    the service enforces this fail-closed.
    """
    if (
        submission.connection_mode == CONNECTION_NONE
        or submission.intentionally_metadata_only
    ):
        return '<p class="fh-verification fh-verification-none">No data verification badge (metadata-only submission).</p>'

    # Only a real byte-level verification PASS may show the muted verified link.
    if (
        submission.verification_status == STATUS_PASS
        and submission.optional_verified_badge_allowed
        and submission.optional_verified_badge_status == STATUS_PASS
        and not submission.is_form_generated
    ):
        return (
            '<p class="fh-verification fh-verification-pass">'
            '<a class="fh-verified-link muted" href="#fh-verification-report">(verified)</a>'
            "</p>"
        )

    # Connected file but not verified-pass: show status, no verified badge.
    status = html.escape(submission.verification_status)
    detail = html.escape(submission.verification_detail or "")
    return (
        '<p class="fh-verification fh-verification-pending">'
        f'Data verification: <span class="status">{status}</span>'
        + (f' <span class="detail">{detail}</span>' if detail else "")
        + "</p>"
    )


def supplementary_files_html(
    submission: RouteSubmission,
    *,
    yaml_url: str = "?download=yaml",
    json_url: str = "?download=json",
    source_url: str = "?download=source",
    metadata_url: str = "?download=metadata",
) -> str:
    links: list[str] = []
    if submission.connection_mode in {CONNECTION_LOCAL, CONNECTION_EXTERNAL} and (
        submission.source_attachment_ref
        or submission.source_object_id
        or submission.external_reference
    ):
        label = (
            "Connected data file"
            if submission.metadata_source != METADATA_EMBEDDED
            else "Connected FH* data file (embedded header + data)"
        )
        # Never expose a server path or imply that an unselected external file is downloadable.
        if submission.connection_mode == CONNECTION_LOCAL:
            links.append(
                f'<li><a class="fh-supplementary-file" href="{html.escape(source_url, quote=True)}">{html.escape(label)}</a></li>'
            )
        else:
            links.append(
                "<li>External file selection pending (#16); no download available.</li>"
            )

    # Separate metadata and data: when metadata is supplied/generated separately and a local file is connected,
    # show the metadata export as a supplementary metadata file too.
    if (
        submission.connection_mode == CONNECTION_LOCAL
        and submission.metadata_source != METADATA_EMBEDDED
    ):
        links.append(
            f'<li><a class="fh-supplementary-metadata" href="{html.escape(yaml_url, quote=True)}">Metadata (YAML, approved values)</a></li>'
        )
        links.append(
            f'<li><a class="fh-supplementary-metadata-json" href="{html.escape(json_url, quote=True)}">Metadata (JSON, approved values)</a></li>'
        )
        if submission.metadata_attachment_ref:
            links.append(
                f'<li><a class="fh-supplementary-metadata-document" href="{html.escape(metadata_url, quote=True)}">Detached metadata document (supplied separately)</a></li>'
            )

    if not links:
        return '<section class="fh-supplementary" aria-label="Supplementary files"><h2>Supplementary files</h2><p>No connected data file.</p></section>'
    return (
        '<section class="fh-supplementary" aria-label="Supplementary files">'
        "<h2>Supplementary files</h2><ul>" + "".join(links) + "</ul></section>"
    )


def latest_verification_report_html(submission: RouteSubmission) -> str:
    """Render the recorded verification evidence and the current status.

    The recorded outcome is completion-time evidence for the revision it was
    run against. It is labelled as such, and the current submission status is
    shown separately, so a stale or invalidated record cannot be read as a
    current pass.
    """
    record = submission.verification_records.order_by("-created_at").first()
    current = (
        f"<p>Current submission verification: <strong>{html.escape(submission.verification_status)}</strong></p>"
        f'<p>{html.escape(submission.verification_detail or "")}</p>'
    )
    if record is None:
        return (
            '<section id="fh-verification-report" class="fh-report"><h2>Verification report</h2>'
            + current
            + "<p>No verification run recorded.</p></section>"
        )
    rows = []
    result = record.result_json or {}
    layers = result.get("layers") or []
    for layer in layers:
        name = html.escape(str(layer.get("name", "")))
        status = html.escape(str(layer.get("status", "")))
        detail = html.escape(str(layer.get("detail", "")))
        rows.append(f"<tr><td>{name}</td><td>{status}</td><td>{detail}</td></tr>")
    body = "".join(rows) or "<tr><td colspan='3'>No layer details.</td></tr>"
    provenance = html.escape(
        json.dumps(result.get("provenance") or {}, indent=2, default=str)
    )
    return (
        '<section id="fh-verification-report" class="fh-report"><h2>Verification report</h2>'
        + current
        + f"<p>Latest recorded worker run (historical snapshot): <strong>{html.escape(record.overall)}</strong>; "
        f"recorded at {html.escape(record.created_at.isoformat())}; stale at completion={record.stale}.</p>"
        f'<p>Recorded source SHA-256: <code>{html.escape(record.source_sha256 or "not recorded")}</code>; '
        f'context SHA-256: <code>{html.escape(record.context_sha256 or "not recorded")}</code>.</p>'
        f"<p>Recorded worker contract: <code>{html.escape(record.contract_version)}</code>.</p>"
        "<details><summary>Recorded tool and schema provenance</summary>"
        f"<pre>{provenance}</pre></details>"
        "<p>The layer results below belong to that recorded run, not necessarily the current submission.</p>"
        "<table><thead><tr><th>Layer</th><th>Status</th><th>Detail</th></tr></thead>"
        f"<tbody>{body}</tbody></table></section>"
    )


def render_article_html(
    submission: RouteSubmission,
    *,
    yaml_url: str = "?download=yaml",
    json_url: str = "?download=json",
    header_url: str = "?download=header",
    source_url: str = "?download=source",
    metadata_url: str = "?download=metadata",
) -> str:
    """Render a local reviewable article page for a submission."""
    table = render_metadata_microdata_table(submission)
    badge = verification_badge_html(submission)
    files = supplementary_files_html(
        submission,
        yaml_url=yaml_url,
        json_url=json_url,
        source_url=source_url,
        metadata_url=metadata_url,
    )
    report = latest_verification_report_html(submission)
    dl_yaml = html.escape(yaml_url, quote=True)
    dl_json = html.escape(json_url, quote=True)
    has_file = not (
        submission.connection_mode == CONNECTION_NONE or submission.intentionally_metadata_only
    )
    header_item = ""
    if has_file:
        header_item = (
            f'<li><a class="fh-download-header" href="{html.escape(header_url, quote=True)}">'
            "Download FH* header (file-bound)</a></li>"
        )
    download_note = (
        "Generated from approved table metadata values (Tools-Python microdata round trip). "
        "This submission has no connected file, so the export is a metadata export, not a "
        "file-bound FH* header."
        if not has_file
        else "Generated from approved table metadata values (Tools-Python microdata round trip). "
        "The FH* header download is bound to the connected file by its checksum."
    )
    title = f"Article FH* workflow (submission {submission.pk}, {html.escape(submission.route)})"
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    body {{ font-family: sans-serif; margin: 2rem; line-height: 1.4; }}
    .muted {{ color: #555; }}
    table {{ border-collapse: collapse; width: 100%; }}
    th, td {{ border: 1px solid #ccc; padding: 0.4rem; text-align: left; vertical-align: top; }}
    .fh-metadata-table span[itemprop] {{ display: inline-block; margin: 0.15rem 0.35rem 0.15rem 0; padding: 0.1rem 0.25rem; background: #f6f6f6; }}
  </style>
</head>
<body>
  <main>
    <h1>{title}</h1>
    <p>Connection mode: <strong>{html.escape(submission.connection_mode)}</strong>; metadata source: <strong>{html.escape(submission.metadata_source)}</strong>.</p>
    {badge}
    {table}
    <section class="fh-downloads" aria-label="Downloads">
      <h2>Metadata download</h2>
      <p>{download_note}</p>
      <ul>
        <li><a class="fh-download-yaml" href="{dl_yaml}">Download metadata (YAML)</a></li>
        <li><a class="fh-download-json" href="{dl_json}">Download metadata (JSON)</a></li>
        {header_item}
      </ul>
    </section>
    {files}
    {report}
  </main>
</body>
</html>"""


def render_article_sidebar_fragment(
    submission: RouteSubmission,
    *,
    yaml_url: str,
    json_url: str,
    header_url: str,
) -> str:
    """Render only the public metadata table and revision-bound downloads."""
    header_link = ""
    if submission.source_attachment_ref:
        header_link = (
            '<li><a href="'
            + html.escape(header_url, quote=True)
            + '">Download FH* header</a></li>'
        )
    return (
        '<section class="fh-sidebar" aria-label="FAIR bioHeaders metadata">'
        "<style>"
        ".fh-sidebar .fh-metadata-table table{border-collapse:collapse;width:100%}"
        ".fh-sidebar .fh-metadata-table th,.fh-sidebar .fh-metadata-table td"
        "{border:1px solid #ccc;padding:.4rem;text-align:left;vertical-align:top}"
        "</style>"
        + render_metadata_microdata_table(submission)
        + '<nav class="fh-sidebar-downloads" aria-label="Metadata downloads"><ul>'
        + '<li><a href="'
        + html.escape(yaml_url, quote=True)
        + '">Download metadata (YAML)</a></li>'
        + '<li><a href="'
        + html.escape(json_url, quote=True)
        + '">Download metadata (JSON)</a></li>'
        + header_link
        + "</ul></nav></section>"
    )

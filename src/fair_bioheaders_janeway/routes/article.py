# MPL-2.0
"""Bounded local article/demo rendering for Goal 2.

This module renders a reviewable article workflow surface for a RouteSubmission:
- always-present metadata table (HTML microdata generated via Tools-Python)
- downloadable metadata export generated from approved table metadata values
  (microdata -> Tools-Python parse -> YAML/JSON), not from scraped visible text
- supplementary file links when data are connected
- muted "(verified)" indicator only after byte-level verification PASS

Boundaries:
- No #16 external byte verification implementation.
- No #17-complete Janeway production integration/JATS-to-HTML claim.
- No plugin-local FH semantic parser/checksum implementation; Tools-Python is used.
- Metadata-only downloads are metadata exports, not file-bound FH* headers.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from typing import Any

from bioheaders import extensions
from bioheaders import fhr as fhr_class

from .enums import (
    CONNECTION_EXTERNAL,
    CONNECTION_LOCAL,
    CONNECTION_NONE,
    METADATA_EMBEDDED,
    STATUS_PASS,
)
from .models import RouteSubmission
from .source import SourceUnavailable, source_snapshot


class ArticleRenderError(ValueError):
    pass


@dataclass(frozen=True)
class DownloadArtifact:
    filename: str
    media_type: str
    content: bytes
    label: str


def _approved_metadata(submission: RouteSubmission) -> dict[str, Any]:
    """Return approved metadata values for table/download.

    Embedded metadata is extracted from an identity-checked source snapshot.
    Otherwise use the stored generated/supplied payload. A real Janeway
    integration would bind this to the approved revision/publication context.
    """
    if submission.metadata_source == METADATA_EMBEDDED:
        try:
            with source_snapshot(submission) as source:
                obj = fhr_class()
                obj.input_fasta(source)
                return json.loads(obj.output_json())
        except (SourceUnavailable, ValueError, TypeError) as exc:
            raise ArticleRenderError(
                "Cannot extract metadata from the selected embedded FASTA revision"
            ) from exc
    md = submission.generated_metadata
    if not isinstance(md, dict) or not md:
        raise ArticleRenderError(
            "no approved metadata values available for table/download"
        )
    return md


def _fhr_from_metadata(metadata: dict[str, Any]) -> fhr_class:
    # Use Tools-Python FHR object as the adapter surface.
    return fhr_class(**metadata)


def _table_values(submission):
    """One shared microdata round trip defines both visible and exported values."""
    try:
        metadata = _approved_metadata(submission)
        microdata = _fhr_from_metadata(metadata).output_microdata()
        if not isinstance(microdata, str) or "itemscope" not in microdata:
            raise ArticleRenderError("Tools-Python did not return HTML microdata")
        parsed = fhr_class()
        parsed.input_microdata(microdata)
        values = json.loads(parsed.output_json())
        warning = extensions.left_out_message(metadata, "microdata")
        return microdata, parsed, values, warning
    except ArticleRenderError:
        raise
    except Exception as exc:
        raise ArticleRenderError("Shared metadata conversion failed") from exc


def render_metadata_microdata_table(submission: RouteSubmission) -> str:
    """Render always-present HTML microdata table using Tools-Python."""
    microdata, parsed, metadata, warning = _table_values(submission)
    # Keep the shared machine representation intact, with a labeled human table.
    rows = "".join(
        '<tr><th scope="row">'
        + html.escape(str(key))
        + "</th><td>"
        + html.escape(json.dumps(value, ensure_ascii=False))
        + "</td></tr>"
        for key, value in metadata.items()
    )
    return (
        '<section class="fh-metadata" aria-label="FAIR bioHeaders metadata">'
        "<h2>FAIR bioHeaders metadata</h2>"
        '<div class="fh-metadata-table" data-fh-approved-revision="'
        + html.escape(submission.host_revision_id)
        + '">'
        + (
            '<p class="fh-export-warning">' + html.escape(warning) + "</p>"
            if warning
            else ""
        )
        + "<div hidden>"
        + microdata
        + "</div>"
        + "<table><caption>FH metadata fields</caption><thead><tr>"
        + '<th scope="col">Field</th><th scope="col">Value</th></tr></thead>'
        + "<tbody>"
        + rows
        + "</tbody></table></div></section>"
    )


def build_download_artifact(submission: RouteSubmission, fmt: str) -> DownloadArtifact:
    """Build a metadata download from approved table microdata values.

    The export is generated from metadata parsed from the machine-readable
    microdata produced for the approved values (Tools-Python round trip), not by
    scraping visible table text.
    """
    if fmt not in {"yaml", "json"}:
        raise ArticleRenderError(f"unsupported download format: {fmt}")
    _, parsed, _, _ = _table_values(submission)
    try:
        content = getattr(parsed, f"output_{fmt}")().encode("utf-8")
    except Exception as exc:
        raise ArticleRenderError("Shared metadata serialization failed") from exc
    return DownloadArtifact(
        filename=f"fh-metadata-submission-{submission.pk}.{fmt}",
        media_type=f"application/{fmt}",
        content=content,
        label=f"Download metadata ({fmt.upper()})",
    )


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
    yaml_url="?download=yaml",
    json_url="?download=json",
    source_url="?download=source",
) -> str:
    links: list[str] = []
    if submission.connection_mode in {CONNECTION_LOCAL, CONNECTION_EXTERNAL} and (
        submission.source_path
        or submission.source_object_id
        or submission.external_reference
    ):
        label = (
            "Connected data file"
            if submission.metadata_source != "embedded"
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
        and submission.metadata_source != "embedded"
    ):
        links.append(
            f'<li><a class="fh-supplementary-metadata" href="{html.escape(yaml_url, quote=True)}">Metadata (YAML, approved values)</a></li>'
        )
        links.append(
            f'<li><a class="fh-supplementary-metadata-json" href="{html.escape(json_url, quote=True)}">Metadata (JSON, approved values)</a></li>'
        )

    if not links:
        return '<section class="fh-supplementary" aria-label="Supplementary files"><h2>Supplementary files</h2><p>No connected data file.</p></section>'
    return (
        '<section class="fh-supplementary" aria-label="Supplementary files">'
        "<h2>Supplementary files</h2><ul>" + "".join(links) + "</ul></section>"
    )


def latest_verification_report_html(submission: RouteSubmission) -> str:
    record = submission.verification_records.order_by("-created_at").first()
    if record is None:
        return '<section id="fh-verification-report" class="fh-report"><h2>Verification report</h2><p>No verification run recorded.</p></section>'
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
        f"<p>Current submission verification: <strong>{html.escape(submission.verification_status)}</strong></p>"
        f'<p>{html.escape(submission.verification_detail or "")}</p>'
        f"<p>Latest recorded worker run (historical snapshot): <strong>{html.escape(record.overall)}</strong>; "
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
    yaml_url="?download=yaml",
    json_url="?download=json",
    source_url="?download=source",
) -> str:
    """Render a local reviewable article page for a submission."""
    table = render_metadata_microdata_table(submission)
    badge = verification_badge_html(submission)
    files = supplementary_files_html(
        submission, yaml_url=yaml_url, json_url=json_url, source_url=source_url
    )
    report = latest_verification_report_html(submission)
    dl_yaml = html.escape(yaml_url, quote=True)
    dl_json = html.escape(json_url, quote=True)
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
      <p>Generated from approved table metadata values (Tools-Python microdata round trip). Metadata-only exports are not file-bound FH* headers.</p>
      <ul>
        <li><a class="fh-download-yaml" href="{dl_yaml}">Download metadata (YAML)</a></li>
        <li><a class="fh-download-json" href="{dl_json}">Download metadata (JSON)</a></li>
      </ul>
    </section>
    {files}
    {report}
  </main>
</body>
</html>"""

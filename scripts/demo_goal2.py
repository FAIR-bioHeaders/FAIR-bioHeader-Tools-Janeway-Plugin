# MPL-2.0
"""Reproducible local demo for Goal 2 (bounded Janeway article workflow).

Creates three local scenarios using the merged route services + Tools-Python
adapter and writes reviewable HTML/YAML/JSON artifacts.

Every artifact the pages link to is written next to them, so the saved pages
work offline: the exports are real files, and the connected data files and the
detached metadata document are retained instead of being deleted with a
temporary directory.

No external network. No Q3b/production claim. No #16 external-byte verification.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

import django
from django.conf import settings


def check_offline_links(out):
    """Fail if a saved page points to a query, server path or missing artifact."""

    class Links(HTMLParser):
        def handle_starttag(self, tag, attrs):
            for key, value in attrs:
                if key != "href" or value.startswith("#"):
                    continue
                target = out / value
                if (
                    "?" in value
                    or ":" in value
                    or Path(value).is_absolute()
                    or not target.is_file()
                    or not target.stat().st_size
                ):
                    raise RuntimeError(f"Broken offline artifact link: {value}")

    for page in out.glob("scenario*.html"):
        Links().feed(page.read_text(encoding="utf-8"))


def setup(attachment_root: str = ""):
    if not settings.configured:
        settings.configure(
            SECRET_KEY="demo-not-secret",
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
            INSTALLED_APPS=[
                "django.contrib.auth",
                "django.contrib.contenttypes",
                "fair_bioheaders_janeway.routes",
            ],
            DATABASES={
                "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}
            },
            ROOT_URLCONF="fair_bioheaders_janeway.routes.urls",
            FHJ_ENABLE_FORM_ROUTE=True,
            FHJ_ENABLE_REFERENCE_ROUTE=True,
            FHJ_ENABLE_HYBRID_ROUTE=False,
            # The host-owned attachment store. The demo never hands the plugin
            # a filesystem path.
            FHJ_ATTACHMENT_ROOT=attachment_root or tempfile.mkdtemp(prefix="fhj-demo-attachments-"),
        )
    django.setup()
    from django.core.management import call_command

    call_command("migrate", verbosity=0, run_syncdb=True)


def _sha256(path: Path) -> tuple[str, int]:
    data = path.read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def _write_assets(out: Path) -> dict:
    """Write the assembly artifacts the scenarios use, and keep them.

    The carrier is the checked-in synthetic FH* fixture. The raw data file is
    the carrier's body, and the detached metadata document carries the
    file-bound checksum of exactly those data bytes.
    """
    from bioheaders import fhr as fhr_class

    from fair_bioheaders_janeway.routes import records

    repo = Path(__file__).resolve().parents[1]
    carrier = out / "assembly.fhr.fa"
    shutil.copyfile(repo / "examples" / "goal2-embedded.fhr.fa", carrier)

    values = records.record_values(records.read_record(carrier))
    header = records.carrier_header_bytes(carrier.read_bytes(), "fasta")

    raw = out / "assembly-data.fasta"
    raw.write_bytes(carrier.read_bytes()[len(header):])

    document = out / "assembly-metadata.yaml"
    document.write_text(fhr_class(**values).output_yaml(), encoding="utf-8")

    return {"carrier": carrier, "raw": raw, "document": document, "values": values}


def main(out_dir: str):
    setup()
    from fair_bioheaders_janeway.routes import records
    from fair_bioheaders_janeway.routes.article import (
        build_download_artifact,
        render_article_html,
    )
    from fair_bioheaders_janeway.routes.enums import (
        CONNECTION_LOCAL,
        CONNECTION_NONE,
        METADATA_EMBEDDED,
        METADATA_GENERATED,
        METADATA_SUPPLIED,
        ROUTE_FORM,
        STATUS_PASS,
    )
    from fair_bioheaders_janeway.routes.permissions import (
        Actor,
        PERM_MANAGE_VERIFICATION,
        PERM_SUBMIT_FORM,
    )
    from fair_bioheaders_janeway.routes.services import (
        SubmissionInput,
        create_submission,
        dispatch_verification,
    )
    from fair_bioheaders_janeway.routes.storage import (
        get_attachment_store,
        host_submission_key,
    )

    store = get_attachment_store()

    actor = Actor(
        user_id="demo",
        permissions=frozenset({PERM_SUBMIT_FORM, PERM_MANAGE_VERIFICATION}),
    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    assets = _write_assets(out)
    carrier = assets["carrier"]
    raw = assets["raw"]
    document = assets["document"]
    values = assets["values"]

    # The metadata values the form route generates for the metadata-only case.
    meta = {
        "schema": "https://raw.githubusercontent.com/FAIR-bioHeaders/FHR-Specification/main/fhr.json",
        "schemaVersion": 1.0,
        "genome": "Demo genome (metadata-only)",
        "taxon": {
            "name": "Arabidopsis thaliana",
            "uri": "https://identifiers.org/taxonomy:3702",
        },
        "version": "1.0.0",
        "metadataAuthor": [{"name": "Demo Author"}],
        # FHR schema completeness required by shared Rust microdata_export
        # (no checksum invented for metadata-only export).
        "assemblyAuthor": [{"name": "Demo Assembler"}],
        "dateCreated": "2024-01-01",
        "masking": "not-masked",
    }

    manifest: dict = {
        "note": (
            "Bounded local demo. The FH* values, checksums and bytes are real: the "
            "assembly fixture is a valid FH* carrier, and the detached metadata "
            "document carries the file-bound checksum of the raw data file."
        ),
        "assets": {},
        "scenarios": {},
    }
    for name, path in (
        ("carrier", carrier),
        ("raw_data", raw),
        ("detached_metadata", document),
    ):
        digest, size = _sha256(path)
        manifest["assets"][name] = {
            "file": path.name,
            "sha256": digest,
            "bytes": size,
        }

    # The correspondence the detached check performs, shown with the shared
    # toolkit: the declared checksum and the recomputed one agree, and they stop
    # agreeing when the data bytes change.
    declared = records.declared_checksum(values)
    recomputed = records.combined_file_bound_checksum(values, raw, "fasta")
    tampered_file = out / "assembly-data.tampered.fasta"
    tampered_file.write_bytes(raw.read_bytes().replace(b"ACGTACGT", b"ACGTACGA"))
    tampered = records.combined_file_bound_checksum(values, tampered_file, "fasta")
    tampered_file.unlink()
    manifest["correspondence"] = {
        "declared_checksum": declared,
        "recomputed_over_raw_data": recomputed,
        "corresponds": recomputed == declared,
        "recomputed_over_tampered_data": tampered,
        "tampered_data_corresponds": tampered == declared,
    }

    def write_page(submission, stem, **links):
        for fmt in ("yaml", "json"):
            (out / f"{stem}.{fmt}").write_bytes(
                build_download_artifact(submission, fmt).content
            )
        header_name = links.pop("header_name", None)
        if header_name:
            (out / header_name).write_bytes(
                build_download_artifact(submission, "header").content
            )
            links["header_url"] = header_name
        page = render_article_html(
            submission,
            yaml_url=f"{stem}.yaml",
            json_url=f"{stem}.json",
            **links,
        )
        (out / f"{stem}.html").write_text(page, encoding="utf-8")

    # Scenario 1: metadata-only
    s1 = create_submission(
        actor,
        SubmissionInput(
            route=ROUTE_FORM,
            surface="journal",
            host_object_id="article-demo-1",
            host_revision_id="rev-1",
            metadata_source=METADATA_GENERATED,
            connection_mode=CONNECTION_NONE,
            generated_metadata=meta,
        ),
    )
    write_page(s1, "scenario1-metadata-only")
    manifest["scenarios"]["scenario1_metadata_only"] = {
        "submission_id": s1.pk,
        "verification_status": s1.verification_status,
        "connection": s1.connection_mode,
        "verified_badge": False,
        "note": "no connected file, so no data verification badge and no file-bound header",
        "exports": ["scenario1-metadata-only.yaml", "scenario1-metadata-only.json"],
    }

    # Scenario 2: separate metadata document and data file.
    # The host ingests both files into its attachment store and hands the
    # plugin only the namespace and the references.
    s2_owner = store.new_owner()
    s2_source_ref = store.register(
        owner=s2_owner,
        reference="assembly-data.fasta",
        actor_id=actor.user_id,
        submission_key=host_submission_key("journal", "article-demo-2"),
        upload_path=str(raw),
        filename=raw.name,
        media_type="text/plain",
    ).reference
    s2_document_ref = store.register(
        owner=s2_owner,
        reference="assembly-metadata.yaml",
        actor_id=actor.user_id,
        submission_key=host_submission_key("journal", "article-demo-2"),
        upload_path=str(document),
        filename=document.name,
        media_type="application/yaml",
    ).reference
    s2 = create_submission(
        actor,
        SubmissionInput(
            route=ROUTE_FORM,
            surface="journal",
            host_object_id="article-demo-2",
            host_revision_id="rev-1",
            metadata_source=METADATA_SUPPLIED,
            connection_mode=CONNECTION_LOCAL,
            attachment_owner=s2_owner,
            source_attachment_ref=s2_source_ref,
            source_object_id="file-2",
            source_revision_id="file-rev-1",
            metadata_attachment_ref=s2_document_ref,
            metadata_object_id="metadata-2",
            metadata_revision_id="metadata-rev-1",
        ),
    )
    # before verification: no (verified) link
    write_page(
        s2,
        "scenario2-separate-before-verification",
        header_name="scenario2-separate-before-verification.header.txt",
        source_url=raw.name,
        metadata_url=document.name,
    )
    # run byte-level verification
    s2 = dispatch_verification(s2.pk, actor=actor, timeout_s=120.0)
    write_page(
        s2,
        "scenario2-separate-after-verification",
        header_name="scenario2-separate-after-verification.header.txt",
        source_url=raw.name,
        metadata_url=document.name,
    )
    manifest["scenarios"]["scenario2_separate_metadata_and_data"] = {
        "submission_id": s2.pk,
        "verification_status": s2.verification_status,
        "connection": s2.connection_mode,
        "verified_badge": s2.verification_status == STATUS_PASS,
        "detail": s2.verification_detail,
        "exports": [
            "scenario2-separate-after-verification.yaml",
            "scenario2-separate-after-verification.json",
            "scenario2-separate-after-verification.header.txt",
        ],
        "linked_files": [raw.name, document.name],
    }

    # Scenario 3: embedded header and data in one connected file.
    s3_owner = store.new_owner()
    s3_source_ref = store.register(
        owner=s3_owner,
        reference="assembly.fhr.fa",
        actor_id=actor.user_id,
        submission_key=host_submission_key("journal", "article-demo-3"),
        upload_path=str(carrier),
        filename=carrier.name,
        media_type="text/plain",
    ).reference
    s3 = create_submission(
        actor,
        SubmissionInput(
            route=ROUTE_FORM,
            surface="journal",
            host_object_id="article-demo-3",
            host_revision_id="rev-1",
            metadata_source=METADATA_EMBEDDED,
            connection_mode=CONNECTION_LOCAL,
            attachment_owner=s3_owner,
            source_attachment_ref=s3_source_ref,
            source_object_id="file-3",
            source_revision_id="file-rev-1",
        ),
    )
    s3 = dispatch_verification(s3.pk, actor=actor, timeout_s=120.0)
    write_page(
        s3,
        "scenario3-embedded-after-verification",
        header_name="scenario3-embedded-after-verification.header.txt",
        source_url=carrier.name,
    )
    manifest["scenarios"]["scenario3_embedded_header_and_data"] = {
        "submission_id": s3.pk,
        "verification_status": s3.verification_status,
        "connection": s3.connection_mode,
        "verified_badge": s3.verification_status == STATUS_PASS,
        "detail": s3.verification_detail,
        "exports": [
            "scenario3-embedded-after-verification.yaml",
            "scenario3-embedded-after-verification.json",
            "scenario3-embedded-after-verification.header.txt",
        ],
        "linked_files": [carrier.name],
    }

    if os.environ.get("FHR_REQUIRE_ENGINE") == "1":
        from bioheaders import _engine

        if not _engine.active():
            raise RuntimeError("Required Rust backend is not active in demo process")
        for submission in (s2, s3):
            record = submission.verification_records.order_by("-created_at").first()
            provenance = record.result_json.get("provenance", {})
            engine = provenance.get("engine") or {}
            if engine and not engine.get("active"):
                raise RuntimeError("Required Rust backend was not active in worker")

    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    check_offline_links(out)
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fhj-goal2-demo")

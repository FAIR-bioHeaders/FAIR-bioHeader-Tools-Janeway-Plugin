# MPL-2.0
"""Reproducible local demo for Goal 2 (bounded Janeway article workflow).

Creates three local scenarios using the merged route services + Tools-Python
adapter and writes reviewable HTML/YAML/JSON artifacts.

No external network. No Q3b/production claim. No #16 external-byte verification.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import django
from django.conf import settings


def setup():
    if not settings.configured:
        settings.configure(
            SECRET_KEY="demo-not-secret",
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
            INSTALLED_APPS=[
                "django.contrib.auth",
                "django.contrib.contenttypes",
                "fair_bioheaders_janeway.routes",
            ],
            DATABASES={"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}},
            ROOT_URLCONF="fair_bioheaders_janeway.routes.urls",
            FHJ_ENABLE_FORM_ROUTE=True,
            FHJ_ENABLE_REFERENCE_ROUTE=True,
            FHJ_ENABLE_HYBRID_ROUTE=False,
        )
    django.setup()
    from django.core.management import call_command

    call_command("migrate", verbosity=0, run_syncdb=True)


def main(out_dir: str):
    setup()
    from fair_bioheaders_janeway.routes.article import build_download_artifact, render_article_html
    from fair_bioheaders_janeway.routes.enums import (
        CONNECTION_LOCAL,
        CONNECTION_NONE,
        METADATA_GENERATED,
        METADATA_SUPPLIED,
        ROUTE_FORM,
        STATUS_PASS,
    )
    from fair_bioheaders_janeway.routes.permissions import Actor, PERM_MANAGE_VERIFICATION, PERM_SUBMIT_FORM
    from fair_bioheaders_janeway.routes.services import SubmissionInput, create_submission, dispatch_verification

    actor = Actor(user_id="demo", permissions=frozenset({PERM_SUBMIT_FORM, PERM_MANAGE_VERIFICATION}))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # Scenario 1: metadata-only
    meta = {
        "schema": "https://raw.githubusercontent.com/FAIR-bioHeaders/FHR-Specification/main/fhr.json",
        "schemaVersion": 1.0,
        "genome": "Demo genome (metadata-only)",
        "taxon": {"name": "Arabidopsis thaliana", "uri": "https://identifiers.org/taxonomy:3702"},
        "version": "1.0.0",
        "metadataAuthor": [{"name": "Demo Author"}],
    }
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
    (out / "scenario1-metadata-only.html").write_text(render_article_html(s1), encoding="utf-8")
    (out / "scenario1-metadata-only.yaml").write_bytes(build_download_artifact(s1, "yaml").content)
    (out / "scenario1-metadata-only.json").write_bytes(build_download_artifact(s1, "json").content)

    # Create a local FHR fixture (embedded header + data) for connected scenarios.
    repo = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repo / "tests"))
    from conftest import make_valid_fhr_fasta  # type: ignore

    tmp = Path(tempfile.mkdtemp(prefix="fhj-goal2-"))
    try:
        data_file = tmp / "embedded.fhr.fa"
        make_valid_fhr_fasta(data_file)
        sha = __import__("hashlib").sha256(data_file.read_bytes()).hexdigest()
        size = data_file.stat().st_size

        # Scenario 2: separate metadata and data (local connected file). Metadata supplied separately.
        s2 = create_submission(
            actor,
            SubmissionInput(
                route=ROUTE_FORM,
                surface="journal",
                host_object_id="article-demo-2",
                host_revision_id="rev-1",
                metadata_source=METADATA_SUPPLIED,
                connection_mode=CONNECTION_LOCAL,
                source_path=str(data_file),
                source_object_id="file-2",
                source_revision_id="file-rev-1",
                source_sha256=sha,
                source_size_bytes=size,
                source_media_type="text/plain",
                generated_metadata=meta | {"genome": "Demo genome (separate metadata+data)"},
            ),
        )
        # before verification: no (verified) link
        (out / "scenario2-separate-before-verification.html").write_text(render_article_html(s2), encoding="utf-8")
        # run byte-level verification
        s2 = dispatch_verification(s2.pk, actor=actor, timeout_s=120.0)
        (out / "scenario2-separate-after-verification.html").write_text(render_article_html(s2), encoding="utf-8")

        # Scenario 3: embedded header and data (one connected file)
        s3 = create_submission(
            actor,
            SubmissionInput(
                route=ROUTE_FORM,
                surface="journal",
                host_object_id="article-demo-3",
                host_revision_id="rev-1",
                metadata_source="embedded",
                connection_mode=CONNECTION_LOCAL,
                source_path=str(data_file),
                source_object_id="file-3",
                source_revision_id="file-rev-1",
                source_sha256=sha,
                source_size_bytes=size,
                source_media_type="text/plain",
                generated_metadata=meta | {"genome": "Demo genome (embedded header+data)"},
            ),
        )
        s3 = dispatch_verification(s3.pk, actor=actor, timeout_s=120.0)
        (out / "scenario3-embedded-after-verification.html").write_text(render_article_html(s3), encoding="utf-8")

        manifest = {
            "scenario1": {"submission_id": s1.pk, "verification_status": s1.verification_status, "connection": s1.connection_mode},
            "scenario2_before": {"submission_id": s2.pk, "note": "before-verification HTML captured separately; final status below"},
            "scenario2": {"submission_id": s2.pk, "verification_status": s2.verification_status, "overall_record": (s2.verification_records.order_by('-created_at').first().overall if s2.verification_records.exists() else None)},
            "scenario3": {"submission_id": s3.pk, "verification_status": s3.verification_status, "overall_record": (s3.verification_records.order_by('-created_at').first().overall if s3.verification_records.exists() else None)},
        }
        (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(manifest, indent=2))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "/tmp/fhj-goal2-demo")

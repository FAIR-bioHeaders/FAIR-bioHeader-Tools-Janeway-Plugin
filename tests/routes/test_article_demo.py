# MPL-2.0
from __future__ import annotations

import hashlib
from pathlib import Path

try:
    import django as _django  # noqa: F401
    from django.test import TestCase, override_settings
    HAS_DJANGO = True
except Exception:  # pragma: no cover
    HAS_DJANGO = False
    TestCase = object  # type: ignore[assignment]
    override_settings = lambda *a, **k: (lambda f: f)  # type: ignore[assignment]

from fair_bioheaders_janeway.routes.article import (
    ArticleRenderError,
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
from fair_bioheaders_janeway.routes.permissions import Actor, PERM_MANAGE_VERIFICATION, PERM_SUBMIT_FORM
from fair_bioheaders_janeway.routes.services import SubmissionInput, create_submission, dispatch_verification

try:
    from conftest import make_valid_fhr_fasta
except Exception:  # pragma: no cover
    from tests.conftest import make_valid_fhr_fasta


def _sha256(path: Path) -> tuple[str, int]:
    b = path.read_bytes()
    return hashlib.sha256(b).hexdigest(), len(b)


def actor() -> Actor:
    return Actor(user_id="u1", permissions=frozenset({PERM_SUBMIT_FORM, PERM_MANAGE_VERIFICATION}))


META = {
    "schema": "https://raw.githubusercontent.com/FAIR-bioHeaders/FHR-Specification/main/fhr.json",
    "schemaVersion": 1.0,
    "genome": "Demo genome",
    "taxon": {"name": "Arabidopsis thaliana", "uri": "https://identifiers.org/taxonomy:3702"},
    "version": "1.0.0",
    "metadataAuthor": [{"name": "Demo Author"}],
}


if HAS_DJANGO:
    @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=True, FHJ_ENABLE_HYBRID_ROUTE=False)
    class ArticleDemoTests(TestCase):
        def test_metadata_only_shows_table_download_no_verified_badge(self):
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata=META,
            ))
            html = render_article_html(sub)
            self.assertIn('class="fh-metadata"', html)
            self.assertIn('itemscope', html)
            self.assertIn('Download metadata (YAML)', html)
            self.assertIn('Download metadata (JSON)', html)
            self.assertIn('No data verification badge (metadata-only submission)', html)
            self.assertNotIn('>(verified)<', html)

            y = build_download_artifact(sub, "yaml")
            j = build_download_artifact(sub, "json")
            self.assertIn(b"genome: Demo genome", y.content)
            self.assertEqual(y.media_type, "application/yaml")
            self.assertIn(b'"genome": "Demo genome"', j.content)
            self.assertEqual(j.media_type, "application/json")

        def test_separate_metadata_and_data_verified_only_after_byte_verification(self):
            import tempfile, shutil
            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            src = td / "data.fhr.fa"
            make_valid_fhr_fasta(src)
            sha, size = _sha256(src)
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a2", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                source_path=str(src), source_object_id="f2", source_revision_id="fr1",
                source_sha256=sha, source_size_bytes=size, source_media_type="text/plain",
                generated_metadata=META | {"genome": "Separate metadata and data"},
            ))
            before = render_article_html(sub)
            self.assertIn('Connected data file', before)
            self.assertIn('Metadata (YAML, approved values)', before)  # both files displayed
            self.assertNotIn('>(verified)<', before)
            self.assertIn('Data verification:', before)

            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            after = render_article_html(sub)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertIn('>(verified)<', after)
            self.assertIn('class="fh-verified-link muted"', after)
            self.assertIn('Connected data file', after)
            self.assertIn('Metadata (YAML, approved values)', after)

        def test_embedded_header_and_data_one_connected_file_with_verification(self):
            import tempfile, shutil
            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            src = td / "embedded.fhr.fa"
            make_valid_fhr_fasta(src)
            sha, size = _sha256(src)
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a3", host_revision_id="r1",
                metadata_source=METADATA_EMBEDDED, connection_mode=CONNECTION_LOCAL,
                source_path=str(src), source_object_id="f3", source_revision_id="fr1",
                source_sha256=sha, source_size_bytes=size, source_media_type="text/plain",
                generated_metadata=META | {"genome": "Embedded header and data"},
            ))
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            html = render_article_html(sub)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertIn('>(verified)<', html)
            self.assertIn('Connected FH* data file (embedded header + data)', html)
            # one connected file displayed (not separate metadata/data pair links in supplementary section)
            self.assertNotIn('Metadata (YAML, approved values)', html)
            self.assertIn('Download metadata (YAML)', html)  # download control still present

        def test_metadata_only_missing_metadata_is_error(self):
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a4", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata=META,
            ))
            sub.generated_metadata = None
            sub.save(update_fields=["generated_metadata"])
            with self.assertRaises(ArticleRenderError):
                render_article_html(sub)

        def test_unsupported_download_format_rejected(self):
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a5", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata=META,
            ))
            with self.assertRaises(ArticleRenderError):
                build_download_artifact(sub, "pdf")

        def test_generated_metadata_does_not_show_verified_badge_even_after_file_pass(self):
            # service downgrades generated+local PASS to unsupported; renderer must also not show badge.
            import tempfile, shutil
            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            src = td / "embedded.fhr.fa"
            make_valid_fhr_fasta(src)
            sha, size = _sha256(src)
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a6", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_LOCAL,
                source_path=str(src), source_object_id="f6", source_revision_id="fr1",
                source_sha256=sha, source_size_bytes=size, source_media_type="text/plain",
                generated_metadata=META,
            ))
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            html = render_article_html(sub)
            self.assertNotEqual(sub.verification_status, STATUS_PASS)
            self.assertNotIn('>(verified)<', html)
            self.assertIn('Data verification:', html)

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=True, FHJ_ENABLE_HYBRID_ROUTE=False)
        def test_route_disabled_does_not_hide_existing_article_content(self):
            # Existing submission remains renderable after route disable.
            sub = create_submission(actor(), SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a7", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata=META,
            ))
            # disable form route for new submissions
            with override_settings(FHJ_ENABLE_FORM_ROUTE=False):
                from fair_bioheaders_janeway.routes.permissions import RouteDisabled
                with self.assertRaises(RouteDisabled):
                    create_submission(actor(), SubmissionInput(
                        route=ROUTE_FORM, surface="journal", host_object_id="a8", host_revision_id="r1",
                        metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                        generated_metadata=META,
                    ))
                # existing submission still renders
                html = render_article_html(sub)
                self.assertIn('class="fh-metadata"', html)
                self.assertIn('Download metadata (YAML)', html)

        def test_external_reference_does_not_get_verified_badge(self):
            # External selection/byte verification is #16 pending dependency.
            from fair_bioheaders_janeway.routes.enums import CONNECTION_EXTERNAL, ROUTE_REFERENCE
            from fair_bioheaders_janeway.routes.permissions import PERM_SUBMIT_REFERENCE
            a = Actor(user_id="u2", permissions=frozenset({PERM_SUBMIT_REFERENCE, PERM_MANAGE_VERIFICATION}))
            sub = create_submission(a, SubmissionInput(
                route=ROUTE_REFERENCE, surface="journal", host_object_id="a9", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_EXTERNAL,
                external_reference="doi:10.example/demo",
                generated_metadata=META,
            ))
            sub = dispatch_verification(sub.pk, actor=a, timeout_s=30.0)
            html = render_article_html(sub)
            self.assertNotIn('>(verified)<', html)
            self.assertIn('unsupported', html.lower())


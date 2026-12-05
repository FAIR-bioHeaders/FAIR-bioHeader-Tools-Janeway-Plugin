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
    render_metadata_microdata_table,
)
from fair_bioheaders_janeway.routes.enums import (
    CONNECTION_LOCAL,
    CONNECTION_NONE,
    METADATA_EMBEDDED,
    METADATA_GENERATED,
    METADATA_SUPPLIED,
    ROUTE_FORM,
    STATUS_FAIL,
    STATUS_INVALIDATED,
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

try:
    from conftest import make_valid_fhr_fasta, register_attachment, replace_attachment
except Exception:  # pragma: no cover
    from tests.conftest import make_valid_fhr_fasta, register_attachment, replace_attachment


def _sha256(path: Path) -> tuple[str, int]:
    b = path.read_bytes()
    return hashlib.sha256(b).hexdigest(), len(b)


def actor() -> Actor:
    return Actor(
        user_id="u1",
        permissions=frozenset({PERM_SUBMIT_FORM, PERM_MANAGE_VERIFICATION}),
    )


META = {
    "schema": "https://raw.githubusercontent.com/FAIR-bioHeaders/FHR-Specification/main/fhr.json",
    "schemaVersion": 1.0,
    "genome": "Demo genome",
    "taxon": {
        "name": "Arabidopsis thaliana",
        "uri": "https://identifiers.org/taxonomy:3702",
    },
    "version": "1.0.0",
    "metadataAuthor": [{"name": "Demo Author"}],
    # FHR schema requires these; the shared Rust microdata_export validates
    # metadata completeness (no checksum is invented for metadata-only export).
    "assemblyAuthor": [{"name": "Demo Assembler"}],
    "dateCreated": "2024-01-01",
    "masking": "not-masked",
}


if HAS_DJANGO:

    @override_settings(
        FHJ_ENABLE_FORM_ROUTE=True,
        FHJ_ENABLE_REFERENCE_ROUTE=True,
        FHJ_ENABLE_HYBRID_ROUTE=False,
    )
    class ArticleDemoTests(TestCase):
        def test_metadata_only_shows_table_download_no_verified_badge(self):
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a1",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META,
                ),
            )
            html = render_article_html(sub)
            self.assertIn('class="fh-metadata"', html)
            self.assertIn("itemscope", html)
            self.assertIn("Download metadata (YAML)", html)
            self.assertIn("Download metadata (JSON)", html)
            self.assertIn("No data verification badge (metadata-only submission)", html)
            self.assertNotIn(">(verified)<", html)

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
            owner, ref, attachment = register_attachment(src, actor_id="u1", host_object_id="a2")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a2",
                    host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="f2",
                    source_revision_id="fr1",
                    generated_metadata=META | {"genome": "Separate metadata and data"},
                ),
            )
            before = render_article_html(sub)
            self.assertIn("Connected data file", before)
            self.assertIn(
                "Metadata (YAML, approved values)", before
            )  # both files displayed
            self.assertNotIn(">(verified)<", before)
            self.assertIn("Data verification:", before)

            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            after = render_article_html(sub)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertIn(">(verified)<", after)
            self.assertIn('class="fh-verified-link muted"', after)
            self.assertIn("Connected data file", after)
            self.assertIn("Metadata (YAML, approved values)", after)

        def test_embedded_header_and_data_one_connected_file_with_verification(self):
            import tempfile, shutil

            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            src = td / "embedded.fhr.fa"
            make_valid_fhr_fasta(src)
            owner, ref, attachment = register_attachment(src, actor_id="u1", host_object_id="a3")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a3",
                    host_revision_id="r1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="f3",
                    source_revision_id="fr1",
                    generated_metadata=META | {"genome": "Embedded header and data"},
                ),
            )
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            html = render_article_html(sub)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertIn(">(verified)<", html)
            self.assertIn("Connected FH* data file (embedded header + data)", html)
            # one connected file displayed (not separate metadata/data pair links in supplementary section)
            self.assertNotIn("Metadata (YAML, approved values)", html)
            self.assertIn(
                "Download metadata (YAML)", html
            )  # download control still present

        def test_metadata_only_missing_metadata_is_error(self):
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a4",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META,
                ),
            )
            sub.generated_metadata = None
            sub.save(update_fields=["generated_metadata"])
            with self.assertRaises(ArticleRenderError):
                render_article_html(sub)

        def test_unsupported_download_format_rejected(self):
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a5",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META,
                ),
            )
            with self.assertRaises(ArticleRenderError):
                build_download_artifact(sub, "pdf")

        def test_generated_metadata_does_not_show_verified_badge_even_after_file_pass(
            self,
        ):
            # service downgrades generated+local PASS to unsupported; renderer must also not show badge.
            import tempfile, shutil

            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            src = td / "embedded.fhr.fa"
            make_valid_fhr_fasta(src)
            owner, ref, attachment = register_attachment(src, actor_id="u1", host_object_id="a6")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a6",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="f6",
                    source_revision_id="fr1",
                    generated_metadata=META,
                ),
            )
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            html = render_article_html(sub)
            self.assertNotEqual(sub.verification_status, STATUS_PASS)
            self.assertNotIn(">(verified)<", html)
            self.assertIn("Data verification:", html)

        @override_settings(
            FHJ_ENABLE_FORM_ROUTE=True,
            FHJ_ENABLE_REFERENCE_ROUTE=True,
            FHJ_ENABLE_HYBRID_ROUTE=False,
        )
        def test_route_disabled_does_not_hide_existing_article_content(self):
            # Existing submission remains renderable after route disable.
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="a7",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META,
                ),
            )
            # disable form route for new submissions
            with override_settings(FHJ_ENABLE_FORM_ROUTE=False):
                from fair_bioheaders_janeway.routes.permissions import RouteDisabled

                with self.assertRaises(RouteDisabled):
                    create_submission(
                        actor(),
                        SubmissionInput(
                            route=ROUTE_FORM,
                            surface="journal",
                            host_object_id="a8",
                            host_revision_id="r1",
                            metadata_source=METADATA_GENERATED,
                            connection_mode=CONNECTION_NONE,
                            generated_metadata=META,
                        ),
                    )
                # existing submission still renders
                html = render_article_html(sub)
                self.assertIn('class="fh-metadata"', html)
                self.assertIn("Download metadata (YAML)", html)

        def test_external_reference_does_not_get_verified_badge(self):
            # External selection/byte verification is #16 pending dependency.
            from fair_bioheaders_janeway.routes.enums import (
                CONNECTION_EXTERNAL,
                ROUTE_REFERENCE,
            )
            from fair_bioheaders_janeway.routes.permissions import PERM_SUBMIT_REFERENCE

            a = Actor(
                user_id="u2",
                permissions=frozenset(
                    {PERM_SUBMIT_REFERENCE, PERM_MANAGE_VERIFICATION}
                ),
            )
            sub = create_submission(
                a,
                SubmissionInput(
                    route=ROUTE_REFERENCE,
                    surface="journal",
                    host_object_id="a9",
                    host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED,
                    connection_mode=CONNECTION_EXTERNAL,
                    external_reference="doi:10.example/demo",
                    generated_metadata=META,
                ),
            )
            sub = dispatch_verification(sub.pk, actor=a, timeout_s=30.0)
            html = render_article_html(sub)
            self.assertNotIn(">(verified)<", html)
            self.assertIn("unsupported", html.lower())

        def embedded_submission(self, metadata=None):
            import tempfile

            td = self.enterContext(tempfile.TemporaryDirectory())
            src = Path(td) / "private-source.fhr.fa"
            make_valid_fhr_fasta(src)
            owner, ref, _attachment = register_attachment(src, actor_id="u1", host_object_id="embedded")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="embedded",
                    host_revision_id="r1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="private-file",
                    source_revision_id="fr1",
                    generated_metadata=metadata,
                ),
            )
            return sub, src, owner, ref

        def test_embedded_metadata_comes_from_selected_source_not_duplicate_payload(
            self,
        ):
            import json

            for replacement in (None, META):
                sub, src, owner, ref = self.embedded_submission(replacement)
                document = json.loads(build_download_artifact(sub, "json").content)
                self.assertEqual(document["genome"], "Testus synthetica")
                self.assertEqual(document["taxon"]["name"], "Testus synthetica")
                self.assertEqual(document["metadataAuthor"][0]["name"], "Test Author")
                page = render_article_html(sub)
                self.assertNotIn("Arabidopsis", page)
                self.assertNotIn(str(src), page)
                self.assertNotIn("file://", page)
                self.assertIn('href="?download=source"', page)
                # Replacing the stored attachment is detected: the submission
                # stays bound to the bytes it captured.
                changed = src.parent / "changed.fhr.fa"
                make_valid_fhr_fasta(changed, genome="Replacedus")
                replace_attachment(owner, ref, changed, actor_id="u1")
                with self.assertRaises(ArticleRenderError):
                    build_download_artifact(sub, "json")

        def test_metadata_fields_have_accessible_labels_and_preserve_microdata(self):
            from html.parser import HTMLParser

            sub, _src, _owner, _ref = self.embedded_submission()

            class TableParser(HTMLParser):
                def __init__(self):
                    super().__init__()
                    self.headers = []
                    self.scopes = []
                    self.tables = 0

                def handle_starttag(self, tag, attrs):
                    attrs = dict(attrs)
                    if tag == "table":
                        self.tables += 1
                    if tag == "th":
                        self.headers.append(attrs.get("scope"))
                    if "itemscope" in attrs:
                        self.scopes.append(attrs)

            parser = TableParser()
            parser.feed(render_article_html(sub))
            self.assertGreaterEqual(parser.tables, 1)
            self.assertIn("col", parser.headers)
            self.assertIn("row", parser.headers)
            self.assertTrue(parser.scopes)
            self.assertIn('<th scope="row">genome</th>', render_article_html(sub))

        @override_settings(FHJ_ENABLE_ARTICLE_DEMO=True)
        def test_http_evidence_and_downloads_require_auth_and_object_permission(self):
            from django.test import RequestFactory
            from django.http import Http404
            from types import SimpleNamespace
            from fair_bioheaders_janeway.routes.views import article_demo

            sub, src, _owner, _ref = self.embedded_submission()
            factory = RequestFactory()
            for suffix in ("", "?download=yaml", "?download=json", "?download=source"):
                request = factory.get("/article/" + str(sub.pk) + "/" + suffix)
                request.user = SimpleNamespace(is_authenticated=False)
                self.assertEqual(article_demo(request, sub.pk).status_code, 403)
                request.user = SimpleNamespace(
                    is_authenticated=True, has_perm=lambda *a: False
                )
                self.assertEqual(article_demo(request, sub.pk).status_code, 403)
                request.user = SimpleNamespace(
                    is_authenticated=True, has_perm=lambda perm, obj=None: obj is None
                )
                with self.assertRaises(Http404):
                    article_demo(request, sub.pk)
                request.user = SimpleNamespace(
                    is_authenticated=True,
                    has_perm=lambda perm, obj=None: obj is None or obj.pk == sub.pk,
                )
                response = article_demo(request, sub.pk)
                self.assertEqual(response.status_code, 200)
                if suffix == "?download=source":
                    self.assertEqual(
                        b"".join(response.streaming_content), src.read_bytes()
                    )
                    self.assertNotIn(str(src), response["Content-Disposition"])
                else:
                    self.assertNotIn(str(src).encode(), response.content)
                response.close()
            # The authorized attachment download also rejects an altered revision.
            changed = src.parent / "changed.fhr.fa"
            make_valid_fhr_fasta(changed, genome="Replacedus")
            replace_attachment(_owner, _ref, changed, actor_id="u1")
            request = factory.get("/article/" + str(sub.pk) + "/?download=source")
            request.user = SimpleNamespace(
                is_authenticated=True, has_perm=lambda *a: True
            )
            self.assertEqual(article_demo(request, sub.pk).status_code, 409)

        @override_settings(FHJ_ENABLE_ARTICLE_DEMO=False)
        def test_demo_is_explicitly_disabled_by_default(self):
            from django.test import RequestFactory
            from django.http import Http404
            from fair_bioheaders_janeway.routes.views import article_demo

            with self.assertRaises(Http404):
                article_demo(RequestFactory().get("/article/1/"), 1)

        def test_historical_pass_is_not_presented_as_current_after_invalidation(self):
            from fair_bioheaders_janeway.routes.services import apply_metadata_change

            sub, _src, _owner, _ref = self.embedded_submission()
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            record = sub.verification_records.latest("created_at")
            record.result_json["provenance"]["escape_control"] = "<script>"
            record.save(update_fields=["result_json"])
            sub = apply_metadata_change(sub.pk, actor=actor(), generated_metadata=META)
            page = render_article_html(sub)
            self.assertIn(
                "Current submission verification: <strong>invalidated</strong>", page
            )
            self.assertIn("historical snapshot", page)
            self.assertIn("stale at completion=False", page)
            self.assertIn(record.source_sha256, page)
            self.assertIn(record.created_at.isoformat(), page)
            self.assertIn("Recorded tool and schema provenance", page)
            self.assertIn("worker_contract_version", page)
            self.assertIn("schema_provenance", page)
            self.assertIn("&lt;script&gt;", page)
            self.assertNotIn("<script>", page)
            self.assertNotIn(">(verified)<", page)

        @override_settings(FHJ_DEMO_MAX_SOURCE_BYTES=1)
        def test_embedded_source_limit_fails_closed(self):
            sub, _src, _owner, _ref = self.embedded_submission()
            with self.assertRaises(ArticleRenderError):
                render_article_html(sub)

        def test_extension_omission_is_disclosed_and_table_matches_download(self):
            import json

            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="extensions",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META
                    | {"x-demo": {"private": "not in the microdata format"}},
                ),
            )
            page = render_article_html(sub)
            document = json.loads(build_download_artifact(sub, "json").content)
            self.assertIn(
                "extension fields are not written to HTML microdata: x-demo", page
            )
            self.assertNotIn('<th scope="row">x-demo</th>', page)
            self.assertNotIn("x-demo", document)
            self.assertNotIn("not in the microdata format", page)
            for key in document:
                self.assertIn('<th scope="row">' + key + "</th>", page)

        @override_settings(FHJ_ENABLE_ARTICLE_DEMO=True)
        def test_shared_export_failure_becomes_controlled_http_error(self):
            from django.test import RequestFactory
            from types import SimpleNamespace
            from fair_bioheaders_janeway.routes.views import article_demo

            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="malformed",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META
                    | {"schema": "https://w3id.org/fair-bioheaders/fhp/v0.6.0"},
                ),
            )
            for suffix in ("", "?download=yaml", "?download=json"):
                request = RequestFactory().get("/article/" + str(sub.pk) + "/" + suffix)
                request.user = SimpleNamespace(
                    is_authenticated=True, has_perm=lambda *a: True
                )
                response = article_demo(request, sub.pk)
                self.assertEqual(response.status_code, 400)
                self.assertNotIn(b"Traceback", response.content)


if HAS_DJANGO:

    @override_settings(
        FHJ_ENABLE_FORM_ROUTE=True,
        FHJ_ENABLE_REFERENCE_ROUTE=True,
        FHJ_ENABLE_HYBRID_ROUTE=False,
    )
    class DetachedMetadataDocumentTests(TestCase):
        """A metadata document supplied separately from the data file it describes.

        The connected data file of a detached submission carries no FH* header,
        so the correspondence between the supplied document and the connected
        bytes is what the verification establishes.
        """

        def setUp(self):
            import tempfile
            import shutil

            from bioheaders import fhr as fhr_class

            from fair_bioheaders_janeway.routes import records

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.carrier = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.carrier)
            self.values = records.record_values(records.read_record(self.carrier))
            header = records.carrier_header_bytes(self.carrier.read_bytes(), "fasta")
            self.raw = self.td / "assembly-data.fasta"
            self.raw.write_bytes(self.carrier.read_bytes()[len(header):])
            self.document = self.td / "assembly-metadata.yaml"
            self.document.write_text(
                fhr_class(**self.values).output_yaml(), encoding="utf-8"
            )

        def detached_submission(self, document=None, source=None, owner=None):
            source = source or self.raw
            document = document or self.document
            owner = owner or register_attachment(source, actor_id="u1", host_object_id="detached")[0]
            ref = register_attachment(source, owner=owner, actor_id="u1", host_object_id="detached")[1]
            document_ref = register_attachment(
                document, owner=owner, actor_id="u1", host_object_id="detached"
            )[1]
            submission = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="detached",
                    host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                    metadata_attachment_ref=document_ref,
                    metadata_object_id="metadata",
                    metadata_revision_id="mr1",
                ),
            )
            return submission, owner, ref, document_ref

        def test_detached_document_is_verified_against_the_connected_data(self):
            sub, _owner, _ref, _doc = self.detached_submission()
            before = render_article_html(sub)
            self.assertNotIn(">(verified)<", before)
            self.assertIn("Detached metadata document", before)

            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            after = render_article_html(sub)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertIn('class="fh-verified-link muted"', after)
            # The table states the values of the verified assembly.
            self.assertIn("Testus synthetica", after)
            self.assertIn("Test Author", after)

        def test_detached_document_that_does_not_describe_the_data_is_not_verified(self):
            from bioheaders import fhr as fhr_class

            other = dict(self.values)
            other["checksum"] = "A" * 43 + "="
            wrong = self.td / "wrong-metadata.yaml"
            wrong.write_text(fhr_class(**other).output_yaml(), encoding="utf-8")
            sub, _owner, _ref, _doc = self.detached_submission(document=wrong)
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            self.assertEqual(sub.verification_status, STATUS_FAIL)
            html = render_article_html(sub)
            self.assertNotIn(">(verified)<", html)
            self.assertIn("does not match", html)

        def test_tampered_data_breaks_the_detached_correspondence(self):
            tampered = self.td / "tampered-data.fasta"
            tampered.write_bytes(self.raw.read_bytes().replace(b"ACGTACGT", b"ACGTACGA"))
            sub, _owner, _ref, _doc = self.detached_submission(source=tampered)
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            self.assertEqual(sub.verification_status, STATUS_FAIL)
            self.assertNotIn(">(verified)<", render_article_html(sub))

        def test_changed_metadata_document_invalidates_the_evidence(self):
            from fair_bioheaders_janeway.routes.services import (
                apply_detached_metadata_change,
            )

            sub, _owner, _ref, _doc = self.detached_submission()
            sub = dispatch_verification(sub.pk, actor=actor(), timeout_s=120.0)
            self.assertEqual(sub.verification_status, STATUS_PASS)

            replacement = self.td / "replacement-metadata.yaml"
            replacement.write_bytes(self.document.read_bytes())
            replacement_ref = register_attachment(
                replacement, owner=_owner, actor_id="u1", host_object_id="detached"
            )[1]
            sub = apply_detached_metadata_change(
                sub.pk,
                actor=actor(),
                new_metadata_attachment_ref=replacement_ref,
                new_metadata_object_id="metadata",
                new_metadata_revision_id="mr2",
            )
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertNotIn(">(verified)<", render_article_html(sub))

        def test_rendered_table_is_the_machine_readable_microdata(self):
            from bioheaders import fhr as fhr_class

            sub, _owner, _ref, _doc = self.detached_submission()
            table = render_metadata_microdata_table(sub)
            parsed = fhr_class()
            parsed.input_microdata(table)
            self.assertEqual(
                parsed.output_yaml(), fhr_class(**self.values).output_yaml()
            )
            # The export is generated from that same table.
            document = build_download_artifact(sub, "yaml").content.decode("utf-8")
            self.assertEqual(document, parsed.output_yaml())

        def test_file_bound_header_download_matches_the_connected_file(self):
            from bioheaders import fhr as fhr_class

            sub, _owner, _ref, _doc = self.detached_submission()
            artifact = build_download_artifact(sub, "header")
            self.assertEqual(
                artifact.content,
                fhr_class(**self.values).output_fasta().encode("utf-8"),
            )
            self.assertEqual(artifact.media_type, "text/plain")

        def test_embedded_header_download_is_the_carrier_bytes(self):
            owner, ref, attachment = register_attachment(self.carrier, actor_id="u1", host_object_id="embedded")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="embedded",
                    host_revision_id="r1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            artifact = build_download_artifact(sub, "header")
            self.assertEqual(
                artifact.content,
                self.carrier.read_bytes()[
                    : len(self.carrier.read_bytes())
                    - len(self.raw.read_bytes())
                ],
            )

        def test_metadata_only_has_no_file_bound_header_download(self):
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="meta-only",
                    host_revision_id="r1",
                    metadata_source=METADATA_GENERATED,
                    connection_mode=CONNECTION_NONE,
                    generated_metadata=META,
                ),
            )
            with self.assertRaises(ArticleRenderError):
                build_download_artifact(sub, "header")

        def test_page_exposes_no_local_path_and_no_file_url(self):
            sub, _owner, _ref, _doc = self.detached_submission()
            page = render_article_html(sub)
            self.assertNotIn("file://", page)
            self.assertNotIn(str(self.td), page)
            self.assertNotIn(str(self.raw), page)
            self.assertIn("?download=source", page)
            self.assertIn("?download=metadata", page)

        def test_supplied_payload_that_contradicts_the_file_is_disclosed(self):
            # The connected file is the verified revision; a payload that
            # disagrees with it is not displayed as the approved values.
            owner, ref, attachment = register_attachment(self.carrier, actor_id="u1", host_object_id="contradiction")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="contradiction",
                    host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                    generated_metadata=META | {"genome": "Payload that is not in the file"},
                ),
            )
            page = render_article_html(sub)
            self.assertNotIn("Payload that is not in the file", page)
            self.assertIn("Testus synthetica", page)
            self.assertIn("differs from it", page)

    @override_settings(
        FHJ_ENABLE_FORM_ROUTE=True,
        FHJ_ENABLE_REFERENCE_ROUTE=True,
        FHJ_ENABLE_HYBRID_ROUTE=False,
    )
    class SuppliedPayloadWithoutDocumentTests(TestCase):
        """A supplied payload with a connected file that carries no FH* header."""

        def test_payload_is_used_when_the_connected_file_has_no_header(self):
            import tempfile
            import shutil

            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            raw = td / "data.fasta"
            raw.write_bytes(b">chr1\nACGTACGT\n")
            owner, ref, attachment = register_attachment(raw, actor_id="u1", host_object_id="payload")
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="payload",
                    host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                    generated_metadata=META,
                ),
            )
            page = render_article_html(sub)
            self.assertIn('<th scope="row">genome</th>', page)
            self.assertIn("Demo genome", page)

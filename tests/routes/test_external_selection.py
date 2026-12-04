# MPL-2.0
"""#16 bounded local-fixture external selection tests.

Deterministic local repository-response fixtures only: no network access, no
live-provider compatibility, no URL downloader. Covers single/multiple files,
version changes, missing files, ambiguous selections, archive-member
unsupported results, byte-identity mismatch, stale verification, revision
preservation and route-disable gating.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

try:
    import django as _django  # noqa: F401
    from django.test import TestCase, override_settings
    HAS_DJANGO = True
except Exception:  # pragma: no cover - contract-test env has no Django
    HAS_DJANGO = False
    TestCase = object  # type: ignore[assignment]
    override_settings = lambda *a, **k: (lambda f: f)  # type: ignore[assignment]

from fair_bioheaders_janeway.routes import external
from fair_bioheaders_janeway.routes.enums import (
    CONNECTION_EXTERNAL,
    CONNECTION_LOCAL,
    METADATA_GENERATED,
    METADATA_SUPPLIED,
    ROUTE_FORM,
    ROUTE_HYBRID,
    ROUTE_REFERENCE,
    STATUS_ERROR,
    STATUS_FAIL,
    STATUS_INVALIDATED,
    STATUS_NOT_RUN,
    STATUS_PASS,
    STATUS_PENDING,
    STATUS_STALE,
    STATUS_UNSUPPORTED,
)
from fair_bioheaders_janeway.routes.models import RouteSubmission
from fair_bioheaders_janeway.routes.permissions import (
    Actor,
    PERM_MANAGE_VERIFICATION,
    PERM_SUBMIT_FORM,
    PERM_SUBMIT_HYBRID,
    PERM_SUBMIT_REFERENCE,
    RouteDisabled,
)
from fair_bioheaders_janeway.routes.services import (
    SubmissionInput,
    RouteServiceError,
    apply_host_revision_change,
    apply_route_disabled,
    apply_source_change,
    create_submission,
    dispatch_verification,
    publication_blockers,
    select_external_file,
)
try:
    from conftest import make_valid_fhr_fasta, register_attachment
except Exception:  # pragma: no cover
    from tests.conftest import make_valid_fhr_fasta, register_attachment


def _sha256(path: Path) -> tuple[str, int]:
    b = path.read_bytes()
    return hashlib.sha256(b).hexdigest(), len(b)


def actor_all() -> Actor:
    return Actor(
        user_id="u1",
        permissions=frozenset({PERM_SUBMIT_FORM, PERM_SUBMIT_REFERENCE, PERM_SUBMIT_HYBRID, PERM_MANAGE_VERIFICATION}),
    )


def build_fixture_root(tmp: Path, records: dict, files: dict[tuple[str, str, str], bytes]) -> Path:
    """Create a deterministic local fixture repository (records.json + bytes)."""
    (tmp / "records.json").write_text(json.dumps(records, sort_keys=True), encoding="utf-8")
    for (record_id, version, name), content in files.items():
        dest = tmp / "files" / record_id / version / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    return tmp


def file_entry(name: str, content: bytes, **extra) -> dict:
    sha, size = hashlib.sha256(content).hexdigest(), len(content)
    return {"name": name, "sha256": sha, "size_bytes": size, **extra}


DOI_URL = "https://doi.org/10.1234/demo.1"
DOI_BARE = "10.1234/demo.1"
ACCESSION = "GCA_000001405.29"


def make_external_submission(route=ROUTE_REFERENCE, metadata_source=METADATA_SUPPLIED, reference=DOI_URL, **kw) -> RouteSubmission:
    return create_submission(
        actor_all(),
        SubmissionInput(
            route=route,
            surface="journal",
            host_object_id="art-1",
            host_revision_id="rev-1",
            metadata_source=metadata_source,
            connection_mode=CONNECTION_EXTERNAL,
            external_reference=reference,
            generated_metadata=kw.pop("generated_metadata", {"genome": "Testus synthetica"}),
            **kw,
        ),
    )


if HAS_DJANGO:
    class ExternalSelectionTests(TestCase):
        def setUp(self):
            self.tmp = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
            self.capture = self.tmp / "capture"
            self.content_a = b">chr1\nACGTACGT\n"
            self.content_b = b">chr2\nTTTTAAAA\n"

        def _routes_on(self, **extra):
            base = dict(
                FHJ_ENABLE_REFERENCE_ROUTE=True,
                FHJ_ENABLE_HYBRID_ROUTE=True,
                FHJ_EXTERNAL_CAPTURE_DIR=str(self.capture),
            )
            base.update(extra)
            return override_settings(**base)

        def _single_file_fixture(self, identifier=DOI_URL, content=None):
            content = content if content is not None else self.content_a
            records = {
                identifier: {
                    "provider": "local-fixture",
                    "record_id": "rec-1",
                    "version": "1",
                    "files": [file_entry("assembly.fa", content)],
                }
            }
            return build_fixture_root(self.tmp, records, {("rec-1", "1", "assembly.fa"): content})

        def test_single_file_auto_selection_records_exact_identity(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
            self.assertEqual(sub.external_selection_status, "selected")
            self.assertEqual(sub.external_reference, DOI_URL)  # submitted identifier preserved verbatim
            self.assertEqual(sub.external_record_id, "rec-1")
            self.assertEqual(sub.external_record_version, "1")
            self.assertEqual(sub.external_file_name, "assembly.fa")
            sha, size = hashlib.sha256(self.content_a).hexdigest(), len(self.content_a)
            self.assertEqual(sub.external_file_sha256, sha)
            self.assertEqual(sub.external_observed_sha256, sha)
            self.assertEqual(sub.external_download_status, "downloaded")
            self.assertEqual(sub.external_byte_verification_status, STATUS_PASS)
            # distinct states recorded; byte-verified is NOT FH-verified
            self.assertEqual(sub.verification_status, STATUS_PENDING)
            self.assertTrue(sub.external_selection_evidence["states"]["byte_verified"])
            self.assertEqual(sub.source_sha256, sha)
            self.assertTrue(Path(sub.source_path).is_file())
            self.assertNotIn("external_byte_verification_not_pass:#16", publication_blockers(sub))
            self.assertIn("verification_status=pending", publication_blockers(sub))

        def test_multiple_files_require_explicit_selection(self):
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-multi",
                    "version": "1",
                    "files": [file_entry("a.fa", self.content_a), file_entry("b.fa", self.content_b)],
                }
            }
            root = build_fixture_root(self.tmp, records, {
                ("rec-multi", "1", "a.fa"): self.content_a,
                ("rec-multi", "1", "b.fa"): self.content_b,
            })
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertEqual(sub.external_selection_status, "error")
                self.assertIn("ambiguous_selection", sub.external_selection_detail)
                self.assertEqual(sub.verification_status, STATUS_ERROR)
                self.assertTrue(sub.attached_file_failure)
                self.assertIn("external_selection_error:#16", publication_blockers(sub))
                # explicit selection resolves the ambiguity
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root), selected_file="b.fa")
                self.assertEqual(sub.external_selection_status, "selected")
                self.assertEqual(sub.external_file_name, "b.fa")
                self.assertEqual(sub.external_byte_verification_status, STATUS_PASS)

        def test_missing_selected_file_rejected(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root), selected_file="nope.fa")
            self.assertEqual(sub.external_selection_status, "error")
            self.assertIn("missing_file", sub.external_selection_detail)
            self.assertTrue(sub.attached_file_failure)

        def test_version_ambiguity_and_explicit_version(self):
            records = {
                "GCA_000001405": {
                    "provider": "local-fixture",
                    "record_id": "rec-ver",
                    "versions": ["28", "29"],
                    "files_by_version": {
                        "28": [file_entry("old.fa", self.content_b)],
                        "29": [file_entry("new.fa", self.content_a)],
                    },
                }
            }
            root = build_fixture_root(self.tmp, records, {
                ("rec-ver", "28", "old.fa"): self.content_b,
                ("rec-ver", "29", "new.fa"): self.content_a,
            })
            with self._routes_on():
                # bare accession without version -> ambiguous, never latest-by-default
                sub = make_external_submission(reference="GCA_000001405")
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertIn("version_ambiguous", sub.external_selection_detail)
                # accession version pins the exact version
                sub = make_external_submission(reference=ACCESSION)
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertEqual(sub.external_record_version, "29")
                self.assertEqual(sub.external_file_name, "new.fa")
                # explicit version selection also works
                sub2 = make_external_submission(reference="GCA_000001405")
                sub2 = select_external_file(sub2.pk, actor=actor_all(), fixture_root=str(root), selected_version="28")
                self.assertEqual(sub2.external_record_version, "28")
                self.assertEqual(sub2.external_file_name, "old.fa")

        def test_version_change_invalidates_prior_evidence(self):
            records = {
                "GCA_000001405": {
                    "provider": "local-fixture",
                    "record_id": "rec-ver",
                    "versions": ["28", "29"],
                    "files_by_version": {
                        "28": [file_entry("old.fa", self.content_b)],
                        "29": [file_entry("new.fa", self.content_a)],
                    },
                }
            }
            root = build_fixture_root(self.tmp, records, {
                ("rec-ver", "28", "old.fa"): self.content_b,
                ("rec-ver", "29", "new.fa"): self.content_a,
            })
            with self._routes_on():
                sub = make_external_submission(reference=ACCESSION)
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                # simulate prior approval/verification evidence
                sub.verification_status = STATUS_PASS
                sub.approval_status = STATUS_PASS
                sub.save()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root), selected_version="28")
            self.assertEqual(sub.external_record_version, "28")
            self.assertEqual(sub.approval_status, STATUS_PENDING)
            self.assertNotEqual(sub.verification_status, STATUS_PASS)
            self.assertNotEqual(sub.approval_status, STATUS_PASS)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        def test_archive_member_selection_unsupported(self):
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-arch",
                    "version": "1",
                    "files": [file_entry("bundle.tar.gz", self.content_a, archive=True, members=["inner.fa"])],
                }
            }
            root = build_fixture_root(self.tmp, records, {("rec-arch", "1", "bundle.tar.gz"): self.content_a})
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root), selected_member="inner.fa")
            self.assertEqual(sub.external_selection_status, "unsupported")
            self.assertIn("unsupported_archive_member", sub.external_selection_detail)
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
            self.assertEqual(sub.external_download_status, "unsupported")

        def test_byte_mismatch_is_downloaded_but_not_byte_verified(self):
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-1",
                    "version": "1",
                    # repository-recorded digest deliberately wrong
                    "files": [{"name": "assembly.fa", "sha256": "0" * 64, "size_bytes": len(self.content_a)}],
                }
            }
            root = build_fixture_root(self.tmp, records, {("rec-1", "1", "assembly.fa"): self.content_a})
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
            self.assertEqual(sub.external_selection_status, "selected")
            self.assertEqual(sub.external_download_status, "downloaded")
            self.assertEqual(sub.external_byte_verification_status, STATUS_FAIL)
            self.assertFalse(sub.external_selection_evidence["states"]["byte_verified"])
            self.assertEqual(sub.verification_status, STATUS_FAIL)
            self.assertTrue(sub.attached_file_failure)
            self.assertIn("external_byte_verification_not_pass:#16", publication_blockers(sub))

        def test_unsupported_provider_and_identifier(self):
            records = {DOI_URL: {"provider": "live-doi", "record_id": "rec-x", "version": "1", "files": []}}
            root = build_fixture_root(self.tmp, records, {})
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertEqual(sub.external_selection_status, "unsupported")
                self.assertIn("unsupported_provider", sub.external_selection_detail)
                sub2 = make_external_submission(reference="https://example.org/some/file")
                sub2 = select_external_file(sub2.pk, actor=actor_all(), fixture_root=str(root))
                self.assertEqual(sub2.external_selection_status, "unsupported")
                self.assertIn("unsupported_provider", sub2.external_selection_detail)

        def test_capture_limit_and_path_confinement(self):
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-1",
                    "version": "1",
                    "files": [file_entry("assembly.fa", self.content_a)],
                }
            }
            root = build_fixture_root(self.tmp, records, {("rec-1", "1", "assembly.fa"): self.content_a})
            with self._routes_on(FHJ_EXTERNAL_MAX_SOURCE_BYTES=4):
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertIn("capture_limit_exceeded", sub.external_selection_detail)
            # A fixture file name that actually resolves OUTSIDE the fixture root
            # must trigger the confinement guard specifically (not merely a
            # missing-file result).
            records[DOI_URL]["files"] = [{"name": "../../../../escape.fa", "sha256": "0" * 64, "size_bytes": 1}]
            (root / "records.json").write_text(json.dumps(records), encoding="utf-8")
            with self._routes_on():
                sub2 = make_external_submission()
                sub2 = select_external_file(sub2.pk, actor=actor_all(), fixture_root=str(root))
                self.assertIn("capture_unavailable", sub2.external_selection_detail)
                self.assertIn("escapes the fixture root", sub2.external_selection_detail)
            # An absolute-path name must also be confined.
            records[DOI_URL]["files"] = [{"name": "/tmp/fhj-escape.fa", "sha256": "0" * 64, "size_bytes": 1}]
            (root / "records.json").write_text(json.dumps(records), encoding="utf-8")
            with self._routes_on():
                sub3 = make_external_submission()
                sub3 = select_external_file(sub3.pk, actor=actor_all(), fixture_root=str(root))
                self.assertIn("escapes the fixture root", sub3.external_selection_detail)
            # Record entry present but fixture bytes absent -> capture_unavailable.
            records[DOI_URL]["files"] = [file_entry("ghost.fa", self.content_a)]
            (root / "records.json").write_text(json.dumps(records), encoding="utf-8")
            with self._routes_on():
                sub4 = make_external_submission()
                sub4 = select_external_file(sub4.pk, actor=actor_all(), fixture_root=str(root))
                self.assertIn("capture_unavailable", sub4.external_selection_detail)
                self.assertIn("not present", sub4.external_selection_detail)

        def test_capture_failure_after_success_clears_stale_identity(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                self.assertEqual(sub.external_selection_status, "selected")
                self.assertTrue(sub.external_record_id)
                # Remove the fixture bytes, then re-select: capture fails and the
                # prior selection/capture identity must not remain as current.
                (root / "files" / "rec-1" / "1" / "assembly.fa").unlink()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
            self.assertEqual(sub.external_selection_status, "error")
            self.assertIn("capture_unavailable", sub.external_selection_detail)
            self.assertEqual(sub.external_record_id, "")
            self.assertEqual(sub.external_file_name, "")
            self.assertEqual(sub.external_file_sha256, "")
            self.assertEqual(sub.external_observed_sha256, "")
            self.assertEqual(sub.source_path, "")
            self.assertEqual(sub.source_sha256, "")
            self.assertEqual(sub.external_selection_evidence["state"], "capture_failed")
            self.assertTrue(sub.external_selection_evidence["prior_selection_cleared"])
            self.assertTrue(sub.attached_file_failure)
            self.assertIn("external_selection_error:#16", publication_blockers(sub))

        def test_capture_paths_are_exclusive_and_prior_capture_preserved(self):
            # Names that sanitize identically must NOT share a capture path.
            content_plus = b">a\nACGT\n"
            content_under = b">b\nTTTT\n"
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-collide",
                    "version": "1",
                    "files": [file_entry("a+b.fa", content_plus), file_entry("a_b.fa", content_under)],
                }
            }
            root = build_fixture_root(self.tmp, records, {
                ("rec-collide", "1", "a+b.fa"): content_plus,
                ("rec-collide", "1", "a_b.fa"): content_under,
            })
            with self._routes_on():
                sub1 = make_external_submission()
                sub1 = select_external_file(sub1.pk, actor=actor_all(), fixture_root=str(root), selected_file="a+b.fa")
                sub2 = make_external_submission()
                sub2 = select_external_file(sub2.pk, actor=actor_all(), fixture_root=str(root), selected_file="a_b.fa")
            self.assertNotEqual(sub1.source_path, sub2.source_path)
            self.assertEqual(Path(sub1.source_path).read_bytes(), content_plus)
            self.assertEqual(Path(sub2.source_path).read_bytes(), content_under)
            # failed capture cleanup must not delete the earlier capture
            (root / "files" / "rec-collide" / "1" / "a_b.fa").unlink()
            with self._routes_on():
                sub2 = select_external_file(sub2.pk, actor=actor_all(), fixture_root=str(root), selected_file="a_b.fa")
            self.assertEqual(sub2.external_selection_status, "error")
            self.assertEqual(Path(sub1.source_path).read_bytes(), content_plus)

        def test_capture_dir_unusable_records_failure(self):
            root = self._single_file_fixture()
            blocker = self.tmp / "not-a-dir"
            blocker.write_text("file, not directory", encoding="utf-8")
            with self._routes_on(FHJ_EXTERNAL_CAPTURE_DIR=str(blocker)):
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
            self.assertEqual(sub.external_selection_status, "error")
            self.assertIn("capture_unavailable", sub.external_selection_detail)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_FAIL)

        def test_apply_source_change_rejected_for_external_capture(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                with self.assertRaises(RouteServiceError):
                    apply_source_change(
                        sub.pk, actor=actor_all(),
                        new_source_attachment_ref="other.fa",
                        new_source_object_id="other", new_source_revision_id="other-rev",
                    )
                refreshed = RouteSubmission.objects.get(pk=sub.pk)
                self.assertEqual(refreshed.external_selection_status, "selected")
                self.assertEqual(refreshed.external_byte_verification_status, STATUS_PASS)

        def test_dispatch_rejects_desynchronized_capture_identity(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                # Simulate a replaced capture identity (defense in depth even if
                # the service guard is bypassed by direct model manipulation).
                sub.source_sha256 = "f" * 64
                sub.save()
                sub = dispatch_verification(sub.pk, actor=actor_all())
            self.assertEqual(sub.verification_status, STATUS_STALE)
            self.assertIn("does not match the recorded external selection", sub.verification_detail)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        def test_selection_rejected_for_non_external_connection(self):
            local = self.tmp / "local.fa"
            local.write_bytes(self.content_a)
            owner, ref, _attachment = register_attachment(
                local, actor_id="u1", host_object_id="art-2"
            )
            with override_settings(FHJ_ENABLE_FORM_ROUTE=True):
                sub = create_submission(
                    actor_all(),
                    SubmissionInput(
                        route=ROUTE_FORM,
                        surface="journal",
                        host_object_id="art-2",
                        host_revision_id="rev-1",
                        metadata_source=METADATA_GENERATED,
                        connection_mode=CONNECTION_LOCAL,
                        attachment_owner=owner,
                        source_attachment_ref=ref,
                        source_object_id="local-1",
                        source_revision_id="lrev-1",
                        generated_metadata={"genome": "Testus synthetica"},
                    ),
                )
                with self.assertRaises(RouteServiceError):
                    select_external_file(sub.pk, actor=actor_all(), fixture_root=str(self.tmp))

        def test_host_revision_change_preserves_selection_invalidates_evidence(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                sub.verification_status = STATUS_PASS
                sub.approval_status = STATUS_PASS
                sub.save()
                sub = apply_host_revision_change(sub.pk, actor=actor_all(), new_host_revision_id="rev-2")
            self.assertEqual(sub.host_revision_id, "rev-2")
            self.assertEqual(sub.external_selection_status, "selected")
            self.assertEqual(sub.external_file_name, "assembly.fa")
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertEqual(sub.approval_status, STATUS_INVALIDATED)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        def test_route_disable_prevents_new_selection_preserves_records(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
            with override_settings(FHJ_ENABLE_REFERENCE_ROUTE=False, FHJ_ENABLE_HYBRID_ROUTE=False):
                with self.assertRaises(RouteDisabled):
                    select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root), selected_file="assembly.fa")
                # existing record is preserved, not hidden/deleted
                refreshed = RouteSubmission.objects.get(pk=sub.pk)
                self.assertEqual(refreshed.external_selection_status, "selected")
                self.assertEqual(refreshed.external_file_name, "assembly.fa")
                marked = apply_route_disabled(sub.pk, actor=actor_all(), route=ROUTE_REFERENCE)
                self.assertEqual(marked.external_file_name, "assembly.fa")
                self.assertFalse(marked.route_enabled_at_submission)

        def test_external_detached_metadata_dispatch_is_honestly_unsupported(self):
            root = self._single_file_fixture()
            meta = self.tmp / "meta.yaml"
            meta.write_text("genome: Testus synthetica\n", encoding="utf-8")
            with self._routes_on():
                owner, meta_ref, _meta_attachment = register_attachment(
                    meta, actor_id="u1", host_object_id="art-1"
                )
                sub = make_external_submission(
                    attachment_owner=owner,
                    metadata_attachment_ref=meta_ref,
                    metadata_object_id="meta-1",
                    metadata_revision_id="mrev-1",
                )
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                sub = dispatch_verification(sub.pk, actor=actor_all())
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
            self.assertIn("outside this bounded slice", sub.verification_detail)

        def test_dispatch_requires_selection_and_byte_verification(self):
            root = self._single_file_fixture()
            with self._routes_on():
                sub = make_external_submission()
                sub = dispatch_verification(sub.pk, actor=actor_all())
                self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
                self.assertIn("pending_dependency:#16", sub.verification_detail)
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                # force a mismatch state to prove fail-closed dispatch
                sub.external_byte_verification_status = STATUS_FAIL
                sub.save()
                sub = dispatch_verification(sub.pk, actor=actor_all())
                self.assertEqual(sub.verification_status, STATUS_FAIL)
                self.assertTrue(sub.attached_file_failure)

    class ExternalWorkerIntegrationTests(TestCase):
        """FH semantics stay in the installed Tools-Python/Rust worker path."""

        def setUp(self):
            self.tmp = Path(self.enterContext(__import__("tempfile").TemporaryDirectory()))
            self.capture = self.tmp / "capture"

        def _fixture_with_fhr(self):
            fhr = make_valid_fhr_fasta(self.tmp / "external.fhr.fa")
            content = fhr.read_bytes()
            records = {
                DOI_URL: {
                    "provider": "local-fixture",
                    "record_id": "rec-fhr",
                    "version": "1",
                    "files": [file_entry("external.fhr.fa", content)],
                }
            }
            return build_fixture_root(self.tmp, records, {("rec-fhr", "1", "external.fhr.fa"): content})

        def test_worker_verifies_captured_external_bytes_and_stale_guard(self):
            pytest.importorskip("bioheaders")
            root = self._fixture_with_fhr()
            with override_settings(
                FHJ_ENABLE_REFERENCE_ROUTE=True,
                FHJ_EXTERNAL_CAPTURE_DIR=str(self.capture),
            ):
                sub = make_external_submission()
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                sub = dispatch_verification(sub.pk, actor=actor_all())
                self.assertEqual(sub.verification_status, STATUS_PASS)
                self.assertEqual(sub.optional_verified_badge_status, STATUS_PASS)
                self.assertTrue(sub.external_selection_evidence["states"]["byte_verified"])
                # stale verification: captured bytes changed after selection
                Path(sub.source_path).write_bytes(b">chr1\nCCCCCCCC\n")
                sub = dispatch_verification(sub.pk, actor=actor_all())
                self.assertEqual(sub.verification_status, STATUS_STALE)
                self.assertTrue(sub.attached_file_failure)
                self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        def test_hybrid_form_generated_external_gets_no_badge(self):
            pytest.importorskip("bioheaders")
            root = self._fixture_with_fhr()
            with override_settings(
                FHJ_ENABLE_HYBRID_ROUTE=True,
                FHJ_EXTERNAL_CAPTURE_DIR=str(self.capture),
            ):
                sub = make_external_submission(route=ROUTE_HYBRID, metadata_source=METADATA_GENERATED)
                sub = select_external_file(sub.pk, actor=actor_all(), fixture_root=str(root))
                sub = dispatch_verification(sub.pk, actor=actor_all())
            self.assertFalse(sub.optional_verified_badge_allowed)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)

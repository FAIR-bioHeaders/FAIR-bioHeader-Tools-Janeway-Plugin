# MPL-2.0
from __future__ import annotations

import hashlib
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

from fair_bioheaders_janeway.routes.enums import (
    CONNECTION_EXTERNAL,
    CONNECTION_LOCAL,
    CONNECTION_NONE,
    METADATA_EMBEDDED,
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
from fair_bioheaders_janeway.routes.models import FHVerificationRecord, RouteSubmission
from fair_bioheaders_janeway.routes.permissions import (
    Actor,
    PERM_MANAGE_VERIFICATION,
    PERM_SUBMIT_FORM,
    PERM_SUBMIT_HYBRID,
    PERM_SUBMIT_REFERENCE,
    RouteDisabled,
    RoutePermissionDenied,
)
from fair_bioheaders_janeway.routes.services import (
    SubmissionInput,
    apply_context_change,
    apply_route_disabled,
    apply_source_change,
    create_submission,
    dispatch_verification,
    invalidate_submission,
    publication_blockers,
)
try:
    from conftest import (
        make_integrity_bad_fhr_fasta,
        make_valid_fhr_fasta,
        register_attachment,
        replace_attachment,
    )
except Exception:  # pragma: no cover
    from tests.conftest import (
        make_integrity_bad_fhr_fasta,
        make_valid_fhr_fasta,
        register_attachment,
        replace_attachment,
    )



def _sha256(path: Path) -> tuple[str, int]:
    b = path.read_bytes()
    return hashlib.sha256(b).hexdigest(), len(b)


def actor_submit_all() -> Actor:
    return Actor(
        user_id="u1",
        permissions=frozenset({PERM_SUBMIT_FORM, PERM_SUBMIT_REFERENCE, PERM_SUBMIT_HYBRID, PERM_MANAGE_VERIFICATION}),
    )


def actor_no_perms() -> Actor:
    return Actor(user_id="u2", permissions=frozenset())


if HAS_DJANGO:
    class RouteSettingsPermissionTests(TestCase):
        @override_settings(FHJ_ENABLE_FORM_ROUTE=False, FHJ_ENABLE_REFERENCE_ROUTE=False, FHJ_ENABLE_HYBRID_ROUTE=False)
        def test_all_routes_disabled_server_side(self):
            actor = actor_submit_all()
            for route, meta, conn in [
                (ROUTE_FORM, METADATA_GENERATED, CONNECTION_NONE),
                (ROUTE_REFERENCE, METADATA_SUPPLIED, CONNECTION_EXTERNAL),
                (ROUTE_HYBRID, METADATA_GENERATED, CONNECTION_EXTERNAL),
            ]:
                with self.assertRaises(RouteDisabled):
                    create_submission(actor, SubmissionInput(
                        route=route, surface="journal", host_object_id="a1", host_revision_id="r1",
                        metadata_source=meta, connection_mode=conn,
                        external_reference="doi:10/x" if conn == CONNECTION_EXTERNAL else None,
                    ))

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=False, FHJ_ENABLE_HYBRID_ROUTE=False)
        def test_independent_enablement_combination(self):
            actor = actor_submit_all()
            # form enabled
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata={"schemaVersion": "2.1"},
            ))
            self.assertEqual(sub.route, ROUTE_FORM)
            # reference/hybrid disabled
            with self.assertRaises(RouteDisabled):
                create_submission(actor, SubmissionInput(
                    route=ROUTE_REFERENCE, surface="journal", host_object_id="a2", host_revision_id="r1",
                    metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_EXTERNAL, external_reference="doi:10/x",
                ))
            with self.assertRaises(RouteDisabled):
                create_submission(actor, SubmissionInput(
                    route=ROUTE_HYBRID, surface="journal", host_object_id="a3", host_revision_id="r1",
                    metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_EXTERNAL, external_reference="doi:10/x",
                    generated_metadata={"schemaVersion": "2.1"},
                ))

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=True, FHJ_ENABLE_HYBRID_ROUTE=True)
        def test_permission_enforced_server_side(self):
            with self.assertRaises(RoutePermissionDenied):
                create_submission(actor_no_perms(), SubmissionInput(
                    route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                    metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                ))

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=True, FHJ_ENABLE_HYBRID_ROUTE=True)
        def test_preserve_existing_submission_when_route_later_disabled(self):
            actor = actor_submit_all()
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_REFERENCE, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_EXTERNAL,
                external_reference="doi:10.1/example", external_selected_file_id=None,
            ))
            pk = sub.pk
            # Disable route in settings - existing record remains queryable/preserved.
            with override_settings(FHJ_ENABLE_REFERENCE_ROUTE=False):
                got = RouteSubmission.objects.get(pk=pk)
                self.assertEqual(got.route, ROUTE_REFERENCE)
                self.assertEqual(got.external_reference, "doi:10.1/example")
                # New submission blocked
                with self.assertRaises(RouteDisabled):
                    create_submission(actor, SubmissionInput(
                        route=ROUTE_REFERENCE, surface="journal", host_object_id="a2", host_revision_id="r1",
                        metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_EXTERNAL,
                        external_reference="doi:10.2/other",
                    ))


    class MetadataOnlyVsAttachedFailureTests(TestCase):
        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_metadata_only_intentionally_no_file(self):
            actor = actor_submit_all()
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata={"title": "draft"},
            ))
            self.assertTrue(sub.intentionally_metadata_only)
            self.assertFalse(sub.attached_file_failure)
            self.assertEqual(sub.verification_status, STATUS_NOT_RUN)
            self.assertFalse(sub.optional_verified_badge_allowed)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertIn("table_download_pending:#17", publication_blockers(sub))

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_attached_file_failure_distinct_from_metadata_only(self):
            actor = actor_submit_all()
            # Create local submission with missing identity -> dispatch marks failure, not metadata-only.
            tmp = Path(self._tmp()) if False else None
            from django.conf import settings as ds
            # use a temp path
            import tempfile, os
            td = tempfile.mkdtemp()
            p = Path(td) / "bad.fhr.fasta"
            make_integrity_bad_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            self.assertFalse(sub.intentionally_metadata_only)
            self.assertEqual(sub.verification_status, STATUS_PENDING)
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertFalse(sub.intentionally_metadata_only)
            self.assertTrue(sub.attached_file_failure)
            self.assertIn(sub.verification_status, {STATUS_FAIL, STATUS_ERROR})
            self.assertEqual(sub.approval_status, STATUS_FAIL)

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_disconnect_file_does_not_bypass_required_failing_check(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            sub = apply_source_change(sub.pk, actor=actor, new_source_attachment_ref="", new_source_object_id="", new_source_revision_id="", reason="disconnected")
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.verification_status, STATUS_FAIL)
            self.assertEqual(sub.approval_status, STATUS_FAIL)
            self.assertIn("required attached source disconnected", sub.verification_detail)
            blockers = publication_blockers(sub)
            self.assertTrue(any("verification_status=fail" in b for b in blockers))


    class InvalidationAndStaleTests(TestCase):
        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_source_change_invalidates_evidence(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            # change source revision
            p2 = Path(td) / "ok2.fhr.fasta"
            make_valid_fhr_fasta(p2, genome="Changedus")
            _owner2, ref2, _attachment2 = register_attachment(p2, owner=owner, actor_id="u1", host_object_id="a1")
            sub = apply_source_change(sub.pk, actor=actor, new_source_attachment_ref=ref2, new_source_object_id="obj1", new_source_revision_id="rev2")
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertEqual(sub.approval_status, STATUS_INVALIDATED)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertEqual(sub.table_status, "invalidated")
            self.assertEqual(sub.download_status, "invalidated")

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_context_change_invalidates_evidence(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            ctx = Path(td) / "ctx.json"
            ctx.write_text("{}", encoding="utf-8")
            _cowner, cref, _cattachment = register_attachment(
                ctx, owner=owner, actor_id="u1"
            , host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
                context_attachment_ref=cref, context_object_id="ctx1", context_revision_id="crev1",
            ))
            ctx2 = Path(td) / "ctx2.json"
            ctx2.write_text("{\"changed\":true}", encoding="utf-8")
            _cowner2, cref2, _cattachment2 = register_attachment(ctx2, owner=owner, actor_id="u1", host_object_id="a1")
            sub = apply_context_change(sub.pk, actor=actor, new_context_attachment_ref=cref2, new_context_object_id="ctx1", new_context_revision_id="crev2")
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertEqual(sub.table_status, "invalidated")

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_stale_worker_result_rejected(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            # Tamper the stored attachment after capture so the worker/adapter
            # sees a stale identity.
            tampered = Path(td) / "tampered.fhr.fasta"
            make_valid_fhr_fasta(tampered)
            tampered.write_text(
                tampered.read_text().replace("ACGTACGT", "ACGTACGA"), encoding="utf-8"
            )
            replace_attachment(owner, ref, tampered, actor_id="u1", host_object_id="a1")
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertIn(sub.verification_status, {STATUS_STALE, STATUS_ERROR, STATUS_FAIL})
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_FAIL)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            # Pre-dispatch stale guard may reject before worker run; either way no pass.

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_metadata_change_invalidates_evidence(self):
            actor = actor_submit_all()
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_NONE,
                generated_metadata={"title": "v1"},
            ))
            from fair_bioheaders_janeway.routes.services import apply_metadata_change
            sub = apply_metadata_change(sub.pk, actor=actor, generated_metadata={"title": "v2"})
            self.assertEqual(sub.generated_metadata, {"title": "v2"})
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertEqual(sub.approval_status, STATUS_INVALIDATED)
            self.assertEqual(sub.table_status, "invalidated")
            self.assertEqual(sub.download_status, "invalidated")

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_route_disabled_does_not_bypass_required_failing_check(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "bad.fhr.fasta"
            make_integrity_bad_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertTrue(sub.attached_file_failure)
            sub = apply_route_disabled(sub.pk, actor=actor, route=ROUTE_FORM)
            self.assertTrue(sub.attached_file_failure)
            self.assertIn(sub.verification_status, {STATUS_FAIL, STATUS_ERROR, STATUS_STALE, STATUS_INVALIDATED, STATUS_PENDING, STATUS_UNSUPPORTED, STATUS_NOT_RUN})
            self.assertNotEqual(sub.approval_status, STATUS_PASS)
            self.assertIn("route disabled", sub.approval_detail.lower() + " " + sub.verification_detail.lower())


    class HybridAndExternalDependencyTests(TestCase):
        @override_settings(FHJ_ENABLE_HYBRID_ROUTE=True, FHJ_ENABLE_REFERENCE_ROUTE=True)
        def test_hybrid_form_generated_no_optional_badge_and_external_pending(self):
            actor = actor_submit_all()
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_HYBRID, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_EXTERNAL,
                external_reference="doi:10.1/example",
                generated_metadata={"schemaVersion": "2.1"},
            ))
            self.assertEqual(sub.metadata_source, METADATA_GENERATED)
            self.assertFalse(sub.optional_verified_badge_allowed)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
            self.assertIn("#16", sub.verification_detail)
            self.assertIn("external_selection_pending:#16", publication_blockers(sub))
            self.assertIn("table_download_pending:#17", publication_blockers(sub))

        @override_settings(FHJ_ENABLE_REFERENCE_ROUTE=True)
        def test_reference_external_pending_dependency_honest_state(self):
            actor = actor_submit_all()
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_REFERENCE, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_EXTERNAL,
                external_reference="https://identifiers.org/insdc:ABC123",
            ))
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
            self.assertIn("pending_dependency:#16", sub.verification_detail)
            self.assertFalse(sub.attached_file_failure)


    class InstalledDependencyIntegrationTests(TestCase):
        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_local_worker_dispatch_through_installed_dependency(self):
            pytest.importorskip("bioheaders")
            # Integration through installed Tools-Python dependency (bioheaders.npp_report).
            # fair_bioheaders_tools/rust engine presence is reported by worker provenance.
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_EMBEDDED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref,
                source_object_id="obj1", source_revision_id="rev1",
            ))
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertFalse(sub.attached_file_failure)
            # badge allowed for non-form-generated metadata, but #17 still pending
            self.assertTrue(sub.optional_verified_badge_allowed)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_PASS)
            self.assertIn("table_download_pending:#17", publication_blockers(sub))
            rec = FHVerificationRecord.objects.filter(submission=sub).latest("created_at")
            self.assertEqual(rec.overall, STATUS_PASS)
            self.assertEqual(rec.source_sha256, attachment.sha256)


    class CopilotRegressionTests(TestCase):
        @override_settings(FHJ_ENABLE_FORM_ROUTE=True, FHJ_ENABLE_HYBRID_ROUTE=False, FHJ_ENABLE_REFERENCE_ROUTE=False)
        def test_form_route_rejects_external_connection(self):
            actor = actor_submit_all()
            with self.assertRaises(Exception):
                create_submission(actor, SubmissionInput(
                    route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                    metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_EXTERNAL,
                    external_reference="doi:10.1/example",
                    generated_metadata={"title": "x"},
                ))

        def test_not_run_contract_spelling_is_blocking(self):
            import tempfile
            from fair_bioheaders_janeway.routes.models import RouteSubmission
            sub = RouteSubmission(
                route=ROUTE_FORM, metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                surface="journal", host_object_id="a1", host_revision_id="r1",
                verification_status="not-run", optional_verified_badge_allowed=True,
                optional_verified_badge_status=STATUS_INVALIDATED,
                table_status="pending_dependency", download_status="pending_dependency",
            )
            blockers = publication_blockers(sub)
            self.assertTrue(any("not-run" in b for b in blockers))

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_replaced_source_before_dispatch_is_stale(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p, genome="Original")
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            # The host replaces the stored attachment before dispatch.
            replaced = Path(td) / "replaced.fhr.fasta"
            make_valid_fhr_fasta(replaced, genome="ReplacedGenome")
            replace_attachment(owner, ref, replaced, actor_id="u1", host_object_id="a1")
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_STALE)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_FAIL)

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_replaced_context_before_dispatch_is_stale(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            ctx = Path(td) / "ctx.json"
            ctx.write_text("{}", encoding="utf-8")
            _cowner, cref, _cattachment = register_attachment(ctx, owner=owner, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
                context_attachment_ref=cref, context_object_id="ctx1", context_revision_id="crev1",
            ))
            # The stored context bytes are replaced before dispatch.
            replaced_ctx = Path(td) / "replaced-ctx.json"
            replaced_ctx.write_text("{\"replaced\":true}", encoding="utf-8")
            replace_attachment(owner, cref, replaced_ctx, actor_id="u1", host_object_id="a1")
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_STALE)
            self.assertTrue(sub.attached_file_failure)

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_worker_launch_failure_does_not_leave_stale_pass(self):
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_SUPPLIED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
            ))
            # First get a pass
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_PASS)
            # Now force worker launch failure; must not leave stale pass
            sub = dispatch_verification(sub.pk, actor=actor, worker_python="/no/such/python-binary")
            self.assertNotEqual(sub.verification_status, STATUS_PASS)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_FAIL)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
        def test_form_generated_local_file_pass_downgraded_to_unsupported(self):
            pytest.importorskip("bioheaders")
            actor = actor_submit_all()
            import tempfile
            td = tempfile.mkdtemp()
            p = Path(td) / "ok.fhr.fasta"
            make_valid_fhr_fasta(p)
            owner, ref, attachment = register_attachment(p, actor_id="u1", host_object_id="a1")
            sub = create_submission(actor, SubmissionInput(
                route=ROUTE_FORM, surface="journal", host_object_id="a1", host_revision_id="r1",
                metadata_source=METADATA_GENERATED, connection_mode=CONNECTION_LOCAL,
                attachment_owner=owner, source_attachment_ref=ref, source_object_id="obj1", source_revision_id="rev1",
                generated_metadata={"title": "draft"},
            ))
            sub = dispatch_verification(sub.pk, actor=actor)
            self.assertEqual(sub.verification_status, STATUS_UNSUPPORTED)
            self.assertEqual(sub.approval_status, STATUS_FAIL)
            self.assertFalse(sub.optional_verified_badge_allowed)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertIn("file-only pass is insufficient", sub.verification_detail)

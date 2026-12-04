# MPL-2.0
"""Security tests for the host-owned attachment boundary.

A submission value must never be able to choose a filesystem location. These
tests cover the threats the boundary is meant to close:

- path traversal, absolute-path injection and escaping symlinks,
- cross-submission and unauthorized attachment access,
- a changed or replaced attachment retaining stale verification or approval,
- missing files and storage failures being reported accurately,
- disabling a submission route preserving existing attachments.
"""
from __future__ import annotations

import os
from pathlib import Path

try:
    import django as _django  # noqa: F401
    from django.test import TestCase, override_settings
    HAS_DJANGO = True
except Exception:  # pragma: no cover
    HAS_DJANGO = False
    TestCase = object  # type: ignore[assignment]
    override_settings = lambda *a, **k: (lambda f: f)  # type: ignore[assignment]

from fair_bioheaders_janeway.routes.enums import (
    CONNECTION_LOCAL,
    METADATA_EMBEDDED,
    ROUTE_FORM,
    STATUS_FAIL,
    STATUS_INVALIDATED,
    STATUS_PASS,
    STATUS_PENDING,
    STATUS_STALE,
)
from fair_bioheaders_janeway.routes.permissions import (
    Actor,
    PERM_MANAGE_VERIFICATION,
    PERM_SUBMIT_FORM,
)
from fair_bioheaders_janeway.routes.services import (
    RouteServiceError,
    SubmissionInput,
    apply_route_disabled,
    apply_source_change,
    create_submission,
    dispatch_verification,
)
from fair_bioheaders_janeway.routes.source import SourceUnavailable, source_snapshot
from fair_bioheaders_janeway.routes.storage import (
    AttachmentIntegrityError,
    AttachmentNotFound,
    AttachmentRefused,
    AttachmentStoreUnavailable,
    get_attachment_store,
    safe_component,
)

try:
    from conftest import make_valid_fhr_fasta, register_attachment, replace_attachment
except Exception:  # pragma: no cover
    from tests.conftest import (
        make_valid_fhr_fasta,
        register_attachment,
        replace_attachment,
    )


# The host identity the direct store calls in these tests use.
KEY = "journal:test-submission"


def actor(user_id: str = "u1") -> Actor:
    return Actor(
        user_id=user_id,
        permissions=frozenset({PERM_SUBMIT_FORM, PERM_MANAGE_VERIFICATION}),
    )


def plain_actor(user_id: str = "u2") -> Actor:
    """An actor without the verification-management permission."""
    return Actor(user_id=user_id, permissions=frozenset({PERM_SUBMIT_FORM}))


if HAS_DJANGO:

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentReferenceSafetyTests(TestCase):
        """A storage reference is never usable as a path."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.source)

        def _submission(self, *, owner, reference, submitting_actor=None):
            return create_submission(
                submitting_actor or actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="boundary",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=reference,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )

        def test_traversal_reference_is_refused(self):
            owner, _ref, _attachment = register_attachment(self.source, actor_id="u1", host_object_id="boundary")
            for reference in (
                "../../etc/passwd",
                "..",
                "sub/../../escape",
                "nested/file.fasta",
                "..\\windows",
            ):
                with self.assertRaises(RouteServiceError):
                    self._submission(owner=owner, reference=reference)

        def test_absolute_path_reference_is_refused(self):
            owner, _ref, _attachment = register_attachment(self.source, actor_id="u1", host_object_id="boundary")
            for reference in ("/etc/passwd", "/tmp/anything.fasta", "C:\\secret"):
                with self.assertRaises(RouteServiceError):
                    self._submission(owner=owner, reference=reference)

        def test_reference_charset_is_enforced_by_the_store(self):
            for reference in ("", ".", "..", ".hidden", "with space", "with\x00nul", "a" * 300):
                with self.assertRaises(AttachmentRefused):
                    safe_component(reference, "attachment")

        def test_symlinked_attachment_is_refused(self):
            store = get_attachment_store()
            owner = store.new_owner()
            store.register(
                owner=owner,
                reference="linked.fhr.fa",
                actor_id="u1",
                submission_key=KEY,
                upload_path=str(self.source),
                filename=self.source.name,
            )
            stored = Path(store.resolve(owner=owner, reference="linked.fhr.fa", submission_key=KEY).path)
            outside = self.td / "outside.fasta"
            outside.write_bytes(self.source.read_bytes())
            stored.unlink()
            os.symlink(outside, stored)
            with self.assertRaises(AttachmentRefused):
                store.resolve(owner=owner, reference="linked.fhr.fa", submission_key=KEY)
            with self.assertRaises(RouteServiceError):
                self._submission(owner=owner, reference="linked.fhr.fa")

        def test_symlinked_namespace_is_refused(self):
            store = get_attachment_store()
            owner = store.new_owner()
            store.register(
                owner=owner,
                reference="inside.fhr.fa",
                actor_id="u1",
                submission_key=KEY,
                upload_path=str(self.source),
                filename=self.source.name,
            )
            namespace = Path(store.root) / owner
            moved = Path(store.root) / f"{owner}-moved"
            namespace.rename(moved)
            os.symlink(moved, namespace)
            with self.assertRaises(AttachmentRefused):
                store.resolve(owner=owner, reference="inside.fhr.fa", submission_key=KEY)

        def test_attachment_outside_the_store_root_is_not_readable(self):
            # A file that exists on the host filesystem but was never ingested
            # is not reachable through the plugin.
            outside = self.td / "outside.fasta"
            outside.write_bytes(self.source.read_bytes())
            store = get_attachment_store()
            owner = store.new_owner()
            with self.assertRaises(AttachmentNotFound):
                store.resolve(owner=owner, reference="outside.fasta", submission_key=KEY)

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentAuthorizationTests(TestCase):
        """Attachments are bound to a namespace and to an authorized actor."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.source)

        def test_cross_submission_reference_is_refused(self):
            first_owner, first_ref, _a = register_attachment(
                self.source,
                reference="first.fasta",
                actor_id="u1",
                host_object_id="cross",
            )
            second_owner, second_ref, _b = register_attachment(
                self.source,
                reference="second.fasta",
                actor_id="u1",
                host_object_id="cross",
            )
            self.assertNotEqual(first_owner, second_owner)
            # The second submission may not point at the first namespace.
            with self.assertRaises(RouteServiceError):
                create_submission(
                    actor(),
                    SubmissionInput(
                        route=ROUTE_FORM,
                        surface="journal",
                        host_object_id="cross",
                        host_revision_id="rev-1",
                        metadata_source=METADATA_EMBEDDED,
                        connection_mode=CONNECTION_LOCAL,
                        attachment_owner=second_owner,
                        source_attachment_ref=first_ref,
                        source_object_id="file",
                        source_revision_id="fr1",
                    ),
                )
            # Its own reference still resolves.
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="cross",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=second_owner,
                    source_attachment_ref=second_ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            self.assertEqual(sub.source_attachment_ref, second_ref)

        def test_attachment_of_another_account_is_refused(self):
            owner, ref, _attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="other"
            )
            # Another account may not attach the first account's file.
            with self.assertRaises(Exception):
                create_submission(
                    plain_actor("u2"),
                    SubmissionInput(
                        route=ROUTE_FORM,
                        surface="journal",
                        host_object_id="other",
                        host_revision_id="rev-1",
                        metadata_source=METADATA_EMBEDDED,
                        connection_mode=CONNECTION_LOCAL,
                        attachment_owner=owner,
                        source_attachment_ref=ref,
                        source_object_id="file",
                        source_revision_id="fr1",
                    ),
                )

        def test_manager_may_attach_another_accounts_attachment(self):
            owner, ref, _attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="managed"
            )
            sub = create_submission(
                actor("editor"),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="managed",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            self.assertEqual(sub.source_attachment_ref, ref)

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentReplacementAndFailureTests(TestCase):
        """A replaced attachment cannot keep stale verification or approval."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.source)
            self.owner, self.ref, self.attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="replacement"
            )
            self.sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="replacement",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=self.owner,
                    source_attachment_ref=self.ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )

        def test_replaced_attachment_is_stale_and_blocks_approval(self):
            sub = dispatch_verification(self.sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_PASS)
            self.assertEqual(sub.approval_status, STATUS_PENDING)

            replaced = self.td / "replaced.fhr.fa"
            make_valid_fhr_fasta(replaced, genome="Replacedus")
            replace_attachment(
                self.owner, self.ref, replaced, actor_id="u1", host_object_id="replacement"
            )

            sub = dispatch_verification(self.sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_STALE)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_FAIL)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)

        def test_replaced_attachment_is_refused_by_the_store(self):
            replaced = self.td / "replaced.fhr.fa"
            make_valid_fhr_fasta(replaced, genome="Replacedus")
            replace_attachment(
                self.owner, self.ref, replaced, actor_id="u1", host_object_id="replacement"
            )
            store = get_attachment_store()
            with self.assertRaises(AttachmentIntegrityError):
                store.resolve(
                    owner=self.owner,
                    reference=self.ref,
                    submission_key="journal:replacement",
                    expected_sha256=self.sub.source_sha256,
                    expected_size_bytes=self.sub.source_size_bytes,
                )

        def test_missing_attachment_is_reported_accurately(self):
            stored = Path(self.attachment.path)
            stored.unlink()
            with self.assertRaises(SourceUnavailable):
                source_snapshot(self.sub)
            sub = dispatch_verification(self.sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_FAIL)
            self.assertIn("missing", sub.verification_detail)
            self.assertEqual(sub.approval_status, STATUS_FAIL)

        def test_unavailable_store_is_reported_accurately(self):
            with override_settings(FHJ_ATTACHMENT_ROOT=""):
                with self.assertRaises(AttachmentStoreUnavailable):
                    get_attachment_store()
                sub = dispatch_verification(self.sub.pk, actor=actor())
                self.assertIn(sub.verification_status, {STATUS_FAIL, STATUS_STALE})
                self.assertNotEqual(sub.verification_status, STATUS_PASS)

        def test_route_disabled_preserves_existing_attachments(self):
            sub = dispatch_verification(self.sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_PASS)
            sub = apply_route_disabled(sub.pk, actor=actor(), route=ROUTE_FORM)
            # The submission and its attachment survive the route switch.
            self.assertEqual(sub.attachment_owner, self.owner)
            self.assertEqual(sub.source_attachment_ref, self.ref)
            with source_snapshot(sub) as snapshot:
                self.assertEqual(snapshot.read(), self.source.read_bytes())

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentStoreHardeningTests(TestCase):
        """Regressions for the findings of the independent review."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fasta"
            make_valid_fhr_fasta(self.source)
            self.store = get_attachment_store()

        def test_manifest_name_is_refused_as_a_reference(self):
            owner = self.store.new_owner()
            self.store.register(
                owner=owner,
                reference="kept.fasta",
                actor_id="u1",
                submission_key=KEY,
                upload_path=str(self.source),
                filename=self.source.name,
            )
            for reference in ("manifest.json", "MANIFEST.JSON", "Manifest.Json", ".store"):
                with self.assertRaises(AttachmentRefused):
                    self.store.register(
                        owner=owner,
                        reference=reference,
                        actor_id="u2",
                        submission_key=KEY,
                        upload_path=str(self.source),
                        filename=self.source.name,
                    )
            # The namespace keeps its own registrations and their identity.
            kept = self.store.resolve(
                owner=owner, reference="kept.fasta", submission_key=KEY
            )
            self.assertEqual(kept.registered_by, "u1")
            self.assertEqual(Path(kept.path).read_bytes(), self.source.read_bytes())

        def test_case_colliding_reference_is_refused(self):
            owner = self.store.new_owner()
            first = self.store.register(
                owner=owner,
                reference="assembly.fasta",
                actor_id="u1",
                submission_key=KEY,
                upload_path=str(self.source),
                filename=self.source.name,
            )
            other = self.td / "other.fasta"
            other.write_bytes(b">other\nTTTT\n")
            with self.assertRaises(AttachmentRefused):
                self.store.register(
                    owner=owner,
                    reference="Assembly.fasta",
                    actor_id="u2",
                    upload_path=str(other),
                    filename=other.name,
                submission_key=KEY,
                )
            # The first attachment still resolves to its own bytes.
            resolved = self.store.resolve(
                owner=owner, reference="assembly.fasta", submission_key=KEY
            )
            self.assertEqual(resolved.sha256, first.sha256)
            self.assertEqual(Path(resolved.path).read_bytes(), self.source.read_bytes())

        def test_attachment_without_a_registering_account_is_refused(self):
            owner = self.store.new_owner()
            with self.assertRaises(AttachmentRefused):
                self.store.register(
                    owner=owner,
                    reference="anonymous.fasta",
                    actor_id="",
                    submission_key=KEY,
                    upload_path=str(self.source),
                    filename=self.source.name,
                )

        def test_unreadable_attachment_reports_no_server_path(self):
            owner, ref, attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="unreadable"
            )
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="unreadable",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            stored = Path(attachment.path)
            os.chmod(stored, 0o000)
            self.addCleanup(lambda: os.chmod(stored, 0o644))
            sub = dispatch_verification(sub.pk, actor=actor())
            root = str(self.store.root)
            self.assertNotIn(root, sub.verification_detail)
            self.assertNotIn(stored.name + "/", sub.verification_detail)
            # No recorded result may carry the path either.
            for record in sub.verification_records.all():
                self.assertNotIn(root, str(record.result_json))
                self.assertNotIn(root, str(record.errors))

        def test_recorded_verification_result_carries_no_server_path(self):
            owner, ref, _attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="recorded"
            )
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="recorded",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            sub = dispatch_verification(sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_PASS)
            record = sub.verification_records.first()
            root = str(self.store.root)
            self.assertNotIn(root, str(record.result_json))
            self.assertIn("(host-owned attachment)", str(record.result_json))
            # The identity of the verified revision is still recorded.
            self.assertEqual(record.source_sha256, sub.source_sha256)

        def test_namespace_is_immutable_and_media_type_follows_the_store(self):
            owner, ref, _attachment = register_attachment(
                self.source,
                actor_id="u1",
                media_type="text/plain",
                host_object_id="namespace",
            )
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="namespace",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            self.assertEqual(sub.attachment_owner, owner)
            replacement = self.td / "replacement.fasta"
            make_valid_fhr_fasta(replacement, genome="Replacedus")
            _owner2, ref2, _attachment2 = register_attachment(
                replacement,
                owner=owner,
                actor_id="u1",
                media_type="application/x-fasta",
                host_object_id="namespace",
            )
            sub = apply_source_change(
                sub.pk,
                actor=actor(),
                new_source_attachment_ref=ref2,
                new_source_object_id="file",
                new_source_revision_id="fr2",
            )
            # The namespace stays the submission's, and the media type follows
            # the store rather than the caller.
            self.assertEqual(sub.attachment_owner, owner)
            self.assertEqual(sub.source_media_type, "application/x-fasta")

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class LegacyAttachmentMigrationTests(TestCase):
        """A row whose path locator is dropped must not keep its evidence."""

        def test_the_migration_invalidates_the_evidence_of_a_legacy_row(self):
            import importlib

            from fair_bioheaders_janeway.routes.models import RouteSubmission

            module = importlib.import_module(
                "fair_bioheaders_janeway.routes.migrations.0004_attachment_boundary"
            )
            sub = RouteSubmission.objects.create(
                route=ROUTE_FORM,
                metadata_source=METADATA_EMBEDDED,
                connection_mode=CONNECTION_LOCAL,
                surface="journal",
                host_object_id="legacy",
                host_revision_id="rev-1",
                verification_status=STATUS_PASS,
                verification_detail="worker overall=pass",
                approval_status=STATUS_PASS,
                optional_verified_badge_allowed=True,
                optional_verified_badge_status=STATUS_PASS,
                table_status="demo_available",
                download_status="demo_available",
            )

            captured = {}

            class _Rows:
                def __iter__(self):
                    return iter([sub])

            class _Manager:
                def filter(self, *args, **kwargs):
                    captured["args"] = args
                    captured["kwargs"] = kwargs
                    return _Rows()

            class _Model:
                objects = _Manager()

            class _Apps:
                def get_model(self, app_label, model_name):
                    return _Model

            module.invalidate_legacy_attachments(_Apps(), None)
            sub.refresh_from_db()
            # The migration selects the rows that lose their locator.
            self.assertTrue(captured["args"])
            self.assertIn("metadata_path", str(captured["args"]))
            self.assertIn("context_path", str(captured["args"]))
            self.assertEqual(sub.verification_status, STATUS_INVALIDATED)
            self.assertTrue(sub.attached_file_failure)
            self.assertEqual(sub.approval_status, STATUS_INVALIDATED)
            self.assertEqual(sub.optional_verified_badge_status, STATUS_INVALIDATED)
            self.assertEqual(sub.table_status, "invalidated")
            self.assertEqual(sub.download_status, "invalidated")
            self.assertIn("attachment locator", sub.verification_detail)

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentSubmissionBindingTests(TestCase):
        """A namespace belongs to one host submission."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.source)

        def test_another_submission_cannot_use_the_namespace(self):
            owner, ref, _attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="mine"
            )
            # The same namespace and reference, a different host submission.
            with self.assertRaises(RouteServiceError):
                create_submission(
                    actor(),
                    SubmissionInput(
                        route=ROUTE_FORM,
                        surface="journal",
                        host_object_id="someone-else",
                        host_revision_id="rev-1",
                        metadata_source=METADATA_EMBEDDED,
                        connection_mode=CONNECTION_LOCAL,
                        attachment_owner=owner,
                        source_attachment_ref=ref,
                        source_object_id="file",
                        source_revision_id="fr1",
                    ),
                )

        def test_the_same_submission_can_use_the_namespace(self):
            owner, ref, _attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="mine"
            )
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="mine",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            self.assertEqual(sub.source_attachment_ref, ref)

        def test_extensionless_reference_still_verifies(self):
            # The shared report infers the carrier format from the file suffix,
            # so the worker receives a staged copy with the host-recorded suffix.
            owner, ref, _attachment = register_attachment(
                self.source,
                reference="8f14e45fceea167a5a36dedd4bea2543",
                actor_id="u1",
                host_object_id="mine",
            )
            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="mine",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=owner,
                    source_attachment_ref=ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            sub = dispatch_verification(sub.pk, actor=actor())
            self.assertEqual(sub.verification_status, STATUS_PASS)

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentPathDisclosureTests(TestCase):
        """No server path may reach the page, an error message or the record."""

        def setUp(self):
            import tempfile
            import shutil

            self.td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(self.td, ignore_errors=True))
            self.source = self.td / "assembly.fhr.fa"
            make_valid_fhr_fasta(self.source)
            self.owner, self.ref, self.attachment = register_attachment(
                self.source, actor_id="u1", host_object_id="disclosure"
            )

        def test_rendered_page_discloses_no_server_path(self):
            from fair_bioheaders_janeway.routes.article import render_article_html

            sub = create_submission(
                actor(),
                SubmissionInput(
                    route=ROUTE_FORM,
                    surface="journal",
                    host_object_id="disclosure",
                    host_revision_id="rev-1",
                    metadata_source=METADATA_EMBEDDED,
                    connection_mode=CONNECTION_LOCAL,
                    attachment_owner=self.owner,
                    source_attachment_ref=self.ref,
                    source_object_id="file",
                    source_revision_id="fr1",
                ),
            )
            page = render_article_html(sub)
            store_root = str(get_attachment_store().root)
            self.assertNotIn(store_root, page)
            self.assertNotIn(self.attachment.path, page)
            self.assertNotIn(str(self.source), page)
            self.assertNotIn("file://", page)

        def test_refused_reference_message_discloses_no_path(self):
            with self.assertRaises(RouteServiceError) as caught:
                create_submission(
                    actor(),
                    SubmissionInput(
                        route=ROUTE_FORM,
                        surface="journal",
                        host_object_id="disclosure",
                        host_revision_id="rev-1",
                        metadata_source=METADATA_EMBEDDED,
                        connection_mode=CONNECTION_LOCAL,
                        attachment_owner=self.owner,
                        source_attachment_ref="../../etc/passwd",
                        source_object_id="file",
                        source_revision_id="fr1",
                    ),
                )
            message = str(caught.exception)
            self.assertNotIn(str(get_attachment_store().root), message)
            self.assertNotIn(str(self.source), message)

    @override_settings(FHJ_ENABLE_FORM_ROUTE=True)
    class AttachmentStoreContractTests(TestCase):
        """The store contract the host implements."""

        def test_store_round_trip_preserves_exact_bytes(self):
            import tempfile
            import shutil

            td = Path(tempfile.mkdtemp())
            self.addCleanup(lambda: shutil.rmtree(td, ignore_errors=True))
            source = td / "exact.fasta"
            source.write_bytes(b">chr1\nACGTACGT\n")
            store = get_attachment_store()
            owner = store.new_owner()
            attachment = store.register(
                owner=owner,
                reference="exact.fasta",
                actor_id="u1",
                submission_key=KEY,
                upload_path=str(source),
                filename=source.name,
            )
            resolved = store.resolve(
                owner=owner, reference="exact.fasta", submission_key=KEY
            )
            self.assertEqual(Path(resolved.path).read_bytes(), source.read_bytes())
            self.assertEqual(resolved.sha256, attachment.sha256)
            self.assertEqual(resolved.size_bytes, attachment.size_bytes)
            self.assertEqual(resolved.registered_by, "u1")

        def test_unknown_reference_is_not_found(self):
            store = get_attachment_store()
            owner = store.new_owner()
            with self.assertRaises(AttachmentNotFound):
                store.resolve(owner=owner, reference="never-registered.fasta", submission_key=KEY)

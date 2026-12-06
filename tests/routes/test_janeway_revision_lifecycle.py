# MPL-2.0
from tempfile import TemporaryDirectory
from pathlib import Path

from django.test import TestCase

from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
from fair_bioheaders_janeway.contract import CONTRACT_VERSION, LayerResult, ObservedIdentity, VerificationResult
from .test_janeway_adapter import CarrierFile, article_for


def receipt(submission, source_path, engine, request_id):
    source = {
        "object_id": submission.source_object_id,
        "revision_id": submission.source_revision_id,
        "sha256": submission.source_sha256,
        "size_bytes": submission.source_size_bytes,
        "path": str(source_path),
    }
    return VerificationResult(
        contract_version=CONTRACT_VERSION, request_id=request_id, surface="journal",
        source=source, source_observed=ObservedIdentity(source["sha256"], source["size_bytes"], str(source_path)),
        context=None, context_observed=None, provenance={"engine_version": engine},
        layers=[LayerResult("schema", "pass")], overall="pass", stale=False,
    )


class JanewayRevisionLifecycleTests(TestCase):
    def test_returning_to_earlier_source_requires_new_evidence(self):
        with TemporaryDirectory() as directory, self.settings(FHJ_ATTACHMENT_ROOT=directory):
            source = Path(directory) / "source.fa"
            article = article_for(CarrierFile(str(source)))
            source.write_bytes(b"A")
            first, _ = janeway_article_to_routesubmission(article)
            old = receipt(first, source, "1", "first")
            approved, _ = janeway_article_to_routesubmission(article, verification_result=old, expected_host_revision=first.host_revision_id)
            approved.approval_status = "pass"
            approved.save()
            source.write_bytes(b"B")
            second, _ = janeway_article_to_routesubmission(article)
            source.write_bytes(b"A")
            returned, _ = janeway_article_to_routesubmission(article)
            self.assertNotEqual(returned.source_revision_id, first.source_revision_id)
            self.assertEqual(returned.verification_status, "pending")
            self.assertEqual(returned.approval_status, "pending")
            second.refresh_from_db()
            self.assertEqual(second.verification_status, "invalidated")
            with self.assertRaisesRegex(ValueError, "stale source revision"):
                janeway_article_to_routesubmission(article, verification_result=old, expected_host_revision=first.host_revision_id)

    def test_returning_to_previous_context_requires_new_receipt_and_approval(self):
        with TemporaryDirectory() as directory, self.settings(FHJ_ATTACHMENT_ROOT=directory):
            source = Path(directory) / "source.fa"
            source.write_bytes(b"A")
            article = article_for(CarrierFile(str(source)))
            captured, _ = janeway_article_to_routesubmission(article)
            first_receipt = receipt(captured, source, "1", "first")
            first, _ = janeway_article_to_routesubmission(article, verification_result=first_receipt, expected_host_revision=captured.host_revision_id)
            retry, _ = janeway_article_to_routesubmission(
                article, verification_result=first_receipt, expected_host_revision=captured.host_revision_id,
            )
            self.assertEqual(retry.pk, first.pk)
            self.assertEqual(first.verification_records.count(), 1)
            second, _ = janeway_article_to_routesubmission(
                article, verification_result=receipt(captured, source, "2", "second"),
                expected_host_revision=first.host_revision_id,
            )
            # A late result from an outstanding job was never previously recorded.
            with self.assertRaisesRegex(ValueError, "superseded context"):
                janeway_article_to_routesubmission(
                    article, verification_result=receipt(captured, source, "1", "late"),
                    expected_host_revision=first.host_revision_id,
                )
            with self.assertRaisesRegex(ValueError, "superseded context"):
                janeway_article_to_routesubmission(article, verification_result=first_receipt, expected_host_revision=captured.host_revision_id)
            returned, _ = janeway_article_to_routesubmission(
                article, verification_result=receipt(captured, source, "1", "third"),
                expected_host_revision=second.host_revision_id,
            )
            self.assertNotEqual(returned.host_revision_id, first.host_revision_id)
            self.assertEqual(returned.approval_status, "pending")
            second.refresh_from_db()
            self.assertEqual(second.verification_status, "invalidated")

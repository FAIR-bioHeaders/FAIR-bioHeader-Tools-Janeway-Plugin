# MPL-2.0
from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import TestCase
from django.db import IntegrityError, transaction

from fair_bioheaders_janeway.adapter import janeway_article_to_routesubmission
from fair_bioheaders_janeway.contract import (
    CONTRACT_VERSION,
    LayerResult,
    ObservedIdentity,
    VerificationResult,
)
from fair_bioheaders_janeway.routes.models import RouteSubmission
from fair_bioheaders_janeway.routes.storage import safe_component
from fair_bioheaders_janeway.routes.article import render_article_sidebar_fragment
from plugins.fair_bioheaders_janeway_hook.hooks import article_sidebar


class RelatedFiles:
    def __init__(self, files):
        self.files = files

    def all(self):
        return self.files


class CarrierFile:
    original_filename = "source.fa"
    pk = 3

    def __init__(self, path):
        self.path = path
        self.path_calls = 0

    def get_file_path(self, article):
        self.path_calls += 1
        return self.path


def article_for(carrier, *, journal_id=7):
    return SimpleNamespace(
        pk=42,
        revision_id="revision-1",
        journal=SimpleNamespace(pk=journal_id),
        manuscript_files=RelatedFiles([carrier]),
        source_files=RelatedFiles([]),
    )


class JanewayAdapterTests(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="fhj-janeway-adapter-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source.fa"
        self.source.write_bytes(b">chr1\nACGT\n")

    def test_capture_uses_native_accessor_and_reuses_safe_owner(self):
        carrier = CarrierFile(str(self.source))
        article = article_for(carrier)
        with self.settings(FHJ_ATTACHMENT_MAX_BYTES=64, FHJ_ATTACHMENT_ROOT=str(self.root / "store")):
            first, binding = janeway_article_to_routesubmission(article)
            second, second_binding = janeway_article_to_routesubmission(article)

        self.assertEqual(carrier.path_calls, 2)
        self.assertEqual(first.pk, second.pk)
        self.assertEqual(binding["attachment_owner"], second_binding["attachment_owner"])
        self.assertEqual(safe_component(binding["attachment_owner"], "owner"), binding["attachment_owner"])
        self.assertNotIn(":", binding["attachment_owner"])
        self.assertEqual(first.verification_status, "pending")
        self.assertIsNone(first.verification_context)

    def test_oversized_capture_is_rejected_before_registration(self):
        carrier = CarrierFile(str(self.source))
        with self.settings(FHJ_ATTACHMENT_MAX_BYTES=4, FHJ_ATTACHMENT_ROOT=str(self.root / "store")):
            with self.assertRaisesRegex(ValueError, "size limit"):
                janeway_article_to_routesubmission(article_for(carrier))
        self.assertEqual(RouteSubmission.objects.count(), 0)

    def test_journal_and_worker_provenance_are_part_of_persisted_revision(self):
        carrier = CarrierFile(str(self.source))
        article = article_for(carrier)
        content_sha = hashlib.sha256(self.source.read_bytes()).hexdigest()

        def result(engine_version):
            source = {
                "object_id": "file-3",
                "revision_id": "worker-revision",
                "sha256": content_sha,
                "size_bytes": self.source.stat().st_size,
                "path": str(self.source),
            }
            return VerificationResult(
                contract_version=CONTRACT_VERSION,
                request_id="request",
                surface="journal",
                source=source,
                source_observed=ObservedIdentity(content_sha, source["size_bytes"], str(self.source)),
                context=None,
                context_observed=None,
                provenance={"engine_version": engine_version},
                layers=[LayerResult("schema", "pass")],
                overall="pass",
                stale=False,
            )

        with self.settings(FHJ_ATTACHMENT_MAX_BYTES=64, FHJ_ATTACHMENT_ROOT=str(self.root / "store")):
            first, first_binding = janeway_article_to_routesubmission(
                article, verification_result=result("1.0")
            )
            changed_context, changed_binding = janeway_article_to_routesubmission(
                article, verification_result=result("2.0")
            )
            changed_journal, journal_binding = janeway_article_to_routesubmission(
                article_for(carrier, journal_id=8)
            )

        self.assertNotEqual(first_binding["host_revision_id"], changed_binding["host_revision_id"])
        self.assertNotEqual(first_binding["host_revision_id"], journal_binding["host_revision_id"])
        first.refresh_from_db()
        changed_context.refresh_from_db()
        self.assertEqual(first.journal_id, "7")
        self.assertEqual(first.verification_context["provenance"]["engine_version"], "1.0")
        self.assertEqual(changed_context.verification_context["provenance"]["engine_version"], "2.0")
        self.assertNotEqual(first.pk, changed_context.pk)
        self.assertNotEqual(first.pk, changed_journal.pk)

    def test_revision_identity_is_unique_in_the_database(self):
        fields = dict(
            route="form",
            metadata_source="embedded",
            connection_mode="local",
            surface="journal",
            host_object_id="article-42",
            host_revision_id="revision-a",
        )
        RouteSubmission.objects.create(**fields)
        with self.assertRaises(IntegrityError), transaction.atomic():
            RouteSubmission.objects.create(**fields)

    def test_sidebar_fragment_is_scoped_and_contains_bound_download_links(self):
        submission = SimpleNamespace(source_attachment_ref="source-ref")
        with patch(
            "fair_bioheaders_janeway.routes.article.render_metadata_microdata_table",
            return_value='<section class="fh-metadata"><table itemscope></table></section>',
        ):
            fragment = render_article_sidebar_fragment(
                submission,
                yaml_url="/plugins/fair_bioheaders_janeway_hook/article/42/fh-download/yaml",
                json_url="/plugins/fair_bioheaders_janeway_hook/article/42/fh-download/json",
                header_url="/plugins/fair_bioheaders_janeway_hook/article/42/fh-download/header",
            )
        self.assertTrue(fragment.startswith('<section class="fh-sidebar"'))
        self.assertNotIn("<!doctype", fragment.lower())
        self.assertNotIn("<body", fragment.lower())
        self.assertNotIn("fh-report", fragment)
        self.assertIn('href="/plugins/fair_bioheaders_janeway_hook/article/42/fh-download/yaml"', fragment)
        self.assertIn(".fh-sidebar .fh-metadata-table table", fragment)
        self.assertNotIn("body {", fragment)

    def test_hook_returns_a_safe_visible_failure_fragment(self):
        html = article_sidebar({}, SimpleNamespace(pk=42))
        self.assertIn("fh-sidebar-unavailable", html)
        self.assertIn("metadata is unavailable", html)
        self.assertNotIn("Traceback", html)

# MPL-2.0
"""Bounded Django models for #15 route integration.

These models capture submission provenance, connection mode, revision-bound
verification evidence, and invalidation state. They are not a complete Janeway
publication model.
"""

from __future__ import annotations

from django.db import models
from django.utils import timezone

from .enums import (
    CHECK_STATUS_CHOICES,
    CONNECTION_CHOICES,
    CONNECTION_NONE,
    METADATA_GENERATED,
    METADATA_SOURCE_CHOICES,
    ROUTE_CHOICES,
    STATUS_INVALIDATED,
    STATUS_PENDING,
)


class RouteSubmission(models.Model):
    """A submission routed through one of the #15 capabilities.

    The record is revision-bound: source/header/context identity fields identify
    the exact captured inputs for the latest verification attempt.
    """

    route = models.CharField(max_length=32, choices=ROUTE_CHOICES)
    route_enabled_at_submission = models.BooleanField(default=True)

    # Provenance / metadata
    metadata_source = models.CharField(max_length=32, choices=METADATA_SOURCE_CHOICES)
    connection_mode = models.CharField(max_length=32, choices=CONNECTION_CHOICES, default=CONNECTION_NONE)

    # Host identifiers (Janeway article/preprint/file ids as strings)
    surface = models.CharField(max_length=16, default="journal")  # journal|preprint
    host_object_id = models.CharField(max_length=255)
    host_revision_id = models.CharField(max_length=255)

    # Source file identity (local attached file or captured external bytes)
    source_object_id = models.CharField(max_length=255, blank=True, default="")
    source_revision_id = models.CharField(max_length=255, blank=True, default="")
    source_sha256 = models.CharField(max_length=64, blank=True, default="")
    source_size_bytes = models.BigIntegerField(null=True, blank=True)
    source_path = models.TextField(blank=True, default="")
    source_media_type = models.CharField(max_length=255, blank=True, default="")

    # Optional context/header identity
    context_object_id = models.CharField(max_length=255, blank=True, default="")
    context_revision_id = models.CharField(max_length=255, blank=True, default="")
    context_sha256 = models.CharField(max_length=64, blank=True, default="")
    context_size_bytes = models.BigIntegerField(null=True, blank=True)
    context_path = models.TextField(blank=True, default="")

    # Detached metadata document identity (a supplied YAML/JSON FH* record that
    # is submitted separately from the data file it describes). Captured like
    # the source identity so a changed document invalidates the evidence.
    metadata_object_id = models.CharField(max_length=255, blank=True, default="")
    metadata_revision_id = models.CharField(max_length=255, blank=True, default="")
    metadata_sha256 = models.CharField(max_length=64, blank=True, default="")
    metadata_size_bytes = models.BigIntegerField(null=True, blank=True)
    metadata_path = models.TextField(blank=True, default="")
    metadata_media_type = models.CharField(max_length=255, blank=True, default="")

    # External reference (exact selection owned by #16 - pending here)
    external_reference = models.TextField(blank=True, default="")
    external_selection_status = models.CharField(max_length=32, blank=True, default="")  # pending_dependency/unsupported/selected
    external_selection_detail = models.TextField(blank=True, default="")

    # #16 exact external selection identity (bounded local-fixture slice).
    # "selected" (identity recorded), "downloaded" (fixture bytes captured) and
    # "byte-verified" (observed digest equals repository-recorded digest) are
    # distinct states; none of them is FH schema verification.
    external_record_id = models.CharField(max_length=255, blank=True, default="")
    external_record_version = models.CharField(max_length=255, blank=True, default="")
    external_file_name = models.CharField(max_length=255, blank=True, default="")
    external_file_sha256 = models.CharField(max_length=64, blank=True, default="")
    external_file_size_bytes = models.BigIntegerField(null=True, blank=True)
    external_observed_sha256 = models.CharField(max_length=64, blank=True, default="")
    external_observed_size_bytes = models.BigIntegerField(null=True, blank=True)
    external_download_status = models.CharField(max_length=32, blank=True, default="pending")
    external_byte_verification_status = models.CharField(max_length=32, blank=True, default="not-run")
    external_selection_evidence = models.JSONField(null=True, blank=True)

    # Approved metadata payload (plugin-owned). For a form route this holds the
    # form-generated values; for a supplied route without a detached metadata
    # document it holds the supplied values. A detached document or an embedded
    # carrier is read from its own captured revision instead (see records.py).
    generated_metadata = models.JSONField(null=True, blank=True)

    # Evidence / presentation state
    verification_status = models.CharField(max_length=32, choices=CHECK_STATUS_CHOICES, default=STATUS_PENDING)
    verification_detail = models.TextField(blank=True, default="")
    attached_file_failure = models.BooleanField(default=False)
    intentionally_metadata_only = models.BooleanField(default=False)

    # Form-generated metadata has no optional verified badge (including hybrid).
    optional_verified_badge_allowed = models.BooleanField(default=False)
    optional_verified_badge_status = models.CharField(max_length=32, choices=CHECK_STATUS_CHOICES, default=STATUS_INVALIDATED)

    # #17 table/download dependency - honest pending state
    table_status = models.CharField(max_length=32, default="pending_dependency")
    download_status = models.CharField(max_length=32, default="pending_dependency")
    table_detail = models.TextField(blank=True, default="pending_dependency:#17")
    download_detail = models.TextField(blank=True, default="pending_dependency:#17")

    approval_status = models.CharField(max_length=32, choices=CHECK_STATUS_CHOICES, default=STATUS_PENDING)
    approval_detail = models.TextField(blank=True, default="")

    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        app_label = "fhj_routes"
        indexes = [
            models.Index(fields=["host_object_id", "host_revision_id"]),
            models.Index(fields=["route", "verification_status"]),
        ]

    def mark_invalidated(self, reason: str) -> None:
        self.verification_status = STATUS_INVALIDATED
        self.verification_detail = reason
        self.approval_status = STATUS_INVALIDATED
        self.approval_detail = f"invalidated: {reason}"
        self.optional_verified_badge_status = STATUS_INVALIDATED
        # table/download evidence invalidated; regeneration depends on #17
        self.table_status = "invalidated"
        self.download_status = "invalidated"
        self.table_detail = f"invalidated: {reason}; pending_dependency:#17"
        self.download_detail = f"invalidated: {reason}; pending_dependency:#17"
        self.updated_at = timezone.now()

    @property
    def has_connected_file(self) -> bool:
        return self.connection_mode in {"local", "external"} and bool(self.source_sha256 or self.external_reference)

    @property
    def is_form_generated(self) -> bool:
        return self.metadata_source == METADATA_GENERATED


class FHVerificationRecord(models.Model):
    """Revision-bound verification execution record.

    ``contract_version`` names the contract the recorded execution followed:
    ``fair-bioheaders-janeway-worker/1`` for the bounded subprocess worker, or
    ``fair-bioheaders-janeway-detached-check/1`` for the detached
    metadata-document check, which runs the shared toolkit in the plugin process
    because the connected data file of a detached submission carries no FH*
    header for the worker to check.
    """

    submission = models.ForeignKey(RouteSubmission, on_delete=models.CASCADE, related_name="verification_records")
    contract_version = models.CharField(max_length=128)
    request_id = models.CharField(max_length=255)
    surface = models.CharField(max_length=16)

    source_sha256 = models.CharField(max_length=64, blank=True, default="")
    source_size_bytes = models.BigIntegerField(null=True, blank=True)
    context_sha256 = models.CharField(max_length=64, blank=True, default="")
    context_size_bytes = models.BigIntegerField(null=True, blank=True)

    overall = models.CharField(max_length=32, choices=CHECK_STATUS_CHOICES, default=STATUS_PENDING)
    stale = models.BooleanField(default=False)
    result_json = models.JSONField(null=True, blank=True)
    errors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)

    class Meta:
        app_label = "fhj_routes"
        indexes = [models.Index(fields=["submission", "created_at"])]

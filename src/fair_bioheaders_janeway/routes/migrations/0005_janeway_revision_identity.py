from django.db import migrations, models
from django.db.models import Count


def invalidate_duplicate_revisions(apps, schema_editor):
    RouteSubmission = apps.get_model("fhj_routes", "RouteSubmission")
    FHVerificationRecord = apps.get_model("fhj_routes", "FHVerificationRecord")
    duplicate_keys = (
        RouteSubmission.objects.values("surface", "host_object_id", "host_revision_id")
        .annotate(count=Count("pk"))
        .filter(count__gt=1)
    )
    for key in duplicate_keys.iterator():
        rows = list(
            RouteSubmission.objects.filter(
                surface=key["surface"],
                host_object_id=key["host_object_id"],
                host_revision_id=key["host_revision_id"],
            ).order_by("pk")
        )
        for index, row in enumerate(rows):
            FHVerificationRecord.objects.filter(submission_id=row.pk).update(
                stale=True, overall="stale"
            )
            if index == 0:
                row.verification_status = "pending"
                row.verification_detail = "duplicate legacy revision; verification must be rerun"
                row.approval_status = "pending"
                row.approval_detail = "duplicate legacy revision; approval must be rerun"
            else:
                row.host_revision_id = (
                    f"{row.host_revision_id[:210]}-legacy-duplicate-{row.pk}"
                )
                row.verification_status = "invalidated"
                row.verification_detail = "duplicate legacy revision identity invalidated"
                row.approval_status = "invalidated"
                row.approval_detail = "duplicate legacy revision identity invalidated"
            row.optional_verified_badge_status = "invalidated"
            row.table_status = "invalidated"
            row.download_status = "invalidated"
            row.save()


class Migration(migrations.Migration):
    dependencies = [
        ("fhj_routes", "0004_attachment_boundary"),
    ]

    operations = [
        migrations.AddField(
            model_name="routesubmission",
            name="journal_id",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="verification_context",
            field=models.JSONField(blank=True, null=True),
        ),
        migrations.RunPython(invalidate_duplicate_revisions, migrations.RunPython.noop),
        migrations.AddConstraint(
            model_name="routesubmission",
            constraint=models.UniqueConstraint(
                fields=("surface", "host_object_id", "host_revision_id"),
                name="fhj_unique_host_revision",
            ),
        ),
    ]

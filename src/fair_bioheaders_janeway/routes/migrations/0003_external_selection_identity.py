# Generated for #16 exact external selection (bounded local-fixture slice)

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("fhj_routes", "0002_detached_metadata_identity"),
    ]

    operations = [
        migrations.AddField(
            model_name="routesubmission",
            name="external_record_id",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_record_version",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_file_name",
            field=models.CharField(blank=True, default="", max_length=255),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_file_sha256",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_file_size_bytes",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_observed_sha256",
            field=models.CharField(blank=True, default="", max_length=64),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_observed_size_bytes",
            field=models.BigIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_download_status",
            field=models.CharField(blank=True, default="pending", max_length=32),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_byte_verification_status",
            field=models.CharField(blank=True, default="not-run", max_length=32),
        ),
        migrations.AddField(
            model_name="routesubmission",
            name="external_selection_evidence",
            field=models.JSONField(blank=True, null=True),
        ),
    ]

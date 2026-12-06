from django.db import migrations, models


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
        migrations.AddConstraint(
            model_name="routesubmission",
            constraint=models.UniqueConstraint(
                fields=("journal_id", "surface", "host_object_id", "host_revision_id"),
                condition=~models.Q(journal_id=""),
                name="fhj_unique_host_revision",
            ),
        ),
    ]

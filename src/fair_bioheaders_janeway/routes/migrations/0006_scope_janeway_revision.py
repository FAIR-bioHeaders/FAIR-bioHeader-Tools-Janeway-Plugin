from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fhj_routes", "0005_janeway_revision_identity")]

    # Development sandboxes may already have applied the first, unconditional
    # version of 0005. Replace its named constraint on both upgrade paths.
    operations = [
        migrations.RemoveConstraint(
            model_name="routesubmission", name="fhj_unique_host_revision",
        ),
        migrations.AddConstraint(
            model_name="routesubmission",
            constraint=models.UniqueConstraint(
                fields=("journal_id", "surface", "host_object_id", "host_revision_id"),
                condition=~models.Q(journal_id=""),
                name="fhj_unique_janeway_revision",
            ),
        ),
    ]

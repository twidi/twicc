# The auto-resume series of a session after a provider error.
#
# A nullable column without default: SQLite adds it in place (plain
# ADD COLUMN), with no table rebuild and no backfill.
# Design: docs/plans/2026-12-02-provider-error-auto-resume-design.md §4.2.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0187_session_project_cost_index"),
    ]

    operations = [
        migrations.AddField(
            model_name="session",
            name="auto_resume",
            field=models.JSONField(blank=True, default=None, null=True),
        ),
    ]

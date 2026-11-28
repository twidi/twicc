# Per-cron lifetime (Claude CLI 2.1.330+).
#
# The CLI now gives a recurring job the lifetime its CronCreate result reports
# (``maxAgeMs``, 30 days by default) instead of a fixed 7 days. Each row keeps
# its own ``expires_at``. Rows saved before this migration come from older CLIs,
# which keep the 7-day limit for their jobs: the backfill gives them that.

from datetime import timedelta

from django.db import migrations, models

LEGACY_RECURRING_MAX_AGE = timedelta(days=7)


def _backfill_expires_at(apps, schema_editor):
    SessionCron = apps.get_model("core", "SessionCron")
    for cron in SessionCron.objects.filter(recurring=True):
        cron.expires_at = cron.created_at + LEGACY_RECURRING_MAX_AGE
        cron.save(update_fields=["expires_at"])


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0185_timeline_turn_trigger_kind'),
    ]

    operations = [
        migrations.AddField(
            model_name='sessioncron',
            name='expires_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.RunPython(_backfill_expires_at, migrations.RunPython.noop),
    ]

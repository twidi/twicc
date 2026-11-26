"""State of the Codex compaction history repair on the one-row ``ContentCompressionSweep`` table.

Design: ``docs/plans/2026-11-26-codex-compaction-history-repair-design.md`` §6.
"""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0183_async_question_state_schema2'),
    ]

    operations = [
        migrations.AddField(
            model_name='contentcompressionsweep',
            name='compaction_repair_after',
            field=models.CharField(max_length=255, null=True),
        ),
        migrations.AddField(
            model_name='contentcompressionsweep',
            name='compaction_repair_done_at',
            field=models.DateTimeField(null=True),
        ),
    ]

# The ``wake`` kind of ``AgentInteraction``: a turn a Claude subagent starts in
# its own file. Only the choices change: no SQL runs, the table is untouched.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0188_session_auto_resume"),
    ]

    operations = [
        migrations.AlterField(
            model_name="agentinteraction",
            name="kind",
            field=models.CharField(
                choices=[
                    ("message", "Message"),
                    ("resume", "Resume"),
                    ("stop", "Stop"),
                    ("output", "Output"),
                    ("wake", "Wake"),
                ],
                max_length=20,
            ),
        ),
    ]

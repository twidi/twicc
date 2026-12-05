import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0191_session_rehome")]

    operations = [
        migrations.CreateModel(
            name="SessionMoveIntent",
            fields=[
                ("session", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                                 primary_key=True, serialize=False, to="core.session")),
                ("source_id", models.CharField(max_length=255)),
                ("destination_id", models.CharField(max_length=255)),
                ("awaiting_reply", models.BooleanField(default=True)),
                ("observed_at", models.DateTimeField(null=True)),
            ],
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0192_sessionmoveintent")]

    operations = [
        migrations.AddField(
            model_name="sessionmoveintent",
            name="origin",
            field=models.JSONField(default=dict),
        ),
    ]

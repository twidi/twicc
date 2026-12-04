from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('core', '0190_timeline_session_project_changed'),
    ]

    operations = [
        migrations.AddField(
            model_name='statisticsqueueentry',
            name='former_project_ids',
            field=models.JSONField(null=True),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0191_statistics_queue_former_projects")]

    operations = [
        migrations.AddField(
            model_name="session",
            name="stated_cwd",
            field=models.CharField(blank=True, max_length=500, null=True),
        ),
    ]

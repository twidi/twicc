from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0179_timeline_source_miss'),
    ]

    operations = [
        migrations.AddField(
            model_name='timelinesourcemiss',
            name='found_line',
            field=models.PositiveIntegerField(null=True),
        ),
    ]

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("core", "0193_sessionmoveintent_origin")]

    operations = [
        migrations.CreateModel(
            name="ProjectlessFolder",
            fields=[
                ("path", models.CharField(max_length=500, primary_key=True, serialize=False)),
                ("trusted", models.BooleanField()),
                ("projected_claude", models.BooleanField(default=False)),
                ("projected_codex", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
            ],
        ),
        migrations.AddField(
            model_name="session",
            name="projectless_folder",
            field=models.CharField(blank=True, max_length=500, null=True),
        ),
    ]

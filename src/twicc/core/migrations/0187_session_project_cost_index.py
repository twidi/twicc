# The project cost read covered by the project index.
#
# Every statistics batch sums ``total_cost`` over a project's root sessions
# (``statistics_prepare._PROJECT_COST``). Through ``idx_session_project_type_mtime``
# SQLite looked up every root row of the project in the wide session table
# (3.5 ms for 2,792 roots on the owner's database). The same index with
# ``total_cost`` as its last column covers the read (0.4 ms), and still serves the
# listings by project, type and mtime. Session is a small table (about 18,000 rows):
# the build takes about 40 ms.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0186_sessioncron_expires_at"),
    ]

    operations = [
        migrations.RemoveIndex(
            model_name="session",
            name="idx_session_project_type_mtime",
        ),
        migrations.AddIndex(
            model_name="session",
            index=models.Index(fields=["project", "type", "-mtime", "total_cost"],
                               name="idx_session_project_type_cost"),
        ),
    ]

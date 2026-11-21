# Message decisions used to copy the session's whole saved history (input origins and final
# proofs) into their payload for the classifier context: about 100 KB each, read only while the
# decision is pending. The decision worker now reads that history itself (TurnHistory in
# twicc/core/services/timeline_messages.py). Settled decisions never read their copy again, so
# one SQL statement removes it. Pending and running decisions keep theirs: the worker still uses
# it. Measured on a real database: 570 rows, 62.7 MB of payloads down to 3.1 MB, in 0.2 s.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0175_timeline_peer_events'),
    ]

    operations = [
        migrations.RunSQL(
            sql="""
                UPDATE core_timelinedecision
                SET payload = json_remove(payload, '$.input_context', '$.verified_refs')
                WHERE kind = 'message' AND status NOT IN ('pending', 'running')
                  AND (json_type(payload, '$.input_context') IS NOT NULL
                       OR json_type(payload, '$.verified_refs') IS NOT NULL)
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]

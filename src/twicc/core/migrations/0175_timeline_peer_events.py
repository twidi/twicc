# Peer events in the timeline (docs/plans/2026-11-20-timeline-peer-events-spec.md).
#
# One migration for the whole feature:
# - the 18 peer event kinds join the choices of TimelineEvent.kind (no SQL);
# - the partial index of the external authors is split in two, one per author
#   (external MCP, peer), so a filter on one never walks the rows of the other;
# - a partial index on the muted sessions serves the feed's visibility subquery.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0174_timeline_compaction_kinds'),
    ]

    operations = [
        migrations.AlterField(
            model_name='timelineevent',
            name='kind',
            field=models.CharField(choices=[('session.created', 'Session created'), ('title.changed', 'Title changed'), ('settings.changed', 'Settings changed'), ('process.started', 'Process started'), ('process.ended', 'Process ended'), ('user_message.sent', 'User message sent'), ('assistant_message.sent', 'Assistant message sent'), ('turn.started', 'Turn started'), ('turn.ended', 'Turn ended'), ('compaction.requested', 'Compaction requested'), ('compaction.completed', 'Compaction completed'), ('awaiting_input.started', 'Awaiting input started'), ('awaiting_input.ended', 'Awaiting input ended'), ('archived.started', 'Archived started'), ('archived.ended', 'Archived ended'), ('hidden.started', 'Hidden started'), ('hidden.ended', 'Hidden ended'), ('muted.started', 'Muted started'), ('muted.ended', 'Muted ended'), ('tree_detached.started', 'Tree detached started'), ('tree_detached.ended', 'Tree detached ended'), ('pinned.started', 'Pinned started'), ('pinned.ended', 'Pinned ended'), ('workflow.started', 'Workflow started'), ('workflow.ended', 'Workflow ended'), ('backend.started', 'Backend started'), ('backend.ended', 'Backend ended'), ('peer_request.received', 'Peer request received'), ('peer_request.sent', 'Peer request sent'), ('peer_request.verified', 'Peer request verified'), ('peer_request.refused', 'Peer request refused'), ('peer_request.cancelled', 'Peer request cancelled'), ('peer.accepted', 'Peer accepted'), ('peer.revoked', 'Peer revoked'), ('peer.broken', 'Peer broken'), ('peer.renamed', 'Peer renamed'), ('peer_message.received', 'Peer message received'), ('peer_message.delivered', 'Peer message delivered'), ('peer_message.done', 'Peer message done'), ('peer_message.refused', 'Peer message refused'), ('peer_message.session_linked', 'Peer message session linked'), ('peer_message.project_changed', 'Peer message project changed'), ('peer_message.sent', 'Peer message sent'), ('peer_message.failed', 'Peer message failed'), ('peer_message.resolved', 'Peer message resolved')], max_length=40),
        ),
        migrations.RemoveIndex(
            model_name='timelineevent',
            name='idx_timeline_external',
        ),
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(condition=models.Q(('actor', 'external'), ('via', 'mcp_external')), fields=['occurred_at', 'id'], name='idx_timeline_mcp_external'),
        ),
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(condition=models.Q(('actor', 'external'), ('via', 'peer')), fields=['occurred_at', 'id'], name='idx_timeline_peer'),
        ),
        migrations.AddIndex(
            model_name='session',
            index=models.Index(condition=models.Q(('mute_on_user_turn', True)), fields=['mute_on_user_turn'], name='idx_session_muted'),
        ),
    ]

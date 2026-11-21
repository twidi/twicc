# Timeline feed indexes (docs/plans/2026-11-21-timeline-feed-performance-spec.md, section 3.4).
#
# Two changes on TimelineEvent:
# - idx_timeline_kind_project (kind, project_id, occurred_at) serves the
#   kind-driven page of a family filter in a project scope. Kind first is a
#   contract (spec section 1.2): a project-first index changes today's plans;
# - the partial index of the external authors keeps its name and its condition
#   (actor = 'external' AND via IS NOT NULL) but becomes (via, occurred_at, id),
#   so an external-author query seeks its own path. The autodetector has no
#   AlterIndex: remove, then add, as 0175 did.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0176_strip_message_decision_context_copies'),
    ]

    operations = [
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(fields=['kind', 'project', 'occurred_at'], name='idx_timeline_kind_project'),
        ),
        migrations.RemoveIndex(
            model_name='timelineevent',
            name='idx_timeline_external',
        ),
        migrations.AddIndex(
            model_name='timelineevent',
            index=models.Index(condition=models.Q(('actor', 'external'), ('via__isnull', False)), fields=['via', 'occurred_at', 'id'], name='idx_timeline_external'),
        ),
    ]

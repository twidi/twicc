"""Explicit full-file replay for fixtures that predate bounded live slices."""

from twicc.providers.live_sync import LiveSyncLimits, LiveSyncUpdates


REPLAY_LIMITS = LiveSyncLimits()


def _ordered_union(left, right):
    return tuple(dict.fromkeys((*left, *right)))


# How two slice results combine, one rule per ``LiveSyncUpdates`` field.
# ``test_every_live_sync_field_has_a_merge_rule`` fails when a field is added without a rule.
MERGE_RULES = {
    "new_line_nums": lambda left, right: sorted(set(left) | set(right)),
    "modified_line_nums": lambda left, right: sorted(set(left) | set(right)),
    "agent_link_updates": lambda left, right: left + right,
    "workflow_link_updates": lambda left, right: left + right,
    "tool_result_updates": lambda left, right: left + right,
    "agent_stopped_updates": lambda left, right: left + right,
    "found_compact_summary": lambda left, right: left or right,
    "agent_interaction_updates": lambda left, right: left + right,
    "agent_run_state_updates": lambda left, right: left + right,
    "agents_resumed": lambda left, right: left + right,
    "title_updated_session_ids": _ordered_union,
    "unresolved_launcher_lookups": _ordered_union,
    "workflow_signals": lambda left, right: left + right,
    "new_user_messages": lambda left, right: left or right,
    "search_messages": lambda left, right: left + right,
    "message_records": lambda left, right: left + right,
    "shell_records": lambda left, right: left + right,
    "new_contents": lambda left, right: left + right,
    "folded_ancestor_id": lambda left, right: right or left,
}


def merge_live_updates(left: LiveSyncUpdates, right: LiveSyncUpdates) -> LiveSyncUpdates:
    """Combine the results of two consecutive slices into one, as a full replay would report them."""
    merged = LiveSyncUpdates(**{
        field: rule(getattr(left, field), getattr(right, field)) for field, rule in MERGE_RULES.items()
    })
    # A line new in either slice is new for the whole replay, not modified.
    return merged._replace(modified_line_nums=sorted(set(merged.modified_line_nums) - set(merged.new_line_nums)))


def drain_live_sync(compute, session, path, *, limits=None):
    limits = limits or REPLAY_LIMITS
    updates = LiveSyncUpdates.empty()
    while True:
        result = compute.sync_session_slice(session.id, path, limits=limits)
        updates = merge_live_updates(updates, result.updates)
        if not result.has_more:
            # Each slice loads its own session by id. Only the caller needs
            # this fixture instance refreshed, after the complete replay.
            session.refresh_from_db()
            return updates

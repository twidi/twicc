"""Server-side content filtering for shared sessions (design §6.2). The display
ceiling and frozen line are enforced in SQL so nothing above them ever reaches
the viewer's network tab."""

from __future__ import annotations

from collections.abc import Iterable

from django.db.models import Exists, OuterRef, Q

from twicc.core.enums import ItemKind

MESSAGE_KINDS = (ItemKind.USER_MESSAGE, ItemKind.ASSISTANT_MESSAGE, ItemKind.IMAGE)
TOOL_MODES = ("normal", "debug")

# ItemDisplayLevel: ALWAYS=1, COLLAPSIBLE=2, DEBUG_ONLY=3.
# A max_display_mode caps which levels are visible. Only "debug" exposes level 3.
_CEILING = {
    "conversation": 2,
    "simplified": 2,
    "normal": 2,
    "debug": 3,
}


def display_ceiling(max_display_mode: str) -> int:
    return _CEILING.get(max_display_mode, 2)


def allows_tools(options: dict) -> bool:
    return options.get("max_display_mode", "normal") in TOOL_MODES


def allows_subagents(options: dict) -> bool:
    # The launch and control cards are tools. A child prompt can be the
    # entire input to a hidden spawn call.
    return allows_tools(options) and options.get("include_subagents", True)


def live_state(session):
    from twicc.agent.registry import get_agent_manager_registry

    agent = get_agent_manager_registry().get(session.provider).get_live_agent(session.pk)
    return agent.state if agent else None


def _conversation_rows(normal, session):
    from twicc.core.session_queries import ordinary_turns

    # As in OrdinaryPreview, keep user messages, images and the final reply
    # per user turn. Apply ranges and the freeze *after* deciding finality:
    # requesting a prefix must never promote an intermediate message.
    candidates = normal.filter(kind__in=MESSAGE_KINDS)
    # The session object can predate an append. Bound the observed rows as
    # well as the turn lookup to the same committed prefix.
    turns, _ = ordinary_turns(normal, candidates.filter(line_num__lte=session.last_line), session.last_line)
    previous = normal.filter(kind=ItemKind.USER_MESSAGE, line_num__lt=OuterRef("line_num"))
    final = Q(kind=ItemKind.ASSISTANT_MESSAGE, last_assistant__isnull=True) & Exists(previous)
    if live_state(session) == "assistant_turn":
        final &= Q(next_user__lte=session.last_line)
    return turns.filter(Q(kind__in=(ItemKind.USER_MESSAGE, ItemKind.IMAGE)) | final)


def filtered_items_qs(session, *, max_display_mode: str, max_line: int | None, extra: Q | None = None):
    """Base queryset for a shared session's items, ceiling- and frozen-line-filtered.
    ``display_level`` NULL rows (uncomputed) are excluded except in debug (they'd
    only be visible there anyway)."""
    ceiling = display_ceiling(max_display_mode)
    qs = session.items.all()
    if ceiling < 3:
        qs = qs.filter(display_level__isnull=False, display_level__lte=ceiling)
    if max_display_mode == "conversation":
        qs = _conversation_rows(qs, session)
    elif max_display_mode not in TOOL_MODES:
        qs = qs.filter(kind__in=MESSAGE_KINDS)
    if max_line is not None:
        qs = qs.filter(line_num__lte=max_line)
    if extra is not None:
        qs = qs.filter(extra)
    return qs


def visible_call_lines(pairs: Iterable[tuple[str, int]], ceiling: int) -> set[tuple[str, int]]:
    """The ``(session id, line)`` pairs whose item is under the display ceiling.

    Same rule as :func:`filtered_items_qs`: below ``3`` an item needs a
    non-null ``display_level`` at or under the ceiling (a missing item is not
    visible). One query for all pairs; the share snapshot and the live
    ``share_agent_interaction`` relay both check a control card's call item
    with it, so a live viewer and a reloaded one agree.
    """
    from twicc.core.models import SessionItem

    pairs = set(pairs)
    if ceiling >= 3 or not pairs:
        return pairs
    rows = SessionItem.objects.filter(
        session_id__in={session_id for session_id, _ in pairs},
        line_num__in={line for _, line in pairs},
        display_level__isnull=False,
        display_level__lte=ceiling,
    ).values_list("session_id", "line_num")
    return {row for row in rows if row in pairs}


async def is_descendant_of(candidate, root, *, max_hops: int = 16) -> bool:
    """Whether ``candidate`` is a subagent descendant of ``root`` — walk
    ``parent_session`` up to ``max_hops`` (with a ``spawn_root`` shortcut)."""
    from asgiref.sync import sync_to_async

    if candidate.id == root.id:
        return False
    if candidate.spawn_root_id and candidate.spawn_root_id == root.id:
        return True
    node = candidate
    for _ in range(max_hops):
        parent_id = node.parent_session_id
        if parent_id is None:
            return False
        if parent_id == root.id:
            return True
        node = await sync_to_async(lambda pid=parent_id: type(root).objects.filter(id=pid).first())()
        if node is None:
            return False
    return False

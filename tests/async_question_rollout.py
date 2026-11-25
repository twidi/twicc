"""Codex rollout records that carry async questions and user replies, shared by the question tests."""


def record(kind, *, turn="t1", second=1, **data):
    return {
        "timestamp": f"2026-10-05T09:12:{second:02d}Z",
        "type": "event_msg",
        "payload": {"type": kind, "turn_id": turn, **data},
    }


def question(*, turn="t1", item="q1", second=1):
    return record(
        "item_completed",
        turn=turn,
        second=second,
        item={
            "type": "AgentMessage",
            "id": item,
            "delivery": "async",
            "phase": "final_answer",
            "content": [],
            "questions": [{"title": "Keep the menu?", "options": ["Yes", "No"]}],
        },
    )


def user(text, *, turn="t2", item="u1", second=3):
    return record(
        "item_completed",
        turn=turn,
        second=second,
        item={
            "type": "UserMessage",
            "id": item,
            "content": [{"type": "text", "text": text}],
        },
    )

"""Public message projections for links that do not grant access to tools."""

import orjson

from twicc.core.content_storage.readers import load_current
from twicc.core.enums import ItemDisplayLevel, ItemKind
from twicc.core.serializers import serialize_session_item, serialize_session_items_metadata
from twicc.providers.codex.canonical import completed_item, image_generation
from twicc.share.display import MESSAGE_KINDS, TOOL_MODES, filtered_items_qs, live_state


def _strings(source, *keys):
    return {key: source[key] for key in keys if isinstance(source.get(key), str)}


def _blocks(content, simplified):
    # Rebuild even text blocks: a native message may contain calls, results,
    # thinking, or extra fields carrying the pre-rewrite record.
    if not isinstance(content, list):
        return []
    blocks = []
    for index, block in enumerate(content):
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        if kind in ("text", "Text", "input_text"):
            public = _strings(block, "type", "text")
            if index and "<twicc:inline-artifact" in public.get("text", ""):
                # Inline publications refer to the original text block index.
                public["sharedTextIndex"] = index
            blocks.append(public)
        elif kind in ("image", "document", "local_image", "input_image"):
            public = _strings(block, "type", "image_url", "path", "title")
            if isinstance(source := block.get("source"), dict):
                public["source"] = _strings(source, "type", "media_type", "data")
            blocks.append(public)
        elif simplified and isinstance(kind, str) and kind.endswith("tool_use"):
            if blocks and blocks[-1]["type"] == "shared_count":
                blocks[-1]["count"] += 1
            else:
                blocks.append({"type": "shared_count", "count": 1})
    return blocks


def public_content(raw, kind, mode):
    """Only fields consumed by the two message renderers (and the message time) can cross this boundary."""
    try:
        record = orjson.loads(raw)
    except orjson.JSONDecodeError:
        return "{}"
    if not isinstance(record, dict):
        return "{}"
    simplified = mode == "simplified"
    user = kind == ItemKind.USER_MESSAGE
    if kind == ItemKind.IMAGE:
        image = image_generation(record)
        if not image or not isinstance(image.result, str):
            return "{}"
        item = {"type": "ImageGeneration", "result": image.result}
        if simplified and isinstance(image.revised_prompt, str):
            item["revised_prompt"] = image.revised_prompt
        result = {"type": "event_msg", "payload": {"type": "item_completed", "item": item}}
    elif (item := completed_item(record)) is not None:
        public = {"type": "UserMessage" if user else "AgentMessage", "content": _blocks(item.get("content"), False)}
        result = {"type": "event_msg", "payload": {"type": "item_completed", "item": public}}
    elif isinstance(message := record.get("message"), dict):
        role = "user" if user else "assistant"
        content = message.get("content")
        if not isinstance(content, str):
            content = _blocks(content, simplified and not user)
        result = {"type": role, "message": {"role": role, "content": content}}
    else:
        return "{}"
    if user and isinstance(manifest := record.get("twicc_attachments"), dict):
        entries = manifest.get("entries")
        if isinstance(entries, list):
            result["twicc_attachments"] = {"entries": [
                _strings(entry, "name", "kind", "mode") for entry in entries if isinstance(entry, dict)
            ]}
    # The message time (MessageTimestamp reads it). The metadata rows already carry it.
    result.update(_strings(record, "timestamp"))
    return orjson.dumps(result).decode()


def public_row(row, mode):
    """Use a line key for idempotent merging of live and HTTP counters.
    No name, id, timestamp, group coordinates or body accompanies a counter.
    """
    kind = row.get("kind")
    if kind not in MESSAGE_KINDS:
        if mode == "simplified" and row.get("display_level") == ItemDisplayLevel.COLLAPSIBLE:
            return {"line_num": row["line_num"], "kind": "tool_count"}
        return None
    result = {"line_num": row["line_num"], "kind": kind, "display_level": ItemDisplayLevel.ALWAYS,
              "timestamp": row.get("timestamp")}
    if "content" in row:
        result["content"] = public_content(row["content"], kind, mode)
    return result


def shared_metadata(session, max_display_mode, max_line):
    # Only the metadata pass needs collapsed rows. Range reads never load
    # their bodies, even when explicitly requested by line number.
    mode = "normal" if max_display_mode == "simplified" else max_display_mode
    qs = filtered_items_qs(session, max_display_mode=mode, max_line=max_line)
    if max_display_mode in TOOL_MODES:
        return serialize_session_items_metadata(qs)
    # Stream only the four fields we use. Do not materialize a second full
    # transcript or format a timestamp for every collapsed item.
    rows = qs.order_by("line_num").values("line_num", "kind", "display_level", "timestamp")
    result = []
    for row in rows.iterator():
        if public := public_row(row, max_display_mode):
            if public.get("timestamp"):
                public["timestamp"] = public["timestamp"].isoformat()
            result.append(public)
    return result


def shared_items(qs, mode):
    items = list(qs)
    load_current(items)
    if mode in TOOL_MODES:
        return [serialize_session_item(item) for item in items]
    return [public_row(serialize_session_item(item), mode) for item in items]


def live_rows(session, rows, mode, working, deferred):
    """Project just the new slice. Never forward a provisional last answer."""
    if mode == "conversation":
        if working:
            # The watcher emits ordered slices. A user line also closes the
            # preceding block when a prompt arrives during the same turn.
            result = []
            pending = None
            for row in rows:
                kind = row.get("kind")
                if kind == ItemKind.ASSISTANT_MESSAGE:
                    pending = row
                elif kind == ItemKind.USER_MESSAGE:
                    reply = public_row(pending, mode) if pending else None
                    if deferred and not reply:
                        reply = last_reply(session, before=row["line_num"])
                    deferred = False
                    if reply:
                        result.append(reply)
                    pending = None
                    result.append(public_row(row, mode))
                elif kind == ItemKind.IMAGE:
                    result.append(public_row(row, mode))
            return result, deferred or pending is not None
        replies = [row["line_num"] for row in rows if row.get("kind") == ItemKind.ASSISTANT_MESSAGE]
        if replies:
            qs = filtered_items_qs(session, max_display_mode=mode, max_line=None)
            allowed = set(qs.filter(line_num__in=replies).values_list("line_num", flat=True))
            rows = [r for r in rows if r.get("kind") != ItemKind.ASSISTANT_MESSAGE or r["line_num"] in allowed]
    return [projected for row in rows if (projected := public_row(row, mode))], False


def last_reply(session, before=None):
    """Release a deferred reply when the turn closes, including on mid-turn joins."""
    if before is None and live_state(session) == "assistant_turn":
        return None
    qs = session.items.filter(display_level__lte=ItemDisplayLevel.COLLAPSIBLE, line_num__lte=session.last_line)
    if before is not None:
        qs = qs.filter(line_num__lt=before)
    user = qs.filter(kind=ItemKind.USER_MESSAGE).order_by("-line_num").values_list("line_num", flat=True).first()
    if user is None:
        return None
    item = qs.filter(kind=ItemKind.ASSISTANT_MESSAGE, line_num__gt=user).order_by("-line_num").first()
    if item is None:
        return None
    load_current([item])
    return public_row(serialize_session_item(item), "conversation")

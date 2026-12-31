"""Session-share HTTP views. Thin wrappers: resolve context, then delegate to the
shared item-query helpers, applying the display ceiling + frozen line."""

from __future__ import annotations

import re

from asgiref.sync import sync_to_async
from django.http import Http404, HttpResponseNotAllowed, JsonResponse

from twicc.core.content_storage.readers import aload_current, effective_current, load_current
from twicc.core.serializers import (
    session_compute_ready,
    serialize_session_item,
)
from twicc.core.session_queries import (
    aggregate_tool_states,
    parse_line_ranges,
    build_subagents_state,
    tree_agent_links,
    visible_tree_agent_ids,
    tool_results_payload,
)
from twicc.share.display import allows_subagents, allows_tools, display_ceiling, filtered_items_qs, is_descendant_of
from twicc.share.transcript import public_content, shared_items, shared_metadata
from twicc.share.headers import apply_share_headers
from twicc.share.html import share_page_response
from twicc.share.resolver import SharePasswordRequired, password_required_response, resolve_or_404
from twicc.core.ui_messages import ui_error


def _json(data, *, safe=True):
    return apply_share_headers(JsonResponse(data, safe=safe))


def _not_ready():
    response = JsonResponse({"error": "session_not_ready"}, status=409)
    return apply_share_headers(response)


async def _ctx(request, token):
    """Resolve or translate the password/404 outcome into a response the caller
    returns directly. Returns (ctx, None) or (None, response)."""
    try:
        ctx = await resolve_or_404(request, token)
    except SharePasswordRequired:
        return None, password_required_response(request, token)
    if ctx.share.kind != "session":
        raise Http404("This link is not available.")
    return ctx, None


async def _snapshot_allowed_child_ids(ctx):
    """For a snapshot share, the set of subagent ids spawned by a ROOT tool_use at or
    before the frozen line. ``None`` = no snapshot clamp (everything allowed)."""
    frozen = ctx.options.get("frozen_at_line") if ctx.options.get("mode") == "snapshot" else None
    if frozen is None:
        return None
    from twicc.core.models import AgentLink

    return set(await sync_to_async(list)(
        AgentLink.objects.filter(session=ctx.session, tool_use_line_num__lte=frozen)
        .values_list("agent_id", flat=True)
    ))


async def _crosses_allowed_root_child(sub, root, allowed_ids) -> bool:
    """Snapshot visibility follows launch owners, not flat storage parents."""
    links = await sync_to_async(tree_agent_links)(root)
    return sub.id in visible_tree_agent_ids(root.id, links, allowed_ids)


async def _resolve_shared_subagent(ctx, sid):
    """Return the descendant subagent Session or raise 404. Only reachable when
    include_subagents is on. In snapshot mode a subagent spawned by a post-freeze
    root tool_use (directly, or as the ancestor of a nested subagent) stays hidden —
    subagents aren't line-clamped (design), but post-freeze ones must not leak."""
    from twicc.core.models import Session

    if not allows_subagents(ctx.options):
        raise Http404("Not found")
    sub = await sync_to_async(lambda: Session.objects.filter(id=sid).first())()
    if sub is None or not await is_descendant_of(sub, ctx.session):
        raise Http404("Not found")
    allowed = await _snapshot_allowed_child_ids(ctx)
    if allowed is not None and not await _crosses_allowed_root_child(sub, ctx.session, allowed):
        raise Http404("Not found")
    return sub


async def _resolve_ready_content_session(ctx, subagent_id=None):
    if not session_compute_ready(ctx.session):
        return None, _not_ready()
    session = ctx.session if subagent_id is None else await _resolve_shared_subagent(ctx, subagent_id)
    if not session_compute_ready(session):
        return None, _not_ready()
    return session, None


# ── Page ────────────────────────────────────────────────────────────────────

async def share_session_page(request, ctx):
    from twicc.core.serializers import serialize_share_public_meta

    meta = await sync_to_async(serialize_share_public_meta)(ctx.share)
    # View tracking (Phase 8) — accumulate a page view.
    from twicc.share.view_tracking import note_view
    note_view(ctx.share, request)
    return share_page_response(token_path=f"/share/{ctx.share.token}", meta=meta)


# ── API ─────────────────────────────────────────────────────────────────────

async def share_session_meta(request, token):
    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    from twicc.core.serializers import serialize_share_public_meta
    return _json(await sync_to_async(serialize_share_public_meta)(ctx.share))


def _ceiling_kwargs(ctx, session):
    opts = ctx.options
    max_line = None
    if opts.get("mode") == "snapshot":
        # Fail closed: a snapshot must never serve the live tail. If the freeze point
        # is somehow missing (malformed share), fall back to the session's last_line
        # rather than serving unbounded live content.
        frozen = opts.get("frozen_at_line")
        max_line = frozen if frozen is not None else session.last_line
    # Subagents are never frozen-line clamped (frozen line applies to the root).
    if session.id != ctx.session.id:
        max_line = None
    return {"max_display_mode": opts.get("max_display_mode", "normal"), "max_line": max_line}


async def _items_metadata(request, token, subagent_id=None):
    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    session, not_ready = await _resolve_ready_content_session(ctx, subagent_id)
    if not_ready:
        return not_ready
    return _json(await sync_to_async(shared_metadata)(session, **_ceiling_kwargs(ctx, session)), safe=False)


async def _items(request, token, subagent_id=None):
    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    session, not_ready = await _resolve_ready_content_session(ctx, subagent_id)
    if not_ready:
        return not_ready
    ranges = parse_line_ranges(request.GET.getlist("range"))
    if ranges is None:
        return _json(ui_error("At least one 'range' query parameter is required", 'backend.sharing.rangeRequired'), safe=True)
    qs = filtered_items_qs(session, extra=ranges, **_ceiling_kwargs(ctx, session)).order_by("line_num")
    return _json(await sync_to_async(shared_items)(qs, ctx.options.get("max_display_mode", "normal")), safe=False)


async def _tool_results(request, token, line_num, tool_id, subagent_id=None):
    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    if not allows_tools(ctx.options):
        raise Http404("Not found")
    session, not_ready = await _resolve_ready_content_session(ctx, subagent_id)
    if not_ready:
        return not_ready
    # Tool-result rows are always at/under the ceiling for a visible tool_use, but
    # clamp to the frozen line defensively so a snapshot never leaks a post-freeze result.
    max_line = _ceiling_kwargs(ctx, session)["max_line"]
    payload = await sync_to_async(tool_results_payload)(session, line_num, tool_id, max_line)
    return _json(payload)


# A tool_result line carrying an originalFile can be large; skip past this and the
# viewer falls back to the input-based diff (matches the owner's "file too large").
_MAX_BACKEND_PATCH_BYTES = 1_000_000


async def _result_items(request, token, tool_id, subagent_id=None):
    """Raw content of the tool_result line(s) backing one tool call, ceiling-EXEMPT
    (gated by ``ToolResultLink`` like tool-results) but frozen-clamped. The full-file
    Edit / apply_patch diff needs ``structuredPatch`` + ``originalFile`` (Claude) or
    ``original_files`` (Codex), which live in a DEBUG_ONLY line the display ceiling
    drops from ``/items``. Provider-agnostic: returns ``serialize_session_item`` and
    lets the reused per-provider frontend extract — no Claude/Codex logic here."""
    from twicc.core.models import SessionItem, ToolResultLink

    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    if not allows_tools(ctx.options):
        raise Http404("Not found")
    session, not_ready = await _resolve_ready_content_session(ctx, subagent_id)
    if not_ready:
        return not_ready
    link_lines = await sync_to_async(list)(
        ToolResultLink.objects.filter(session=session, tool_use_id=tool_id)
        .values_list("tool_result_line_num", flat=True)
    )
    if not link_lines:
        return _json([], safe=False)
    max_line = _ceiling_kwargs(ctx, session)["max_line"]
    qs = SessionItem.objects.filter(session=session, line_num__in=link_lines)
    if max_line is not None:
        qs = qs.filter(line_num__lte=max_line)
    items = await sync_to_async(list)(qs.order_by("line_num"))
    await aload_current(items)
    out = [serialize_session_item(i) for i in items if len(effective_current(i) or "") <= _MAX_BACKEND_PATCH_BYTES]
    return _json(out, safe=False)


async def _tool_states(request, token, subagent_id=None):
    """Mirror of the owner's ``views.tool_states`` aggregation, restricted to links
    whose tool_use is a VISIBLE item (ceiling + frozen line) — a hidden tool_use
    must not leak its ``error``/``extra`` through the state endpoint. In a frozen
    snapshot, results landed after the freeze don't exist for viewers either."""
    from twicc.core.models import ToolResultLink

    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    if not allows_tools(ctx.options):
        raise Http404("Not found")
    session, not_ready = await _resolve_ready_content_session(ctx, subagent_id)
    if not_ready:
        return not_ready
    kw = _ceiling_kwargs(ctx, session)
    visible_lines = filtered_items_qs(session, **kw).values("line_num")
    links_qs = ToolResultLink.objects.filter(session=session, tool_use_line_num__in=visible_lines)
    if kw["max_line"] is not None:
        links_qs = links_qs.filter(tool_result_line_num__lte=kw["max_line"])
    tools = await sync_to_async(aggregate_tool_states)(links_qs)
    return _json({"tools": tools})


async def share_session_subagents(request, token):

    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    if not session_compute_ready(ctx.session):
        return _not_ready()
    if not allows_subagents(ctx.options):
        return _json([], safe=False)
    frozen = ctx.options.get("frozen_at_line") if ctx.options.get("mode") == "snapshot" else None
    if ctx.options.get("mode") == "snapshot" and frozen is None:
        frozen = ctx.session.last_line
    ceiling = display_ceiling(ctx.options.get("max_display_mode", "normal"))
    payload = await sync_to_async(build_subagents_state)(
        ctx.session, frozen_at_line=frozen, display_ceiling=ceiling,
    )
    return _json(payload, safe=False)


# Public entry points (URL-mapped). Method-guarded, delegating to the helpers above.

async def api_meta(request, token):
    return await share_session_meta(request, token)


async def api_items_metadata(request, token):
    return await _items_metadata(request, token)


async def api_items(request, token):
    return await _items(request, token)


async def api_tool_results(request, token, line_num, tool_id):
    return await _tool_results(request, token, line_num, tool_id)


async def api_tool_states(request, token):
    return await _tool_states(request, token)


async def api_backend_patch(request, token, tool_id):
    return await _result_items(request, token, tool_id)


async def api_subagents(request, token):
    return await share_session_subagents(request, token)


async def api_subagent_items_metadata(request, token, subagent_id):
    return await _items_metadata(request, token, subagent_id)


async def api_subagent_items(request, token, subagent_id):
    return await _items(request, token, subagent_id)


async def api_subagent_tool_results(request, token, subagent_id, line_num, tool_id):
    return await _tool_results(request, token, line_num, tool_id, subagent_id)


async def api_subagent_tool_states(request, token, subagent_id):
    return await _tool_states(request, token, subagent_id)


async def api_subagent_backend_patch(request, token, subagent_id, tool_id):
    return await _result_items(request, token, tool_id, subagent_id)


# ── Inline transcript media (design §6.2) ───────────────────────────────────

def _open_referenced_media(ctx, line, filename):
    # Both decompression and the reference scan can touch a large message.
    from twicc.paths import get_session_artifacts_dir
    from twicc.views import safe_open_artifact

    items = filtered_items_qs(ctx.session, **_ceiling_kwargs(ctx, ctx.session))
    item = items.filter(line_num=line).first()
    if item is None:
        return None
    load_current([item])
    reference = f"/artifacts/{ctx.session.id}/{filename}"
    content = effective_current(item) or ""
    if not allows_tools(ctx.options):
        content = public_content(content, item.kind, ctx.options["max_display_mode"])
    if not re.search(re.escape(reference) + r"(?![A-Za-z0-9_.-])", content):
        return None
    return safe_open_artifact(get_session_artifacts_dir(ctx.session.id), filename)


async def share_session_media(request, token, filename):
    """Serve an inline artifact image referenced by the transcript, confined to the
    shared session's artifacts dir + the extension allowlist (same contract as
    ``views.session_artifact``, keyed by token — both share ``safe_open_artifact``)."""
    from django.http import FileResponse
    from twicc.views import _classify_artifact_filename

    if request.method not in ("GET", "HEAD"):
        return HttpResponseNotAllowed(["GET", "HEAD"])
    ctx, resp = await _ctx(request, token)
    if resp:
        return resp
    if not session_compute_ready(ctx.session):
        return _not_ready()
    content_type = _classify_artifact_filename(filename)
    if content_type is None:
        raise Http404("Artifact not found")
    line = request.GET.get("line", "")
    if not (line.isascii() and line.isdigit() and 0 < len(line) <= 10):
        raise Http404("Artifact not found")
    fp = await sync_to_async(_open_referenced_media)(ctx, int(line), filename)
    if fp is None:
        raise Http404("Artifact not found")
    return apply_share_headers(FileResponse(fp, content_type=content_type, as_attachment=False))

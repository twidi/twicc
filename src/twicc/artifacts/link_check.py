"""Link-opening check for public share viewers (design
docs/plans/2026-12-10-artifact-link-opening-design.md §6).

A viewer is never prompted: the share's trusted host asks the server whether
the owner allowed links to the URL's host. Only the persisted
``ArtifactBookmark.link_allowed_hosts`` counts. The network allowlist plays no
part, and nothing here fetches anything.
"""

from __future__ import annotations

import httpx
import orjson
from django.http import HttpResponseNotAllowed, JsonResponse

from twicc.artifacts.proxy import normalize_host_key


def link_check_response(request, link_allowed_hosts: dict | None) -> JsonResponse | HttpResponseNotAllowed:
    """Answer ``POST {"url": ...}`` with ``{"allowed": bool}``: whether the URL's
    normalized ``scheme://host:port`` is in ``link_allowed_hosts``. A non-POST
    is 405; a bad body, or a non-http(s) or malformed URL, is 400. The caller
    applies the share headers."""
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])
    try:
        payload = orjson.loads(request.body)
    except orjson.JSONDecodeError:
        return JsonResponse({"error": "bad_request", "reason": "invalid_json"}, status=400)
    url = payload.get("url") if isinstance(payload, dict) else None
    if not isinstance(url, str) or not url:
        return JsonResponse({"error": "bad_request", "reason": "missing_url"}, status=400)
    try:
        key = normalize_host_key(url)
    except (ValueError, httpx.InvalidURL):
        return JsonResponse({"error": "bad_request", "reason": "invalid_url"}, status=400)
    return JsonResponse({"allowed": key in (link_allowed_hosts or {})})

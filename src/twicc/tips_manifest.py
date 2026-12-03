"""In-memory manifest of available tips.

Built once at boot by scanning the tips assets dir and parsing each .md
file's YAML front-matter. In production the manifest stays frozen until
the next restart. In dev (``TWICC_DEBUG`` set by devctl), the
:func:`start_tips_watcher_task` background loop re-scans the tips
directory every :data:`TIPS_WATCH_INTERVAL_S` seconds and re-broadcasts
the manifest over the ``tips_manifest_pushed`` WS message whenever it
detects a change — so adding, renaming, or removing a tip while the
backend is running no longer requires a restart.

The body of each .md is **not** read here. The frontend fetches it
directly via HTTP from /static/tips/<key>.md.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from pathlib import Path
from typing import NamedTuple

import yaml

from twicc.periodic_ticks import stopped_before_tick

logger = logging.getLogger(__name__)

KEY_PATTERN = re.compile(r"^[a-z0-9-]+$")
PLATFORM_VALUES = frozenset({"mobile", "desktop"})
OS_VALUES = frozenset({"mac", "linux", "windows"})
FRONT_MATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)

# Dev-only polling interval. Polling rather than watchfiles/inotify keeps
# the kernel surface to zero and is cheap enough for a couple dozen .md
# files — the loop wakes every TIPS_WATCH_INTERVAL_S seconds, re-scans,
# and broadcasts only when the serialized manifest actually changed.
TIPS_WATCH_INTERVAL_S = 10


class TipMeta(NamedTuple):
    key: str
    title: str
    platform: list[str] | None
    os: list[str] | None
    providers_any: list[str] | None
    providers_all: list[str] | None


_manifest: dict[str, TipMeta] = {}


def init_manifest(quiet: bool = False) -> None:
    """Scan the tips dir and (re)bind the in-memory manifest.

    Called once at startup by :mod:`twicc.cli.run`. Also called repeatedly
    by :func:`start_tips_watcher_task` in dev mode; that caller passes
    ``quiet=True`` so the periodic re-scan doesn't spam the log.
    """
    global _manifest
    from twicc.paths import get_tips_assets_dir
    _manifest = scan_tips_dir(get_tips_assets_dir())
    if not quiet:
        logger.info("Tips manifest: %d tips loaded", len(_manifest))


async def start_tips_watcher_task(stop_event: asyncio.Event) -> None:
    """Dev-only periodic re-scan of the tips dir.

    When ``TWICC_DEBUG`` is set (devctl injects it into the backend
    process; production wheels never see it), this coroutine polls the
    tips dir every :data:`TIPS_WATCH_INTERVAL_S` seconds, rebuilds the
    in-memory manifest, and pushes ``tips_manifest_pushed`` to every
    connected client when the serialized form differs from the previous
    snapshot. No-op otherwise — production manifests stay frozen at boot.

    Polling (rather than watchfiles/inotify) keeps the kernel footprint
    to zero and matches the volume here (a few dozen small ``.md`` files
    scanned in under a millisecond).
    """
    if os.environ.get("TWICC_DEBUG", "").strip().lower() not in ("1", "true", "yes"):
        return

    # Import here so the prod path doesn't pay the channels import cost
    # at module load. ``get_channel_layer()`` returns the same in-memory
    # layer the WSConsumer joins under the ``updates`` group.
    from channels.layers import get_channel_layer
    channel_layer = get_channel_layer()

    from twicc.paths import get_tips_assets_dir

    last_snapshot = manifest_to_dict()
    # None: the first tick always re-scans (a tip may have changed since the boot scan).
    last_signature = None
    logger.info(
        "Tips watcher: polling every %ds (TWICC_DEBUG enabled)",
        TIPS_WATCH_INTERVAL_S,
    )

    while not stop_event.is_set():
        # On the shared ticks (``twicc.periodic_ticks``): one loop wake-up with the other periodic tasks.
        if await stopped_before_tick(stop_event, TIPS_WATCH_INTERVAL_S):
            break  # stop_event fired — exit cleanly

        try:
            # The directory listing does file I/O too — run off the event loop.
            signature = await asyncio.to_thread(markdown_signature, get_tips_assets_dir())
            if signature == last_signature:
                continue  # no tip file added, removed or rewritten: the manifest is the same
            last_signature = signature
            # scan_tips_dir does file I/O — run off the event loop.
            await asyncio.to_thread(init_manifest, True)
            current = manifest_to_dict()
            if current != last_snapshot:
                last_snapshot = current
                await channel_layer.group_send(
                    "updates",
                    {
                        "type": "broadcast",
                        "data": {
                            "type": "tips_manifest_pushed",
                            "manifest": current,
                        },
                    },
                )
                logger.info(
                    "Tips manifest changed, re-broadcasted (%d tips)",
                    len(current),
                )
        except Exception:  # noqa: BLE001 — keep the loop alive across transient errors
            logger.exception("Tips watcher: scan/broadcast failed")


def markdown_signature(directory: Path) -> tuple:
    """Name, size and modification time of each ``.md`` file of ``directory``; ``()`` when unreadable.

    A dev watcher re-parses its front-matters only when this changes: parsing every file every
    10 seconds cost ~15-30 ms of CPU for nothing. An entry that cannot be read (a dangling
    symlink) counts by its name only, as the scan skips it and keeps the others.
    """
    try:
        with os.scandir(directory) as entries:
            names = [entry.name for entry in entries if entry.name.endswith(".md")]
    except OSError:
        return ()
    signature = []
    for name in sorted(names):
        try:
            stat = os.stat(os.path.join(directory, name))
        except OSError:
            signature.append((name, None, None))
        else:
            signature.append((name, stat.st_size, stat.st_mtime_ns))
    return tuple(signature)


def get_manifest() -> dict[str, TipMeta]:
    return _manifest


def manifest_to_dict() -> dict[str, dict]:
    """JSON-serializable form for the WS / bootstrap wire payload."""
    return {
        key: {
            "title": tip.title,
            "platform": tip.platform,
            "os": tip.os,
            "providers_any": tip.providers_any,
            "providers_all": tip.providers_all,
        }
        for key, tip in _manifest.items()
    }


def scan_tips_dir(directory: Path) -> dict[str, TipMeta]:
    """Pure scan + parse + validate. Invalid tips are logged and excluded."""
    result: dict[str, TipMeta] = {}
    if not directory.is_dir():
        logger.warning("Tips directory not found: %s", directory)
        return result

    for path in sorted(directory.glob("*.md")):
        key = path.stem
        # Silently skip files that obviously aren't tips: anything whose
        # name starts with an uppercase letter (README.md, LICENSE.md, …).
        # The KEY_PATTERN check below would already exclude them, but we
        # treat them as documentation files so the boot log stays clean.
        # The warning is reserved for files that look like tips but have
        # malformed keys (e.g. mixed case, underscore, accent).
        if key and key[0].isupper():
            continue
        if not KEY_PATTERN.match(key):
            logger.warning("Tip %s: key does not match [a-z0-9-]+, skipped", key)
            continue
        try:
            meta = _parse_tip_file(key, path)
        except (ValueError, OSError) as exc:
            # ValueError covers parse / validation failures (incl. UnicodeDecodeError).
            # OSError covers permission denied, IsADirectoryError, etc. — the spec
            # requires the scan to keep going through any single bad file.
            logger.warning("Tip %s: %s, skipped", key, exc)
            continue
        result[key] = meta
    return result


def _parse_tip_file(key: str, path: Path) -> TipMeta:
    text = path.read_text(encoding="utf-8")
    match = FRONT_MATTER_RE.match(text)
    if not match:
        raise ValueError("missing or malformed front-matter")
    try:
        fm = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid YAML front-matter: {exc}") from exc
    if not isinstance(fm, dict):
        # ValueError, not TypeError: the caller catches (ValueError, OSError) to
        # skip a single bad file and keep scanning.
        raise ValueError("front-matter must be a YAML mapping")  # noqa: TRY004

    title = fm.get("title")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("missing or invalid 'title'")

    return TipMeta(
        key=key,
        title=title.strip(),
        platform=_validate_array(fm, "platform", PLATFORM_VALUES),
        os=_validate_array(fm, "os", OS_VALUES),
        providers_any=_validate_array(fm, "providers_any", allowed=None),
        providers_all=_validate_array(fm, "providers_all", allowed=None),
    )


def _validate_array(
    fm: dict, field: str, allowed: frozenset[str] | None
) -> list[str] | None:
    """Validate the optional ``field``. Returns None if absent, otherwise a list."""
    if field not in fm:
        return None
    value = fm[field]
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ValueError(f"'{field}' must be an array of strings")
    if allowed is not None:
        bad = [x for x in value if x not in allowed]
        if bad:
            raise ValueError(f"'{field}' has invalid values: {bad}")
    return value

"""Read Claude spawn sidecars from the root's flat subagents directory."""
from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import NamedTuple

import orjson

from twicc.provider_homes import claude_projects_dir


class SubagentSpawnMeta(NamedTuple):
    agent_id: str
    tool_use_id: str | None
    parent_agent_id: str | None
    spawn_depth: int | None


def subagents_dir_for_file(file_path: str) -> Path:
    path = claude_projects_dir() / file_path
    if path.parent.name == "subagents":
        return path.parent
    return path.with_suffix("") / "subagents"


def read_subagent_meta(directory: Path, agent_id: str) -> SubagentSpawnMeta | None:
    try:
        data = orjson.loads((directory / f"agent-{agent_id}.meta.json").read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    parent = data.get("parentAgentId")
    tool = data.get("toolUseId")
    depth = data.get("spawnDepth")
    # A malformed launcher must not silently turn into a depth-1 root launcher.
    if parent is not None and (not isinstance(parent, str) or not parent):
        return None
    if tool is not None and (not isinstance(tool, str) or not tool):
        return None
    return SubagentSpawnMeta(agent_id, tool, parent, depth if type(depth) is int else None)


_META_NAME = re.compile(r"agent-(a[0-9a-f]+)\.meta\.json")
# Directories whose sidecars stay decoded between scans (least recently scanned dropped first).
META_CACHE_DIRECTORIES = 16
_meta_cache: OrderedDict[str, dict[str, tuple[tuple[int, int, int, int], SubagentSpawnMeta | None]]] = OrderedDict()
_meta_cache_lock = threading.Lock()


def read_subagent_metas(directory: Path) -> dict[str, SubagentSpawnMeta]:
    """Every readable sidecar of ``directory``, by agent id.

    A launch scans the whole directory to find its new agent's sidecar (the file name is
    the agent id, the launching call is inside). A sidecar keeps its decoded value until
    its inode, size or timestamps change: Claude rewrites it when the agent finishes, and
    a rescan reads only new or changed files instead of every sidecar of the tree.
    """
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return {}
    key = os.fspath(directory)
    with _meta_cache_lock:
        known = _meta_cache.pop(key, {})
    fresh = {}
    result = {}
    for entry in entries:
        match = _META_NAME.fullmatch(entry.name)
        if not match:
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        stamp = (stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
        cached = known.get(entry.name)
        meta = cached[1] if cached is not None and cached[0] == stamp else read_subagent_meta(directory, match[1])
        fresh[entry.name] = (stamp, meta)
        if meta is not None:
            result[meta.agent_id] = meta
    with _meta_cache_lock:
        _meta_cache[key] = fresh
        while len(_meta_cache) > META_CACHE_DIRECTORIES:
            _meta_cache.popitem(last=False)
    return result

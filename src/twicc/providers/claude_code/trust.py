"""Read/write the Claude Code per-project trust flag in the CLI's global config file.

``~/.claude.json`` by default, ``$CLAUDE_CONFIG_DIR/.claude.json`` when the home
is relocated (``twicc.provider_homes.claude_global_config_path``).

Read = the project's **exact** entry only (no walk-up): seeding adopts a genuine
own decision, never an inherited one. Write = atomic read-modify-write that
touches only ``hasTrustDialogAccepted`` for the given directory and preserves
every other key, under an advisory sidecar lock. See
docs/archives/plans/2026-06-09-project-trust-design.md §7. One exception:
:func:`remove_project_entries_under` removes whole entries, for the temporary
projectless folders that TwiCC deletes.
"""

from __future__ import annotations

import fcntl
import logging
import os
from collections.abc import Callable, Iterable
from pathlib import Path

import orjson

logger = logging.getLogger(__name__)


def _config_path() -> Path:
    from twicc.provider_homes import claude_global_config_path

    return claude_global_config_path()


def read_trust(directory: str) -> bool | None:
    """Return ``hasTrustDialogAccepted`` for the EXACT *directory*, else None.

    None means "no own decision recorded" (absent entry, missing/corrupt file,
    or a non-boolean value). We never walk up parents here — that is the CLI's
    runtime behaviour, not a decision *for this directory*.
    """
    path = _config_path()
    try:
        data = orjson.loads(path.read_bytes())
    except FileNotFoundError:
        return None
    except (orjson.JSONDecodeError, ValueError, OSError):
        logger.warning("Could not read %s for trust seeding", path, exc_info=True)
        return None
    if not isinstance(data, dict):
        return None
    entry = (data.get("projects") or {}).get(directory)
    if not isinstance(entry, dict):
        return None
    value = entry.get("hasTrustDialogAccepted")
    return value if isinstance(value, bool) else None


def write_trust(directory: str, trusted: bool) -> None:
    """Set ``projects[directory].hasTrustDialogAccepted`` to *trusted*."""
    _mutate_trust({directory: trusted})


def ensure_own_dirs_trusted(directories: Iterable[str]) -> list[str]:
    """Trust TwiCC's own directory roots in the CLI; return the ones actually written.

    The interactive CLI (hybrid mode) asks "Adding a new directory: … Do you
    trust it?" for each ``--add-dir`` that no trusted entry covers, and nobody
    answers it in tmux: the start times out. An entry covers its whole subtree
    (up to the git repository root when the directory is inside one; verified on
    CLI 2.1.332), so trusting the roots of TwiCC's per-session dirs
    (``artifacts/``, ``scratch/``, ``hybrid/`` of the data dir) once silences the
    dialog for every session. These are TwiCC's own directories, never a user
    project: project trust stays a human decision. A ``false`` there is
    overwritten: the CLI writes one by itself for any working directory it ran
    in untrusted (its default project entry), so it is no decision (the same
    reading as the project-trust seeding), and keeping it would make every
    hybrid start wait for a dialog nobody answers.

    Known limit: a TwiCC project registered exactly at one of these roots shares
    its entry. A human "untrusted" for it is written back to ``true`` at the
    next hybrid start (TwiCC's own trust, in its DB, still clamps the project),
    and a later seeding would read this ``true`` as a human decision.

    One read of the file, and a write only when a root lacks its entry. No
    in-process cache on purpose: re-reading at each start repairs an entry a
    concurrent CLI save lost.
    """
    wanted = sorted(set(directories))
    path = _config_path()
    try:
        raw = path.read_bytes()
        data = orjson.loads(raw) if raw.strip() else {}
    except FileNotFoundError:
        data = {}
    except (orjson.JSONDecodeError, ValueError, OSError):
        logger.warning("Could not read %s to trust TwiCC's own dirs", path, exc_info=True)
        return []
    projects = data.get("projects") if isinstance(data, dict) else None
    projects = projects if isinstance(projects, dict) else {}
    missing = [
        directory for directory in wanted
        if not (isinstance(entry := projects.get(directory), dict) and entry.get("hasTrustDialogAccepted") is True)
    ]
    if not missing:
        return []
    return _mutate_trust(dict.fromkeys(missing, True))


def clear_trust(directory: str) -> None:
    """Remove ``projects[directory].hasTrustDialogAccepted`` (reset to inherit).

    Leaves any other keys of the project entry intact; with no own flag the CLI
    falls back to its parent walk-up at runtime.
    """
    _mutate_trust({directory: None})


def remove_project_entries_under(folder: str) -> list[str]:
    """Remove the whole ``projects`` entries of *folder* and of every path inside it; return the removed keys.

    A key matches when it equals *folder* or starts with ``folder + "/"``
    (exact keys: ``<folder>x`` is another path). Same lock and atomic write
    as :func:`_mutate_trust`. Used when TwiCC deletes a temporary projectless
    folder (``twicc.core.services.temporary_folder_cleanup``).
    """
    inside = folder + "/"

    def remove(data: dict) -> list[str]:
        projects = data.get("projects")
        if not isinstance(projects, dict):
            return []
        removed = [key for key in projects if key == folder or key.startswith(inside)]
        for key in removed:
            del projects[key]
        return removed

    removed = _update_config(remove)
    for key in removed:
        logger.info("Claude project entry for %s removed", key)
    return removed


def _mutate_trust(changes: dict[str, bool | None]) -> list[str]:
    """Set (bool) or remove (``None``) the trust flag of each directory, atomically; return the changed ones.

    Preserves every other key. Idempotent: no write when nothing changes.
    """

    def mutate(data: dict) -> list[tuple[str, bool | None]]:
        changed = []
        for directory, value in changes.items():
            projects = data.get("projects")
            if value is None:
                # Clear: only act if the flag is actually present.
                entry = projects.get(directory) if isinstance(projects, dict) else None
                if not isinstance(entry, dict) or "hasTrustDialogAccepted" not in entry:
                    continue
                del entry["hasTrustDialogAccepted"]
            else:
                if not isinstance(projects, dict):
                    projects = data["projects"] = {}
                entry = projects.get(directory)
                if not isinstance(entry, dict):
                    entry = projects[directory] = {}
                if entry.get("hasTrustDialogAccepted") is value:
                    continue  # idempotent
                entry["hasTrustDialogAccepted"] = value
            changed.append((directory, value))
        return changed

    changed = _update_config(mutate)
    for directory, value in changed:
        logger.info("Claude trust for %s -> %s", directory, value)
    return [directory for directory, _ in changed]


def _update_config[T](mutate: Callable[[dict], list[T]]) -> list[T]:
    """Apply *mutate* to the config object and write it when it returns changes; return them.

    Read-modify-write (temp + ``os.replace``) under an advisory sidecar lock,
    re-reading the file *inside* the lock to minimize the lost-update window
    versus the Claude CLI. *mutate* edits the object in place and returns the
    list of its changes: an empty list writes nothing. Refuses to write
    (rather than clobber) a file it cannot parse as a JSON object.
    """
    path = _config_path()
    lock_path = path.with_name(path.name + ".twicc.lock")
    lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX)
        try:
            raw = path.read_bytes()
            data = orjson.loads(raw) if raw.strip() else {}
        except FileNotFoundError:
            data = {}
        except (orjson.JSONDecodeError, ValueError) as exc:
            logger.error("Refusing to write %s: not valid JSON (%s)", path, exc)
            return []
        if not isinstance(data, dict):
            logger.error("Refusing to write %s: top-level is not an object", path)
            return []

        changed = mutate(data)
        if not changed:
            return []

        tmp = path.with_name(f"{path.name}.twicc.tmp.{os.getpid()}")
        try:
            tmp.write_bytes(orjson.dumps(data, option=orjson.OPT_INDENT_2))
            os.replace(str(tmp), str(path))
        finally:
            tmp.unlink(missing_ok=True)
        return changed
    finally:
        fcntl.flock(lock_fd, fcntl.LOCK_UN)
        os.close(lock_fd)

"""
Centralized path resolution for TwiCC data directories.

All data (database, logs, config) lives in a single "data directory":
- Default: ~/.twicc/
- Override: TWICC_DATA_DIR environment variable

Structure:
    <data_dir>/
    ├── .env              # Infrastructure config (ports, password hash, etc.)
    ├── settings.json     # User preferences synced across devices
    ├── db/
    │   └── data.sqlite (+shm, +wal)
    ├── logs/
    │   ├── backend.log              # Backend application logs
    │   ├── frontend.log             # Frontend (Vite) process output
    │   └── sdk/
    │       ├── claude_code/
    │       │   └── {session_id}.jsonl   # Raw Claude Code SDK wire messages
    │       └── codex/
    │           └── {session_id}.jsonl   # Raw Codex SDK stream events + approvals
    └── search-index/
        └── (tantivy index files)

In development with worktrees, devctl.py sets TWICC_DATA_DIR to the
worktree root so each worktree gets its own DB, logs, and .env.

The ``.env`` of the data dir is the instance configuration: it is loaded into
``os.environ`` once per process by :func:`ensure_env_loaded` (a key defined
there wins over the inherited environment). The provider home keys
(:data:`PROVIDER_HOME_KEYS`) are read ONLY from that file; ``TWICC_DATA_DIR``
is read ONLY from the environment because it locates the file. The secret keys
(:data:`ENV_SECRET_KEYS`) are read ONLY from that file too, and never reach
``os.environ``: :func:`get_env_secret` serves them from memory. Design:
docs/plans/2026-09-02-provider-home-dirs-design.md. The ephemeral run marker
(:data:`EPHEMERAL_RUN_ENV`) is environment-only too: the
file must neither set it (every CLI command would be refused) nor clear it (the
CLI of an ephemeral run would escape its refusal).
"""

import hashlib
import os
import re
from pathlib import Path

from twicc.core.enums import Provider

# Environment variable name to override the data directory
TWICC_DATA_DIR_ENV = "TWICC_DATA_DIR"

# The marker of an ephemeral run (design 2026-12-06 §4.4, §6). TwiCC sets it on the
# agent process of every ephemeral run (Claude Code ``env`` option, Codex app-server
# ``env`` and shell environment policy), so every process the run starts inherits
# it, at any depth. ``twicc.cli.main`` refuses every command from a process that
# carries it (``ephemeral_caller_unsupported``). A run that clears the variable
# itself escapes the refusal: an accepted limitation. Defined here because every
# ``twicc`` process already loads this module.
EPHEMERAL_RUN_ENV = "TWICC_EPHEMERAL_RUN"
EPHEMERAL_RUN_VALUE = "1"

# Keys read ONLY from the inherited environment: a ``.env`` line for them is
# skipped with a warning. ``TWICC_DATA_DIR`` locates the file itself;
# ``TWICC_EPHEMERAL_RUN`` marks the processes of an ephemeral run.
ENV_ONLY_KEYS: tuple[str, ...] = (TWICC_DATA_DIR_ENV, EPHEMERAL_RUN_ENV)

# Default data directory (same pattern as the providers' ``~/.claude/`` / ``~/.codex/``)
DEFAULT_DATA_DIR = Path.home() / ".twicc"

# The provider home variables TwiCC honours — the providers' OFFICIAL names, no
# ``TWICC_`` alias, so the very same variable reaches the CLI, the SDK, a
# terminal user and any script unchanged. ``.env``-exclusive: an inherited value
# for a key the file does not define is dropped by :func:`ensure_env_loaded`.
# Resolution lives in :mod:`twicc.provider_homes`.
PROVIDER_HOME_KEYS: tuple[str, ...] = (
    "CLAUDE_CONFIG_DIR",
    "CLAUDE_SECURESTORAGE_CONFIG_DIR",
    "CODEX_HOME",
)

# The OpenRouter API key used by text-to-speech.
OPENROUTER_API_KEY_ENV = "TWICC_OPENROUTER_API_KEY"

# Secrets of the ``.env``: kept in memory by :func:`ensure_env_loaded` and read
# through :func:`get_env_secret`, never written to ``os.environ``, so no process
# TwiCC launches (terminal, provider CLI, agent tool) can inherit them. An
# inherited value is dropped: a secret comes only from the ``.env``.
ENV_SECRET_KEYS: tuple[str, ...] = (OPENROUTER_API_KEY_ENV,)

_ENV_LOADED = False
_ENV_WARNINGS: list[str] = []
# What the first :func:`ensure_env_loaded` replaced: key -> inherited value
# (None = the key was absent). Lets the test harness undo the load.
_ENV_LOAD_UNDO: dict[str, str | None] = {}
# The non-empty ``.env`` values of :data:`ENV_SECRET_KEYS`: key -> value.
_ENV_SECRETS: dict[str, str] = {}

# Data dirs this process must never resolve. Always empty in production: the
# test settings fill it with the developer's real data dirs, so a test that
# escapes the isolated one fails instead of writing into a live instance.
_FORBIDDEN_DATA_DIRS: tuple[Path, ...] = ()


def get_data_dir() -> Path:
    """Return the resolved data directory.

    Priority:
    1. TWICC_DATA_DIR environment variable (if set and non-empty)
    2. ~/.twicc/ (default)
    """
    env_value = os.environ.get(TWICC_DATA_DIR_ENV, "").strip()
    data_dir = Path(env_value).resolve() if env_value else DEFAULT_DATA_DIR
    if _FORBIDDEN_DATA_DIRS:
        _refuse_forbidden_data_dir(data_dir)
    return data_dir


def _refuse_forbidden_data_dir(data_dir: Path) -> None:
    """Raise when ``data_dir`` is, or lies inside, one of :data:`_FORBIDDEN_DATA_DIRS`."""
    resolved = data_dir.resolve()
    for forbidden in _FORBIDDEN_DATA_DIRS:
        if resolved.is_relative_to(forbidden):
            raise RuntimeError(
                f"Data dir {resolved} is forbidden in this process (inside {forbidden}): "
                "tests must only use the isolated data dir set by twicc.settings_test"
            )


def _forbid_data_dirs(*data_dirs: Path) -> None:
    """Tests only: make :func:`get_data_dir` raise for these dirs and everything below them."""
    global _FORBIDDEN_DATA_DIRS
    _FORBIDDEN_DATA_DIRS = tuple(dict.fromkeys(path.resolve() for path in data_dirs))


def ensure_env_loaded() -> None:
    """Load ``<data_dir>/.env`` into ``os.environ`` once per process.

    Keys defined in the file win (the equivalent of ``load_dotenv(override=True)``),
    except the environment-only keys (:data:`ENV_ONLY_KEYS`), skipped with a
    warning: ``TWICC_DATA_DIR`` locates the file (honouring it from the file would
    move every later :func:`get_data_dir` away from the directory the
    configuration came from), and ``TWICC_EPHEMERAL_RUN`` marks an ephemeral run
    (the file must neither set nor clear it).

    The provider home keys (:data:`PROVIDER_HOME_KEYS`) are ``.env``-exclusive:
    an inherited value for a key the file does not define — or defines without
    a value, a bare ``KEY`` line — is dropped, with a warning. Every process TwiCC
    launches inherits the backend's whole environment, so without this rule a
    worktree started from an agent session of another instance would silently
    write into that instance's provider homes. ``KEY=`` (empty) counts as defined.

    The secret keys (:data:`ENV_SECRET_KEYS`) never go to ``os.environ``: a
    non-empty value from the file is kept in memory for :func:`get_env_secret`,
    and an inherited value is dropped, with a warning that never shows it. Every
    TwiCC process loads its ``.env`` through this function, so a secret is never
    inheritable.

    Idempotent: only the first call loads; later calls are no-ops, so values a
    test harness sets afterwards are neither overridden nor dropped. Warnings
    are kept for :func:`get_env_load_warnings`.
    """
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    from dotenv import dotenv_values

    env_path = get_env_path()
    values = dict(dotenv_values(env_path)) if env_path.is_file() else {}
    for key in ENV_ONLY_KEYS:
        if key in values:
            _ENV_WARNINGS.append(f"Ignoring {key} in {env_path}: environment-only")
            del values[key]
    for key, value in values.items():
        if key in ENV_SECRET_KEYS:
            if value:  # empty and bare ``KEY`` lines read as absent
                _ENV_SECRETS[key] = value
        elif value is not None:  # bare ``KEY`` lines carry None
            _ENV_LOAD_UNDO.setdefault(key, os.environ.get(key))
            os.environ[key] = value
    for key in ENV_SECRET_KEYS:
        if key in os.environ:
            _ENV_WARNINGS.append(f"Ignoring inherited {key}: not read from the environment")
            _ENV_LOAD_UNDO.setdefault(key, os.environ[key])
            del os.environ[key]
    for key in PROVIDER_HOME_KEYS:
        if values.get(key) is None and key in os.environ:
            _ENV_WARNINGS.append(
                f"Ignoring inherited {key}={os.environ[key]!r}: not set in {env_path}"
            )
            _ENV_LOAD_UNDO.setdefault(key, os.environ[key])
            del os.environ[key]
    _ENV_LOADED = True


def get_env_secret(key: str) -> str | None:
    """The ``.env`` value of a secret key (:data:`ENV_SECRET_KEYS`); None when absent or empty."""
    return _ENV_SECRETS.get(key)  # only non-empty values are stored


def get_env_load_warnings() -> list[str]:
    """Warnings produced by the first :func:`ensure_env_loaded`; callers print or log them."""
    return list(_ENV_WARNINGS)


def _reset_env_loader() -> None:
    """Tests only: forget the load so :func:`ensure_env_loaded` runs again."""
    global _ENV_LOADED
    _ENV_LOADED = False
    _ENV_WARNINGS.clear()
    _ENV_LOAD_UNDO.clear()
    _ENV_SECRETS.clear()


def _undo_env_load() -> None:
    """Tests only: give ``os.environ`` back the values the ``.env`` load replaced.

    The in-memory secrets are forgotten too. The loader stays marked as done, so
    a later :func:`ensure_env_loaded` does not load the file again: the process
    behaves as if its ``.env`` were empty.
    """
    global _ENV_LOADED
    for key, inherited in _ENV_LOAD_UNDO.items():
        if inherited is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = inherited
    _ENV_LOAD_UNDO.clear()
    _ENV_SECRETS.clear()
    _ENV_LOADED = True


def tmux_socket_suffix() -> str:
    """Per-data-dir suffix for the tmux socket names (``""`` on the default data dir).

    tmux sockets are per user, so without this every instance (main + each
    worktree) would share the same ``twicc`` / ``twicc-hybrid`` servers and the
    same session names — a worktree's global terminal would attach to main's
    shell, and boot adoption would kill the other instance's hybrid CLIs. A
    non-default data dir gets ``-<sha256(str(data_dir))[:8]>``; ``~/.twicc`` keeps
    the bare names so the production instance keeps its existing sessions.

    Both sides are resolved: :func:`get_data_dir` returns :data:`DEFAULT_DATA_DIR`
    unresolved when ``TWICC_DATA_DIR`` is unset, and a symlinked home would
    otherwise make the production instance lose its socket name. ``devctl.py``
    mirrors this function standalone (same hash input, same comparison).
    """
    data_dir = get_data_dir().resolve()
    if data_dir == DEFAULT_DATA_DIR.resolve():
        return ""
    return "-" + hashlib.sha256(str(data_dir).encode()).hexdigest()[:8]


def get_db_dir() -> Path:
    """Return the database directory (<data_dir>/db/)."""
    return get_data_dir() / "db"


def get_db_path() -> Path:
    """Return the database file path (<data_dir>/db/data.sqlite)."""
    return get_db_dir() / "data.sqlite"


# Verdict of the launch-time first-run probe below. ``None`` = never probed,
# which is every process that does not go through the server startup path
# (a CLI one-liner, a test, the background compute worker).
_first_run: bool | None = None


def probe_first_run() -> bool:
    """Record whether this data dir had no database yet, and return the verdict.

    MUST be called before anything can create ``db/data.sqlite`` — i.e. before
    the startup ``migrate`` — since Django creates the file on its first
    connection. Idempotent: later calls return the first verdict, so a
    hot-restart inside the same process keeps the launch-time answer.

    The absence of the database is the only reliable "first install ever"
    signal. ``settings.json`` is not: it is missing on an old install whose
    user never changed a setting, and it can be created before the first
    client connects (``TWICC_AUTO_ENABLE_PROVIDERS``, a model retirement).
    See :func:`twicc.asgi._resolve_changelog_versions`.
    """
    global _first_run
    if _first_run is None:
        _first_run = not get_db_path().exists()
    return _first_run


def is_first_run() -> bool:
    """Return whether this process started on a data dir with no database.

    False when the probe never ran: such a caller cannot tell, and treating an
    unknown state as a first install would silently suppress what existing
    installs are meant to see.
    """
    return bool(_first_run)


def get_logs_dir() -> Path:
    """Return the logs directory (<data_dir>/logs/)."""
    return get_data_dir() / "logs"


def get_sdk_logs_dir(provider: str | None = None) -> Path:
    """Return the SDK logs directory.

    Without ``provider``, returns the parent ``<data_dir>/logs/sdk/``
    (used by ``ensure_data_dirs`` and any cross-provider tooling).
    With a provider value (e.g. ``Provider.CLAUDE_CODE.value`` /
    ``Provider.CODEX.value``), returns the per-provider subdirectory
    where each provider's logger writes ``{session_id}.jsonl``.

    A string is taken (rather than the ``Provider`` enum) to keep
    ``paths.py`` free of any ``twicc.core`` import — this module is
    intentionally low-level and gets imported from many places.
    """
    base = get_logs_dir() / "sdk"
    if provider is None:
        return base
    return base / provider


def get_backend_log_path() -> Path:
    """Return the backend log file path (<data_dir>/logs/backend.log)."""
    return get_logs_dir() / "backend.log"


def get_frontend_log_path() -> Path:
    """Return the frontend log file path (<data_dir>/logs/frontend.log)."""
    return get_logs_dir() / "frontend.log"


def get_env_path() -> Path:
    """Return the .env file path (<data_dir>/.env)."""
    return get_data_dir() / ".env"


def get_api_tokens_path() -> Path:
    """Path to the RPC API token store (``<data_dir>/api-tokens.json``)."""
    return get_data_dir() / "api-tokens.json"


def get_secret_key_path() -> Path:
    """Per-install Django SECRET_KEY file (chmod 600).

    Generated once by :func:`twicc.secret_key.load_or_create_secret_key`;
    also the root secret behind derived signatures (MCP session tokens).
    """
    return get_data_dir() / "secret-key"


def get_synced_settings_path() -> Path:
    """Return the synced settings file path (<data_dir>/settings.json)."""
    return get_data_dir() / "settings.json"


def get_search_dir() -> Path:
    """Return the search index directory (<data_dir>/search-index/)."""
    return get_data_dir() / "search-index"


def get_terminal_config_path() -> Path:
    return get_data_dir() / "terminal-config.json"


def get_message_snippets_config_path() -> Path:
    return get_data_dir() / "message-snippets.json"


def get_tts_config_path() -> Path:
    """Path to the text-to-speech configs file (``<data_dir>/tts.json``)."""
    return get_data_dir() / "tts.json"


def get_workspaces_path() -> Path:
    """Path to the workspaces definition file."""
    return get_data_dir() / "workspaces.json"


def get_layouts_path() -> Path:
    """Path to the named dockable-layouts catalog file."""
    return get_data_dir() / "layouts.json"


def get_homes_path() -> Path:
    """Path to the home-pages configuration file (custom homes, default, hidden, order)."""
    return get_data_dir() / "homes.json"


def get_drop_requests_dir() -> Path:
    """Directory holding ``<request_uuid>.json`` drop-files written by the CLI
    and picked up by :class:`twicc.drop_requests_watcher.DropRequestsWatcher`.
    """
    return get_data_dir() / "drop-requests"


def get_artifacts_dir() -> Path:
    """Return the artifacts root directory (``<data_dir>/artifacts/``).

    Session-scoped artifacts (typically screenshots saved by agents) live
    under ``<data_dir>/artifacts/<session_id>/<artifact_file_name>``.
    """
    return get_data_dir() / "artifacts"


def get_session_artifacts_dir(session_id: str) -> Path:
    """Return the artifact directory for a given session (path only).

    The directory itself is pre-created (``mkdir -p``) at agent start/resume by
    ``twicc.agent.work_dirs.resolve_and_create_work_dirs`` so the
    agent can write into it prompt-free; this helper only computes the path.
    """
    return get_artifacts_dir() / session_id


def get_shares_dir() -> Path:
    """Root of per-share artifact snapshots (``<data_dir>/shares/``)."""
    return get_data_dir() / "shares"


def get_share_snapshot_dir(share_id: str) -> Path:
    """Snapshot copy dir for one artifact share (``<data_dir>/shares/<share_id>/``).
    Path only — the service creates/removes it."""
    return get_shares_dir() / share_id


def get_uploads_dir() -> Path:
    """Staging area of the browser file uploads (``<data_dir>/uploads/``).

    Holds ``<id>.part`` (bytes received so far) and ``<id>.json`` (metadata)
    per upload. Path only — ``twicc.uploads.store`` creates it (mode ``0o700``)
    before its first use. See docs/plans/2026-09-28-file-upload-design.md.
    """
    return get_data_dir() / "uploads"


def get_composer_attachments_dir() -> Path:
    """Staging area of the composer attachments (``<data_dir>/composer-attachments/``).

    Layout: ``<bucket>/<attachment_id>/{file/<filename>, ready.json, committed.json,
    promoted.json}`` plus ``<bucket>/.released/<attachment_id>`` tombstones. Path only —
    ``twicc.core.services.attachments.staging`` creates what it needs.
    See docs/plans/2026-10-03-composer-attachments-any-file-design.md.
    """
    return get_data_dir() / "composer-attachments"


def get_project_icons_dir() -> Path:
    """Return the project-icons root directory (``<data_dir>/project-icons/``).

    Holds copied+normalized project icon images, keyed by an opaque hash
    bucket (``repo-<hash>`` for a git repository's shared icon, ``proj-<hash>``
    for a per-project override). Each bucket carries the image file(s) plus,
    for repo buckets, a ``manifest.json`` recording the icon lifecycle
    (auto/manual/cleared). See docs/archives/plans/2026-07-17-project-icons-design.md.
    Populated on demand by ``twicc.project_icons``; not pre-created here.
    """
    return get_data_dir() / "project-icons"


def get_backups_dir() -> Path:
    """Return the data dir root files backups directory (``<data_dir>/backups/``).

    One folder per backed-up file, one file per version; see ``twicc.data_backups``.
    Created on demand; not pre-created here.
    """
    return get_data_dir() / "backups"


def get_scratch_dir() -> Path:
    """Return the scratch root directory (``<data_dir>/scratch/``).

    Scratch holds throwaway working files. A session's own scratch lives
    under ``<data_dir>/scratch/<session_id>/``; an orchestration tree may
    instead share one folder, passed to its members via the ``scratch_dir``
    annotation.
    """
    return get_data_dir() / "scratch"


def get_session_scratch_dir(session_id: str) -> Path:
    """Return the per-session scratch directory (path only).

    The directory itself is pre-created (``mkdir -p``) at agent start/resume by
    ``twicc.agent.work_dirs.resolve_and_create_work_dirs`` so the
    agent can write into it prompt-free; this helper only computes the path.
    """
    return get_scratch_dir() / session_id


def get_projectless_root() -> Path:
    """Return the projectless root (``<data_dir>/projectless/``), path only.

    Each direct child is the session folder of projectless sessions. TwiCC
    deletes only the temporary children listed in ``projectless-temporary.json``;
    see ``temporary_folder_cleanup``. Membership rule: ``twicc.projectless``.
    """
    return get_data_dir() / "projectless"


def get_hybrid_dir() -> Path:
    """Return the hybrid CLI mode root (``<data_dir>/hybrid/``), one folder per session."""
    return get_data_dir() / "hybrid"


def get_session_hybrid_dir(session_id: str) -> Path:
    """Per-session runtime files for hybrid CLI mode (addendum file, attachments).

    The whole directory is passed to the CLI via ``--add-dir`` so attachment
    reads never trigger permission prompts.
    """
    path = get_hybrid_dir() / session_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_hybrid_hooks_dir() -> Path:
    """Watched drop directory for hybrid CLI hook event files.

    Hook commands injected at hybrid launch drop one
    ``<session_id>__<event>__<nonce>.json`` file per event here; the hybrid
    hooks watcher consumes and deletes them. File-based on purpose: hook
    commands must reach TwiCC without HTTP, so the channel works with the
    password enabled and exposes no URL/secret.
    """
    path = get_data_dir() / "hybrid-hooks"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_seen_tips_path() -> Path:
    """Path to the synced seen-tips state file."""
    return get_data_dir() / "seen-tips.json"


def get_providers_status_path() -> Path:
    """Path to the persisted per-provider upstream status file (incidents + acknowledgments)."""
    return get_data_dir() / "providers-status.json"


def get_projectless_temporary_path() -> Path:
    """Path to the list of temporary projectless folders (folders TwiCC may delete).

    Not in the data dir backups (``data_backups.COVERED_FILENAMES``).
    """
    return get_data_dir() / "projectless-temporary.json"


def get_tips_assets_dir() -> Path:
    """Directory holding tip .md files and their image assets.

    In dev (``settings.DEV_MODE``), this points to ``frontend/public/tips/``
    in the repo so Vite is the source of truth for live editing.

    In an installed wheel, the tips folder is bundled inside
    ``FRONTEND_DIST_DIR / "tips"`` by ``hatch_build.py`` (which copies the
    whole ``frontend/public/`` tree).
    """
    from django.conf import settings
    if settings.DEV_MODE:
        return settings.PACKAGE_DIR.parent.parent / "frontend" / "public" / "tips"
    return settings.FRONTEND_DIST_DIR / "tips"


def get_seen_help_path() -> Path:
    """Path to the synced seen-help state file."""
    return get_data_dir() / "seen-help.json"


def get_help_assets_dir() -> Path:
    """Directory holding help .md files and their image assets.

    Mirrors :func:`get_tips_assets_dir`: in dev this points to
    ``frontend/public/help/`` in the repo; in an installed wheel the help
    folder is bundled inside ``FRONTEND_DIST_DIR / "help"`` by
    ``hatch_build.py`` (which copies the whole ``frontend/public/`` tree).
    """
    from django.conf import settings
    if settings.DEV_MODE:
        return settings.PACKAGE_DIR.parent.parent / "frontend" / "public" / "help"
    return settings.FRONTEND_DIST_DIR / "help"


def path_to_project_id(path: str) -> str:
    """Convert a filesystem path to a TwiCC project ID.

    A project in TwiCC is a working directory; its ID is derived from the
    directory path by replacing every non-alphanumeric character with a
    dash. The convention is inherited from Claude Code (which names its
    own subfolders of ``<claude home>/projects/`` the same way), but TwiCC
    reuses it as the cross-provider project key — multiple providers can
    run inside the same project, sharing the same ID.

    Pure function: the caller is responsible for resolving and
    normalizing the path beforehand (e.g. via ``os.path.realpath``) if a
    canonical ID is required.
    """
    return re.sub(r'[^a-zA-Z0-9]', '-', path)


CLAUDE_FOLDER_NAME_MAX = 200


def claude_folder_stem(cwd: str) -> str:
    """Replace each non-ASCII-alphanumeric UTF-16 unit with one dash."""
    return "".join(
        ch if ch.isascii() and ch.isalnum() else "-" * (2 if ord(ch) > 0xFFFF else 1)
        for ch in cwd
    )


def claude_transcript_folder(file_path: str) -> str:
    """Return the transcript folder of a provider-relative Claude Code path.

    It is the first part of ``Session.file_path``: the directory under
    ``<claude home>/projects/`` that holds the transcript. It equals the
    project id of an ordinary session, never that of a projectless one.
    """
    return file_path.split(os.sep, 1)[0]


def project_id_for_move(provider: Provider, directory: str) -> str:
    """Return the provider's exact project ID for a canonical directory."""
    if provider == Provider.CODEX:
        return path_to_project_id(directory)
    if provider != Provider.CLAUDE_CODE:
        raise ValueError(f"Unknown provider: {provider}")

    stem = claude_folder_stem(directory)
    if len(stem) <= CLAUDE_FOLDER_NAME_MAX:
        return stem

    # Claude hashes the original JavaScript string with signed 32-bit arithmetic.
    units = directory.encode("utf-16-le", errors="surrogatepass")
    hash_value = 0
    for low, high in zip(units[::2], units[1::2], strict=True):
        hash_value = (31 * hash_value + (low | high << 8)) & 0xFFFFFFFF
    if hash_value >= 0x80000000:
        hash_value -= 0x100000000

    value = abs(hash_value)
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    suffix = [digits[value % 36]]
    while value >= 36:
        value //= 36
        suffix.append(digits[value % 36])
    return stem[:CLAUDE_FOLDER_NAME_MAX] + "-" + "".join(reversed(suffix))


def cwd_encodes_to_project(cwd: str, project_id: str) -> bool:
    """Match a cwd against a TwiCC project ID or a Claude Code folder name."""
    if path_to_project_id(cwd) == project_id:
        return True
    stem = claude_folder_stem(cwd)
    if len(stem) <= CLAUDE_FOLDER_NAME_MAX:
        return stem == project_id
    # Claude Code appends a hash to the truncated stem. Treat the hash as opaque.
    prefix = stem[:CLAUDE_FOLDER_NAME_MAX] + "-"
    return project_id.startswith(prefix) and len(project_id) > len(prefix)


def select_project_directory(project_id: str | None, stated_cwd: str | None, first_cwd: str | None) -> str | None:
    """Prefer the stated directory when multiple transcript paths encode to this project."""
    for directory in (stated_cwd, first_cwd):
        if project_id and directory and cwd_encodes_to_project(directory, project_id):
            return directory
    return None


def _migrate_legacy_data_files() -> None:
    """Rename legacy data files left over from older TwiCC versions.

    The agent settings presets file used to live at
    ``<data_dir>/claude-settings-presets.json`` (no provider prefix). The
    cross-provider naming scheme is now ``<data_dir>/<provider>-settings-presets.json``,
    owned by ``BaseProviderHelpers.get_settings_presets_path``. This
    migration is Claude Code-specific by design: it predates the
    multi-provider split and only ever targeted the Claude Code file.
    """
    legacy_presets = get_data_dir() / "claude-settings-presets.json"
    new_presets = get_data_dir() / "claude_code-settings-presets.json"
    if legacy_presets.exists() and not new_presets.exists():
        legacy_presets.rename(new_presets)


def ensure_data_dirs() -> None:
    """Create the data directory structure if it doesn't exist."""
    get_db_dir().mkdir(parents=True, exist_ok=True)
    get_sdk_logs_dir().mkdir(parents=True, exist_ok=True)
    get_search_dir().mkdir(parents=True, exist_ok=True)
    _migrate_legacy_data_files()

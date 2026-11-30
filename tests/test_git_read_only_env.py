"""Read-only git commands run without optional locks (``GIT_OPTIONAL_LOCKS=0``).

The Git panel runs ``git status`` every few seconds while an agent works. Without
the variable, git may take ``.git/index.lock`` to write back its refreshed stat
cache, and the agent's own ``git add``/``git commit`` then fails with
``index.lock: File exists``.
"""

from __future__ import annotations

import ast
import io
import os
import subprocess
from contextlib import suppress
from pathlib import Path

import pytest

from twicc import file_tree, git

SOURCES = {
    "git": Path(git.__file__),
    "file_tree": Path(file_tree.__file__),
}

# The only functions allowed to start git without the read-only environment:
# each one writes (index, working tree or worktree admin files), so it takes
# the index lock anyway.
WRITING_FUNCTIONS = {
    "git": {"create_worktree", "git_stage", "git_unstage", "git_discard"},
    "file_tree": set(),
}


class _Recorder:
    """Stand-in for ``subprocess.run``/``Popen`` that records each git call."""

    def __init__(self):
        self.calls: list[tuple[list[str], dict]] = []

    def run(self, args, **kwargs):
        self.calls.append((list(args), kwargs))
        empty = "" if kwargs.get("text") else b""
        return subprocess.CompletedProcess(args, 0, stdout=empty, stderr=empty)

    def popen(self, args, **kwargs):
        self.calls.append((list(args), kwargs))

        class _Proc:
            pid = 0
            stdout = io.BytesIO(b"")

        return _Proc()


@pytest.fixture
def recorder(monkeypatch):
    rec = _Recorder()
    monkeypatch.setattr(git.subprocess, "run", rec.run)
    monkeypatch.setattr(git.subprocess, "Popen", rec.popen)
    return rec


def _assert_read_only_env(call):
    args, kwargs = call
    env = kwargs.get("env")
    assert env is not None, f"{args} runs with the inherited environment, without GIT_OPTIONAL_LOCKS=0"
    assert env.get("GIT_OPTIONAL_LOCKS") == "0", args
    # The inherited environment is kept: git must still find PATH, HOME, config.
    for key, value in os.environ.items():
        if key != "GIT_OPTIONAL_LOCKS":
            assert env.get(key) == value, f"{args} lost {key}"


def test_read_only_env_inherits_the_current_environment(monkeypatch):
    monkeypatch.delenv("GIT_OPTIONAL_LOCKS", raising=False)
    monkeypatch.setenv("TWICC_TEST_MARKER", "seen-at-call-time")
    env = git.read_only_git_env()
    assert env["GIT_OPTIONAL_LOCKS"] == "0"
    assert env["TWICC_TEST_MARKER"] == "seen-at-call-time"
    assert env["PATH"] == os.environ["PATH"]
    # A copy: the backend's own environment is not changed.
    assert "GIT_OPTIONAL_LOCKS" not in os.environ


READ_ONLY_CALLS = {
    "rev-parse --abbrev-ref": lambda: git.get_current_branch("/repo"),
    "for-each-ref": lambda: git.get_branches("/repo"),
    "log -1": lambda: git.get_commit_timestamp("/repo", "HEAD"),
    "worktree list": lambda: git.list_worktrees("/repo"),
    "rev-parse --short": lambda: git._get_head_hash("/repo"),
    "show --no-patch": lambda: git.get_commit_detail("/repo", "abc1234"),
    "status": lambda: git._parse_index_files("/repo"),
    "diff HEAD": lambda: git._get_diff_vs_head("/repo"),
    "diff-tree --numstat": lambda: git._get_commit_numstat("/repo", "abc1234"),
    "diff-tree --name-status": lambda: git._parse_commit_files("/repo", "abc1234"),
    "git-index-files": lambda: git.get_index_files("/repo", with_diff_tokens=True),
    "git-log": lambda: git.get_git_log("/repo"),
    "show <ref>:<path>": lambda: git._git_show("/repo", "HEAD:a.txt"),
    "git-index-file-diff": lambda: git.get_index_file_diff("/repo", "a.txt"),
    "cat-file --batch-check": lambda: git.blob_exists_at_ref("/repo", "HEAD", "a.txt"),
    "ls-files --error-unmatch": lambda: git.is_tracked("/repo", "a.txt"),
    "cat-file blob (stream)": lambda: git.stream_blob_at_ref("/repo", "HEAD", "a.txt"),
    "diff (stream)": lambda: git.stream_index_patch("/repo", "a.txt"),
    "show (stream)": lambda: git.stream_commit_patch("/repo", "abc1234", "a.txt"),
}


@pytest.mark.parametrize("name", sorted(READ_ONLY_CALLS))
def test_every_read_only_git_command_disables_optional_locks(recorder, name):
    with suppress(git.GitError):
        READ_ONLY_CALLS[name]()
    git_calls = [call for call in recorder.calls if call[0][:1] == ["git"]]
    assert git_calls, f"{name} ran no git command"
    for call in git_calls:
        _assert_read_only_env(call)


def test_git_log_endpoint_commands_all_disable_optional_locks(recorder, monkeypatch):
    # get_git_log stops after an empty log: feed one entry so every follow-up
    # command (HEAD hash, index files, branches) runs too.
    line = git._FIELD_SEP.join(["abc1234", "", "", "subject", "date", "", "", "", ""])

    def run(args, **kwargs):
        recorder.calls.append((list(args), kwargs))
        stdout = line if "log" in args else ""
        return subprocess.CompletedProcess(args, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(git.subprocess, "run", run)
    git.get_git_log("/repo")
    subcommands = {call[0][3] for call in recorder.calls}
    assert {"log", "rev-parse", "status", "for-each-ref"} <= subcommands
    for call in recorder.calls:
        _assert_read_only_env(call)


def test_file_tree_git_commands_disable_optional_locks(tmp_path, monkeypatch):
    calls = []
    real_run = subprocess.run

    def run(args, **kwargs):
        calls.append((list(args), kwargs))
        return real_run(args, **kwargs)

    monkeypatch.setattr(file_tree.subprocess, "run", run)
    real_run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "a.txt").write_text("a\n")
    file_tree.get_directory_tree(str(tmp_path))
    file_tree.search_files(str(tmp_path), "a")
    git_calls = [call for call in calls if call[0][:1] == ["git"]]
    assert {tuple(call[0][1:2]) for call in git_calls} == {("rev-parse",), ("check-ignore",), ("ls-files",)}
    for call in git_calls:
        _assert_read_only_env(call)


def _is_read_only_env_call(node: ast.expr) -> bool:
    """``read_only_git_env()`` (or ``git.read_only_git_env()``), not any other env."""
    if not isinstance(node, ast.Call) or node.args or node.keywords:
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
    return name == "read_only_git_env"


@pytest.mark.parametrize("module", sorted(SOURCES))
def test_no_git_subprocess_outside_writers_skips_the_read_only_env(module):
    """Guard for new code: a subprocess call outside the known writers passes ``env=read_only_git_env()``."""
    tree = ast.parse(SOURCES[module].read_text())
    offenders = []
    writers_seen = set()

    def visit(node, function_name):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function_name
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and isinstance(child.func.value, ast.Name)
                and child.func.value.id == "subprocess"
                and child.func.attr in ("run", "Popen", "check_output", "check_call", "call")
            ):
                if name in WRITING_FUNCTIONS[module]:
                    writers_seen.add(name)
                elif not any(keyword.arg == "env" and _is_read_only_env_call(keyword.value) for keyword in child.keywords):
                    offenders.append(f"{name} (line {child.lineno})")
            visit(child, name)

    visit(tree, None)
    assert offenders == []
    # The allow-list must not keep names that no longer run git.
    assert writers_seen == WRITING_FUNCTIONS[module]


def _git(repo: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=10, env=env,
    )


@pytest.fixture
def stale_index_repo(tmp_path, monkeypatch):
    """A repo whose index stat cache is stale: ``git status`` wants to rewrite it."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("GIT_OPTIONAL_LOCKS", raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    tracked = repo / "a.txt"
    tracked.write_text("a\n")
    _git(repo, "add", "a.txt")
    _git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-qm", "initial")
    # Same content, other mtime: the cached stat no longer matches, so status
    # re-hashes the file and wants to store the refreshed entry in the index.
    os.utime(tracked, (1_600_000_000, 1_600_000_000))
    return repo


def _index_identity(repo: Path) -> tuple[int, int]:
    st = (repo / ".git" / "index").stat()
    return st.st_ino, st.st_mtime_ns


def test_panel_status_does_not_rewrite_the_index(stale_index_repo):
    before = _index_identity(stale_index_repo)
    assert git._parse_index_files(str(stale_index_repo)) is None
    assert git.get_index_files(str(stale_index_repo), with_diff_tokens=True) is None
    assert _index_identity(stale_index_repo) == before
    assert not (stale_index_repo / ".git" / "index.lock").exists()


def test_control_plain_status_rewrites_the_index(stale_index_repo):
    """Proves the fixture is meaningful: without the variable, status writes the index."""
    before = _index_identity(stale_index_repo)
    _git(stale_index_repo, "status", "--porcelain", "-uall")
    assert _index_identity(stale_index_repo) != before

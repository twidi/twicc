"""Git panel on a repository whose current branch has no commit yet.

``git init`` then some work, before the first commit: ``HEAD`` names a branch
that does not exist yet. The panel must still show the uncommitted changes,
their line counts and diffs, and let the user stage and unstage them, as in a
repository with commits.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path

import pytest

from twicc import git


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=10,
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """Unborn ``main``: ``staged.txt`` staged then edited, ``new.txt`` untracked."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Files written by a test are fresh: move the clock past the racy margin.
    monkeypatch.setattr(git, "_now_ns", lambda: time.time_ns() + 3600 * 10**9)
    directory = tmp_path / "repo"
    directory.mkdir()
    _git(directory, "init", "-q", "-b", "main")
    (directory / "staged.txt").write_text("one\n")
    _git(directory, "add", "staged.txt")
    (directory / "staged.txt").write_text("one\ntwo\n")
    (directory / "new.txt").write_text("new\n")
    return directory


def _tree_files(node: dict) -> dict[str, dict]:
    if node.get("type") == "file":
        return {node["name"]: node}
    files = {}
    for child in node.get("children") or []:
        files.update(_tree_files(child))
    return files


def test_current_branch_is_the_unborn_branch(repo):
    assert git.get_current_branch(str(repo)) == "main"


@pytest.mark.parametrize("branch", [None, "main"])
def test_git_log_lists_the_uncommitted_changes(repo, branch):
    result = git.get_git_log(str(repo), branch=branch)
    assert result["entries"] == []
    assert result["has_more"] is False
    assert result["head_commit_hash"] is None
    assert result["branches"] == ["main"]
    assert result["index_files"]["stats"]["added"] == 2
    assert set(_tree_files(result["index_files"]["tree"])) == {"staged.txt", "new.txt"}


def test_git_log_on_an_unknown_branch_still_fails(repo):
    with pytest.raises(git.GitError):
        git.get_git_log(str(repo), branch="nope")


def test_staged_file_gets_line_counts_and_a_diff_token(repo):
    result = git.get_index_files(str(repo), with_diff_tokens=True)
    staged = _tree_files(result["tree"])["staged.txt"]
    assert (staged["additions"], staged["deletions"]) == (2, 0)
    assert "staged.txt" in result["diff_tokens"]


def test_index_diff_of_a_staged_file_has_no_original(repo):
    diff = git.get_index_file_diff(str(repo), "staged.txt")
    assert diff["original"] is None
    assert diff["modified"] == "one\ntwo\n"


def test_patch_of_a_staged_file_is_against_nothing(repo):
    stream = git.stream_index_patch(str(repo), "staged.txt")
    try:
        patch = stream.read().decode()
        stream.finish()
    finally:
        stream.close()
    assert "new file mode" in patch
    assert "+one\n+two\n" in patch


def test_unstage_makes_the_file_untracked(repo):
    git.git_unstage(str(repo), "staged.txt")
    assert _git(repo, "status", "--porcelain", "--", "staged.txt") == "?? staged.txt\n"

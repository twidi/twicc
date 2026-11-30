"""Per-file change tokens in the ``git-index-files`` payload.

The Git panel re-fetches the open file's diff only when its token changes. The
diff (``get_index_file_diff``) shows ``HEAD:<path>`` against the file on disk,
so the token must change whenever either side changes, even when the line
counts stay the same. It must stay the same when nothing changed, otherwise
the panel re-fetches for nothing.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import orjson
import pytest
from django.test import AsyncRequestFactory

from twicc import git, views

COMMIT = ["-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", "commit", "-q"]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, timeout=10,
    ).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # Files written by a test are fresh: move the clock past the racy margin
    # so they get a token. The racy tests below set their own clock.
    monkeypatch.setattr(git, "_now_ns", lambda: time.time_ns() + 3600 * 10**9)
    directory = tmp_path / "repo"
    directory.mkdir()
    _git(directory, "init", "-q", "-b", "main")
    (directory / "a.txt").write_text("one\ntwo\n")
    (directory / "old.txt").write_text("moved\n")
    (directory / "gone.txt").write_text("gone\n")
    _git(directory, "add", ".")
    _git(directory, *COMMIT, "-m", "initial")
    return directory


def _tokens(repo: Path) -> dict[str, str]:
    result = git.get_index_files(str(repo), with_diff_tokens=True)
    return result["diff_tokens"] if result else {}


def _head_blob(repo: Path, path: str) -> str:
    return _git(repo, "rev-parse", f"HEAD:{path}").strip()


def test_tokens_are_absent_unless_requested(repo):
    (repo / "a.txt").write_text("one\nTWO\n")
    assert "diff_tokens" not in git.get_index_files(str(repo))
    # git-log embeds the index files: its payload does not change either.
    assert "diff_tokens" not in git.get_git_log(str(repo))["index_files"]


def test_token_holds_statuses_head_blob_and_disk_identity(repo):
    (repo / "a.txt").write_text("one\nTWO\n")
    token = _tokens(repo)["a.txt"]
    st = (repo / "a.txt").stat()
    assert token == f"-|modified|{_head_blob(repo, 'a.txt')}|{st.st_ino}:{st.st_size}:{st.st_mtime_ns}:{st.st_ctime_ns}"


def test_token_is_stable_when_nothing_changes(repo):
    (repo / "a.txt").write_text("one\nTWO\n")
    (repo / "new.txt").write_text("new\n")
    assert _tokens(repo) == _tokens(repo)


def test_same_size_same_mtime_same_numstat_edit_changes_the_token(repo):
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    before = _tokens(repo)["a.txt"]
    st = path.stat()
    numstat_before = git._get_diff_vs_head(str(repo)).numstat["a.txt"]
    path.write_text("one\nTOO\n")  # +1/-1 again, same size
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))  # like `cp -p` / `touch -r`
    assert path.stat().st_size == st.st_size
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    assert git._get_diff_vs_head(str(repo)).numstat["a.txt"] == numstat_before
    assert _tokens(repo)["a.txt"] != before


def test_replace_by_rename_changes_the_token(repo):
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    before = _tokens(repo)["a.txt"]
    temp = repo / "a.txt.tmp"
    temp.write_text("one\nTWO\n")
    os.replace(temp, path)
    assert _tokens(repo)["a.txt"] != before


def test_staged_only_change_changes_the_token(repo):
    (repo / "a.txt").write_text("one\nTWO\n")
    before = _tokens(repo)["a.txt"]
    _git(repo, "add", "a.txt")
    after = _tokens(repo)["a.txt"]
    assert after != before
    assert after.startswith("modified|-|")
    assert _tokens(repo)["a.txt"] == after


def test_commit_of_part_of_a_file_changes_the_head_side(repo):
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    _git(repo, "add", "a.txt")
    path.write_text("ONE\nTWO\n")
    before = _tokens(repo)["a.txt"]
    _git(repo, *COMMIT, "-m", "partial")
    # Disk unchanged, still modified: only HEAD:a.txt moved.
    after = _tokens(repo)["a.txt"]
    assert after != before
    assert _head_blob(repo, "a.txt") in after


def test_deleted_file_is_missing_and_a_recreate_changes_the_token(repo):
    (repo / "gone.txt").unlink()
    token = _tokens(repo)["gone.txt"]
    assert token == f"-|deleted|{_head_blob(repo, 'gone.txt')}|missing"
    (repo / "gone.txt").write_text("gone\n")
    _git(repo, "rm", "-q", "--cached", "gone.txt")
    assert _tokens(repo)["gone.txt"] != token


def test_renamed_file_is_keyed_by_its_new_path(repo):
    _git(repo, "mv", "old.txt", "new.txt")
    tokens = _tokens(repo)
    assert "old.txt" not in tokens
    assert tokens["new.txt"].startswith("renamed|-|")
    before = tokens["new.txt"]
    (repo / "new.txt").write_text("moved and edited\n")
    assert _tokens(repo)["new.txt"] != before


def test_staged_new_file_has_an_absent_head_side(repo):
    (repo / "added.txt").write_text("added\n")
    _git(repo, "add", "added.txt")
    head = _tokens(repo)["added.txt"].split("|")[2]
    assert set(head) == {"0"}


def test_untracked_file_token_follows_its_content(repo):
    path = repo / "dir" / "untracked.txt"
    path.parent.mkdir()
    path.write_text("u\n")
    before = _tokens(repo)["dir/untracked.txt"]
    assert before.startswith("-|untracked|untracked|")
    path.write_text("v\n")
    assert _tokens(repo)["dir/untracked.txt"] != before


def test_conflicted_file_has_no_token(repo):
    _git(repo, "checkout", "-q", "-b", "other")
    (repo / "a.txt").write_text("other\n")
    _git(repo, *COMMIT, "-am", "other")
    _git(repo, "checkout", "-q", "main")
    (repo / "a.txt").write_text("main\n")
    _git(repo, *COMMIT, "-am", "main")
    merge = subprocess.run(
        ["git", "-C", str(repo), *COMMIT[:6], "merge", "-q", "other"], capture_output=True, timeout=10,
    )
    assert merge.returncode != 0  # the conflict stops the merge
    result = git.get_index_files(str(repo), with_diff_tokens=True)
    assert result["stats"]["conflicted"] == 1
    assert "a.txt" not in result["diff_tokens"]


def test_change_without_a_diff_record_has_no_token(repo):
    # Staged change reverted on disk: status lists it, `git diff HEAD` does not.
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    _git(repo, "add", "a.txt")
    path.write_text("one\ntwo\n")
    result = git.get_index_files(str(repo), with_diff_tokens=True)
    assert result is not None
    assert "a.txt" not in result["diff_tokens"]


def test_parse_numstat_skips_raw_records_and_reads_head_blobs():
    raw = (
        ":100644 100644 " + "1" * 40 + " " + "0" * 40 + " M\0a.txt\0"
        ":100644 100644 " + "2" * 40 + " " + "2" * 40 + " R100\0old.txt\0new.txt\0"
        "1\t1\ta.txt\0"
        "0\t0\t\0old.txt\0new.txt\0"
    )
    head_blobs = {}
    assert git._parse_numstat_z(raw, head_blobs) == {"a.txt": (1, 1), "new.txt": (0, 0)}
    assert head_blobs == {"a.txt": "1" * 40, "new.txt": "2" * 40}
    # Commit numstat (no raw records) parses as before.
    assert git._parse_numstat_z("3\t0\tb.txt\0-\t-\timg.png\0") == {"b.txt": (3, 0), "img.png": (None, None)}


@pytest.mark.parametrize("query,expected", [({}, False), ({"diff_tokens": "1"}, True)])
def test_endpoint_adds_tokens_only_on_request(monkeypatch, query, expected):
    seen = {}

    async def resolve(*args, **kwargs):
        return "/repo"

    def get_index_files(directory, *, with_diff_tokens=False):
        seen["with_diff_tokens"] = with_diff_tokens
        return {"stats": {}, "tree": {}, **({"diff_tokens": {"a": "t"}} if with_diff_tokens else {})}

    monkeypatch.setattr(views, "_resolve_session_git_directory", resolve)
    monkeypatch.setattr(git, "get_index_files", get_index_files)
    response = asyncio.run(views.git_index_files(AsyncRequestFactory().get("/", query), "project"))
    assert response.status_code == 200
    assert seen["with_diff_tokens"] is expected
    assert ("diff_tokens" in orjson.loads(response.content)) is expected


def _latest_ns(path: Path) -> int:
    st = path.stat()
    return max(st.st_mtime_ns, st.st_ctime_ns)


def test_fresh_file_gets_no_token_until_the_racy_margin_passes(repo, monkeypatch):
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    latest = _latest_ns(path)
    monkeypatch.setattr(git, "_now_ns", lambda: latest + git._RACY_MARGIN_NS - 1)
    assert "a.txt" not in _tokens(repo)
    monkeypatch.setattr(git, "_now_ns", lambda: latest + git._RACY_MARGIN_NS)
    assert "a.txt" in _tokens(repo)


def test_rewrite_after_the_margin_changes_the_token(repo, monkeypatch):
    path = repo / "a.txt"
    path.write_text("one\nTWO\n")
    first = _latest_ns(path)
    monkeypatch.setattr(git, "_now_ns", lambda: first + git._RACY_MARGIN_NS)
    before = _tokens(repo)["a.txt"]
    path.write_text("one\nTOO\n")  # same size
    second = _latest_ns(path)
    monkeypatch.setattr(git, "_now_ns", lambda: second + 1)
    assert "a.txt" not in _tokens(repo)  # in the margin: periodic re-fetch
    monkeypatch.setattr(git, "_now_ns", lambda: second + git._RACY_MARGIN_NS)
    assert _tokens(repo)["a.txt"] != before


def test_same_tick_rewrite_on_a_coarse_clock_gets_no_token(monkeypatch):
    """A same-size rewrite in the stat's tick keeps every stat field: only the margin saves it."""
    stat = SimpleNamespace(st_ino=7, st_size=9, st_mtime_ns=5_000_000_000, st_ctime_ns=5_000_000_000)
    real_stat = os.stat
    monkeypatch.setattr(
        git.os, "stat", lambda path, *args, **kwargs: stat if path == "/repo/a.txt" else real_stat(path, *args, **kwargs),
    )
    monkeypatch.setattr(git, "_now_ns", lambda: 5_000_000_000 + git._RACY_MARGIN_NS - 1)
    assert git._disk_identity("/repo/a.txt") is None
    # A future timestamp (clock skew on a network mount) is not trusted either.
    monkeypatch.setattr(git, "_now_ns", lambda: 4_000_000_000)
    assert git._disk_identity("/repo/a.txt") is None
    monkeypatch.setattr(git, "_now_ns", lambda: 5_000_000_000 + git._RACY_MARGIN_NS)
    assert git._disk_identity("/repo/a.txt") == "7:9:5000000000:5000000000"


def test_racy_margin_covers_the_coarsest_timestamp_granularity():
    # FAT/exFAT store mtime with 2 s granularity; HFS+ 1 s. 3 s stays above both.
    assert git._RACY_MARGIN_NS >= 3_000_000_000

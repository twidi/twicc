"""Membership rule of projectless sessions (``twicc.projectless``)."""

import os
from pathlib import Path

import orjson
import pytest

from twicc import paths
from twicc.core.enums import Provider
from twicc.paths import (
    claude_folder_stem,
    claude_transcript_folder,
    get_projectless_root,
    path_to_project_id,
    project_id_for_move,
)
from twicc.projectless import (
    FOLDER_NAME_ALPHABET,
    FOLDER_NAME_LENGTH,
    PROJECTLESS_PROJECT_ID,
    claude_folder_may_be_projectless,
    claude_stated_cwd,
    claude_transcript_membership,
    is_at_or_inside_root,
    is_projectless,
    new_folder_name,
    project_id_for_cwd,
    projectless_root,
    session_folder_of,
)

pytestmark = pytest.mark.usefixtures("fresh_data_dir")


@pytest.fixture
def data_dir(fresh_data_dir) -> str:
    return os.path.realpath(fresh_data_dir)


@pytest.fixture
def root(data_dir) -> str:
    return f"{data_dir}/projectless"


def _write_transcript(path: Path, *lines: dict | bytes) -> Path:
    path.write_bytes(b"".join((line if isinstance(line, bytes) else orjson.dumps(line)) + b"\n" for line in lines))
    return path


def test_projectless_root_is_the_realpath_under_the_data_dir(fresh_data_dir, root):
    assert get_projectless_root() == fresh_data_dir / "projectless"
    assert projectless_root() == root


def test_projectless_root_follows_the_data_dir(tmp_path, monkeypatch, root):
    assert projectless_root() == root
    other = tmp_path / "other"
    monkeypatch.setenv("TWICC_DATA_DIR", str(other))
    assert projectless_root() == os.path.realpath(other / "projectless")


def test_projectless_root_follows_a_patched_get_data_dir(tmp_path, monkeypatch, root):
    assert projectless_root() == root
    patched = tmp_path / "patched"
    with monkeypatch.context() as patch:
        patch.setattr(paths, "get_data_dir", lambda: patched)
        assert projectless_root() == os.path.realpath(patched / "projectless")
    assert projectless_root() == root


def test_is_projectless():
    assert is_projectless(PROJECTLESS_PROJECT_ID)
    assert is_projectless("projectless")
    assert not is_projectless("-projectless")
    assert not is_projectless(None)


def test_session_folder_of(data_dir, root):
    assert session_folder_of(f"{root}/k3x9q2") == f"{root}/k3x9q2"
    assert session_folder_of(f"{root}/k3x9q2/") == f"{root}/k3x9q2"
    assert session_folder_of(f"{root}/k3x9q2/sub/x") == f"{root}/k3x9q2"
    assert session_folder_of(f"{root}/My Folder/x") == f"{root}/My Folder"
    assert session_folder_of(root) is None
    assert session_folder_of(f"{root}/") is None
    assert session_folder_of(f"{root}-old/x") is None
    assert session_folder_of(f"{data_dir}/projectless-abc123") is None
    assert session_folder_of(None) is None
    assert session_folder_of("") is None
    assert session_folder_of("/srv/a") is None


def test_is_at_or_inside_root(root):
    assert is_at_or_inside_root(root)
    assert is_at_or_inside_root(f"{root}/a/b")
    assert not is_at_or_inside_root(f"{root}-old")
    assert not is_at_or_inside_root(None)
    assert not is_at_or_inside_root("/srv/a")


def test_project_id_for_cwd(root):
    assert project_id_for_cwd(f"{root}/k3x9q2") == PROJECTLESS_PROJECT_ID
    assert project_id_for_cwd(f"{root}/k3x9q2/sub") == PROJECTLESS_PROJECT_ID
    assert project_id_for_cwd(root) == path_to_project_id(root)
    assert project_id_for_cwd("/srv/a") == path_to_project_id("/srv/a")


def test_claude_folder_may_be_projectless(data_dir, root):
    assert claude_folder_may_be_projectless(claude_folder_stem(f"{root}/k3x9q2"))
    assert claude_folder_may_be_projectless(claude_folder_stem(f"{data_dir}/projectless-abc123"))
    assert not claude_folder_may_be_projectless(claude_folder_stem("/srv/a"))
    assert not claude_folder_may_be_projectless(claude_folder_stem(data_dir))


def test_claude_folder_may_be_projectless_under_a_long_root(tmp_path, monkeypatch):
    long_data_dir = tmp_path.joinpath(*(["d" * 60] * 4))
    monkeypatch.setenv("TWICC_DATA_DIR", str(long_data_dir))
    long_root = projectless_root()
    assert len(claude_folder_stem(long_root)) > 200
    folder_name = project_id_for_move(Provider.CLAUDE_CODE, f"{long_root}/k3x9q2")
    assert len(folder_name) > 200
    assert claude_folder_may_be_projectless(folder_name)
    assert not claude_folder_may_be_projectless(project_id_for_move(Provider.CLAUDE_CODE, "/srv/" + "a" * 250))


def test_claude_transcript_folder():
    assert claude_transcript_folder("-srv-a/abc.jsonl") == "-srv-a"
    assert claude_transcript_folder("-srv-a/abc/subagents/agent-1.jsonl") == "-srv-a"


def test_membership_first_cwd(tmp_path, root):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "user", "cwd": f"{root}/k3x9q2/sub"},
        {"type": "assistant", "cwd": "/srv/a"},
    )
    assert claude_stated_cwd(transcript) == f"{root}/k3x9q2/sub"
    membership = claude_transcript_membership(transcript)
    assert membership.known
    assert membership.folder == f"{root}/k3x9q2"


def test_membership_relocated_wins(tmp_path, root):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "user", "cwd": "/srv/a"},
        {"type": "relocated", "relocatedCwd": "/srv/b"},
        {"type": "user", "cwd": "/srv/b"},
        {"type": "relocated", "relocatedCwd": f"{root}/k3x9q2"},
        {"type": "user", "cwd": f"{root}/k3x9q2"},
    )
    assert claude_stated_cwd(transcript) == f"{root}/k3x9q2"
    assert claude_transcript_membership(transcript) == (True, f"{root}/k3x9q2")


def test_membership_relocated_out(tmp_path, root):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "user", "cwd": f"{root}/k3x9q2"},
        {"type": "relocated", "relocatedCwd": "/srv/a"},
    )
    membership = claude_transcript_membership(transcript)
    assert membership.known
    assert membership.folder is None


def test_membership_lookalike(tmp_path, data_dir):
    transcript = _write_transcript(tmp_path / "t.jsonl", {"type": "user", "cwd": f"{data_dir}/projectless-abc123"})
    assert claude_transcript_membership(transcript) == (True, None)


def test_membership_header_only(tmp_path):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "last-prompt", "lastPrompt": "hello"},
        {"type": "mode", "mode": "normal"},
        {"type": "permission-mode", "permissionMode": "default"},
    )
    assert claude_stated_cwd(transcript) is None
    membership = claude_transcript_membership(transcript)
    assert not membership.known
    assert membership.folder is None


def test_membership_ignores_a_quoted_cwd_and_a_broken_line(tmp_path, root):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "user", "message": {"content": 'the "cwd" key', "cwd": "/nested"}},
        b'{"type": "user", "cwd": "/srv/trunc',
        {"type": "user", "cwd": f"{root}/k3x9q2"},
    )
    assert claude_stated_cwd(transcript) == f"{root}/k3x9q2"


def test_membership_cwd_after_large_line(tmp_path, root):
    transcript = _write_transcript(
        tmp_path / "t.jsonl",
        {"type": "file-history-snapshot", "snapshot": "x" * (300 * 1024)},
        {"type": "user", "cwd": f"{root}/k3x9q2"},
    )
    assert claude_transcript_membership(transcript) == (True, f"{root}/k3x9q2")


def test_membership_missing_file(tmp_path):
    missing = tmp_path / "missing.jsonl"
    assert claude_stated_cwd(missing) is None
    assert claude_transcript_membership(missing) == (False, None)


def test_new_folder_name():
    for _ in range(50):
        name = new_folder_name(lambda candidate: False)
        assert len(name) == FOLDER_NAME_LENGTH == 6
        assert set(name) <= set(FOLDER_NAME_ALPHABET)
    assert FOLDER_NAME_ALPHABET == "abcdefghijklmnopqrstuvwxyz0123456789"

    seen: list[str] = []

    def is_taken(candidate: str) -> bool:
        seen.append(candidate)
        return len(seen) < 3

    name = new_folder_name(is_taken)
    assert len(seen) == 3
    assert name == seen[-1]

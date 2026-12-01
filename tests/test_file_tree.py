"""Directory listings of the file browser: unreadable and slow subdirectories."""

import errno
import os

import orjson
import pytest

from twicc import file_tree


@pytest.fixture
def root(tmp_path):
    for name in ("broken", "healthy"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "inside.txt").write_text("x")
    return tmp_path


def _children(tree):
    return {child["name"]: child for child in tree["children"]}


def _fail_scandir(monkeypatch, failing):
    real_scandir = os.scandir

    def scandir(path):
        if os.fspath(path) == str(failing):
            raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", str(path))
        return real_scandir(path)

    monkeypatch.setattr(file_tree.os, "scandir", scandir)


def test_unreadable_subdirectory_stays_a_stub(monkeypatch, root):
    _fail_scandir(monkeypatch, root / "broken")

    children = _children(file_tree.get_directory_tree(str(root)))

    assert children["broken"] == {"name": "broken", "type": "directory", "loaded": False}
    assert children["healthy"]["children"] == [{"name": "inside.txt", "type": "file"}]


def test_unreadable_requested_directory_raises(monkeypatch, root):
    _fail_scandir(monkeypatch, root)

    with pytest.raises(OSError):
        file_tree.get_directory_tree(str(root))


def test_no_read_ahead_on_a_slow_filesystem(monkeypatch, root):
    mounts = {"/": "ext4", os.path.realpath(root / "broken"): "fuse"}
    monkeypatch.setattr(file_tree, "_mounted_filesystems", lambda: mounts)

    children = _children(file_tree.get_directory_tree(str(root)))

    assert children["broken"]["loaded"] is False
    assert children["healthy"]["loaded"] is True


def test_requested_slow_directory_lists_names_only(monkeypatch, root):
    mounts = {"/": "ext4", os.path.realpath(root): "fuse.sshfs"}
    monkeypatch.setattr(file_tree, "_mounted_filesystems", lambda: mounts)

    children = _children(file_tree.get_directory_tree(str(root)))

    assert [child["loaded"] for child in children.values()] == [False, False]


def test_exhausted_time_budget_keeps_the_first_level(monkeypatch, root):
    monkeypatch.setattr(file_tree, "READ_AHEAD_SECONDS", -1)

    children = _children(file_tree.get_directory_tree(str(root)))

    assert set(children) == {"broken", "healthy"}
    assert [child["loaded"] for child in children.values()] == [False, False]


def test_local_disk_types_are_not_slow():
    assert not file_tree._is_slow_filesystem_type("ext4")
    assert not file_tree._is_slow_filesystem_type("fuseblk")
    assert file_tree._is_slow_filesystem_type("fuse")
    assert file_tree._is_slow_filesystem_type("nfs4")


def test_check_directory_reports_the_reason(monkeypatch, root):
    def stat(path):
        raise OSError(errno.ENOTCONN, "Transport endpoint is not connected", path)

    monkeypatch.setattr(file_tree.os, "stat", stat)

    response = file_tree.check_directory(str(root), {"error": "Directory not found"})

    assert response.status_code == 503
    assert orjson.loads(response.content)["error"] == "Cannot read this directory: Transport endpoint is not connected"

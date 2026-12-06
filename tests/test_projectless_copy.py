"""File copy engine of a projectless session move.

Design: docs/plans/2026-12-05-projectless-sessions-design.md §4.5 ("Optional
copy of files"). Pure file system logic: every test uses plain ``tmp_path``.
"""

import os
import shutil
import stat
import threading

import pytest

from twicc.core.services import projectless_copy
from twicc.core.services.projectless_copy import (
    CopyEntry,
    CopyError,
    execute_copy,
    folder_has_entries,
    preview_copy,
    resolve_copy_target,
)


def write(path, content="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    return path


@pytest.fixture
def dirs(tmp_path):
    source = tmp_path / "projectless" / "abc123"
    destination = tmp_path / "project"
    source.mkdir(parents=True)
    destination.mkdir()
    return source, destination


@pytest.fixture
def entry_limit(monkeypatch):
    """Lower the cap on the new files a preview lists; return it.

    The walk reads the cap at each file. A tree crosses a cap of twenty with
    the same steps as the real one, without two thousand files on the disk.
    """
    monkeypatch.setattr(projectless_copy, "NEW_ENTRY_LIMIT", 20)
    return 20


def by_path(preview):
    return {entry.path: entry for entry in preview.entries}


def test_preview_new_and_conflict(dirs):
    source, destination = dirs
    write(source / "a.txt")
    write(source / "sub" / "b.txt")
    write(source / "sub" / "c.txt")
    write(destination / "sub" / "c.txt", "existing")

    preview = preview_copy(str(source), str(destination), None)

    assert preview.target == os.path.realpath(destination)
    assert preview.entries == (
        CopyEntry("a.txt", "file", "new", None),
        CopyEntry("sub", "directory", "new", None),
        CopyEntry("sub/b.txt", "file", "new", None),
        CopyEntry("sub/c.txt", "file", "conflict", None),
    )
    assert preview.new_count == 2
    assert preview.truncated is False
    assert preview.empty is False


def test_preview_excludes_symlink_file_and_dir(dirs, tmp_path):
    source, destination = dirs
    outside_file = write(tmp_path / "outside" / "secret.txt")
    outside_dir = tmp_path / "outside" / "tree"
    write(outside_dir / "inner.txt")
    (source / "file-link").symlink_to(outside_file)
    (source / "dir-link").symlink_to(outside_dir)
    write(source / "kept.txt")

    preview = preview_copy(str(source), str(destination), None)

    entries = by_path(preview)
    assert entries["file-link"] == CopyEntry("file-link", "file", "excluded", "symlink")
    assert entries["dir-link"] == CopyEntry("dir-link", "directory", "excluded", "symlink")
    # The linked directory is one entry: the walk never descends into it.
    assert not any(path.startswith("dir-link/") for path in entries)
    assert entries["kept.txt"].status == "new"
    assert preview.new_count == 1

    report = execute_copy(str(source), str(destination), None)

    assert report.copied == ("kept.txt",)
    assert set(report.excluded) == {"file-link", "dir-link"}
    assert not os.path.lexists(destination / "file-link")
    assert not os.path.lexists(destination / "dir-link")


def test_preview_excludes_git_directory(dirs):
    source, destination = dirs
    write(source / ".git" / "HEAD")
    write(source / "sub" / ".hg" / "store")
    write(source / "code.py")

    preview = preview_copy(str(source), str(destination), None)

    assert preview.entries == (
        CopyEntry(".git", "directory", "excluded", "vcs"),
        CopyEntry("code.py", "file", "new", None),
        CopyEntry("sub", "directory", "new", None),
        CopyEntry("sub/.hg", "directory", "excluded", "vcs"),
    )

    report = execute_copy(str(source), str(destination), None)

    assert report.copied == ("code.py",)
    assert report.excluded == (".git", "sub/.hg")
    assert not (destination / ".git").exists()
    assert not (destination / "sub" / ".hg").exists()


def test_git_file_of_a_worktree_is_excluded(dirs):
    source, destination = dirs
    write(source / ".git", "gitdir: /elsewhere/.git/worktrees/x")

    preview = preview_copy(str(source), str(destination), None)

    assert preview.entries == (CopyEntry(".git", "file", "excluded", "vcs"),)
    assert execute_copy(str(source), str(destination), None).excluded == (".git",)
    assert not os.path.lexists(destination / ".git")


def test_link_at_the_target_is_excluded(dirs, tmp_path):
    source, destination = dirs
    outside = tmp_path / "outside"
    write(outside / "a.txt", "outside a")
    write(source / "a.txt", "new a")
    write(source / "lib" / "b.txt", "new b")
    (destination / "a.txt").symlink_to(outside / "a.txt")
    (destination / "lib").symlink_to(outside)

    preview = preview_copy(str(source), str(destination), None)

    assert preview.entries == (
        CopyEntry("a.txt", "file", "excluded", "symlink"),
        CopyEntry("lib", "directory", "excluded", "symlink"),
    )

    report = execute_copy(str(source), str(destination), None, overwrite_all=True)

    assert report.excluded == ("a.txt", "lib")
    assert (outside / "a.txt").read_text() == "outside a"
    assert not (outside / "b.txt").exists()


def test_special_file_is_ignored(dirs):
    source, destination = dirs
    os.mkfifo(source / "pipe")
    write(source / "a.txt")

    preview = preview_copy(str(source), str(destination), None)

    assert preview.entries == (CopyEntry("a.txt", "file", "new", None),)
    report = execute_copy(str(source), str(destination), None)
    assert report.copied == ("a.txt",)
    assert not os.path.lexists(destination / "pipe")


def test_preview_type_clash_both_ways(dirs):
    source, destination = dirs
    write(source / "was-file" / "inner.txt")
    write(destination / "was-file", "a file at the target")
    write(source / "was-dir", "a file at the source")
    write(destination / "was-dir" / "inner.txt")

    preview = preview_copy(str(source), str(destination), None)

    assert preview.entries == (
        CopyEntry("was-dir", "file", "excluded", "type_clash"),
        CopyEntry("was-file", "directory", "excluded", "type_clash"),
    )
    assert preview.new_count == 0

    report = execute_copy(str(source), str(destination), None, overwrite_all=True)

    assert report.copied == ()
    assert report.overwritten == ()
    assert report.excluded == ("was-dir", "was-file")
    assert (destination / "was-file").read_text() == "a file at the target"
    assert (destination / "was-dir").is_dir()


def test_preview_empty(dirs):
    source, destination = dirs

    preview = preview_copy(str(source), str(destination), None)

    assert preview.empty is True
    assert preview.entries == ()
    assert preview.new_count == 0
    assert folder_has_entries(str(source)) is False

    write(source / "a.txt")

    assert folder_has_entries(str(source)) is True
    assert preview_copy(str(source), str(destination), None).empty is False


def test_folder_has_entries_missing_folder(tmp_path):
    assert folder_has_entries(str(tmp_path / "missing")) is False


def test_preview_truncates_new_files_only(dirs, entry_limit):
    source, destination = dirs
    for index in range(entry_limit + 5):
        write(source / "deps" / f"f{index:05}.txt")
    for name in ("z1.txt", "z2.txt", "z3.txt"):
        write(source / name)
        write(destination / name, "existing")

    preview = preview_copy(str(source), str(destination), None)

    entries = by_path(preview)
    assert {path for path, entry in entries.items() if entry.status == "conflict"} == {"z1.txt", "z2.txt", "z3.txt"}
    assert preview.truncated is True
    assert preview.new_count == entry_limit + 5
    assert sum(1 for entry in preview.entries if entry.status == "new" and entry.kind == "file") == entry_limit
    assert entries["deps"].kind == "directory"


def test_execute_copies_tree_and_keeps_source(dirs, entry_limit):
    source, destination = dirs
    for index in range(entry_limit + 3):
        write(source / "deps" / f"f{index:05}.txt", str(index))
    write(source / "top.txt", "top")
    (source / "empty-dir").mkdir()
    preview = preview_copy(str(source), str(destination), None)
    assert preview.truncated is True
    source_before = sorted((path, path.read_text()) for path in source.rglob("*") if path.is_file())

    report = execute_copy(str(source), str(destination), None)

    assert report.error is None
    assert len(report.copied) == entry_limit + 4
    # The files a truncated preview did not list are copied too.
    last = f"f{entry_limit + 2:05}.txt"
    assert f"deps/{last}" in report.copied
    assert (destination / "deps" / last).read_text() == str(entry_limit + 2)
    assert (destination / "top.txt").read_text() == "top"
    assert (destination / "empty-dir").is_dir()
    source_after = sorted((path, path.read_text()) for path in source.rglob("*") if path.is_file())
    assert source_after == source_before


def test_execute_keeps_file_times(dirs):
    source, destination = dirs
    file = write(source / "a.txt")
    os.utime(file, (1_000_000_000, 1_000_000_000))

    execute_copy(str(source), str(destination), None)

    assert os.stat(destination / "a.txt").st_mtime == 1_000_000_000


def test_execute_skips_unselected_conflict(dirs):
    source, destination = dirs
    write(source / "a.txt", "new")
    write(destination / "a.txt", "old")

    report = execute_copy(str(source), str(destination), None)

    assert report.skipped == ("a.txt",)
    assert report.overwritten == ()
    assert (destination / "a.txt").read_text() == "old"


def test_execute_overwrites_selected(dirs):
    source, destination = dirs
    write(source / "a.txt", "new a")
    write(source / "sub" / "b.txt", "new b")
    write(destination / "a.txt", "old a")
    write(destination / "sub" / "b.txt", "old b")

    report = execute_copy(str(source), str(destination), None, overwrite=frozenset({"sub/b.txt"}))

    assert report.overwritten == ("sub/b.txt",)
    assert report.skipped == ("a.txt",)
    assert (destination / "a.txt").read_text() == "old a"
    assert (destination / "sub" / "b.txt").read_text() == "new b"


def test_execute_overwrite_all(dirs):
    source, destination = dirs
    write(source / "a.txt", "new a")
    write(source / "sub" / "b.txt", "new b")
    write(destination / "a.txt", "old a")
    write(destination / "sub" / "b.txt", "old b")

    report = execute_copy(str(source), str(destination), None, overwrite_all=True)

    assert report.overwritten == ("a.txt", "sub/b.txt")
    assert report.skipped == ()
    assert (destination / "a.txt").read_text() == "new a"
    assert (destination / "sub" / "b.txt").read_text() == "new b"


def test_execute_conflict_after_preview_is_skipped(dirs):
    source, destination = dirs
    write(source / "a.txt", "new a")
    write(source / "late.txt", "new late")
    write(destination / "a.txt", "old a")
    preview = preview_copy(str(source), str(destination), None)
    overwrite = frozenset(entry.path for entry in preview.entries if entry.status == "conflict")
    assert overwrite == {"a.txt"}
    write(destination / "late.txt", "written after the preview")

    report = execute_copy(str(source), str(destination), None, overwrite=overwrite)

    assert report.overwritten == ("a.txt",)
    assert report.skipped == ("late.txt",)
    assert (destination / "late.txt").read_text() == "written after the preview"


def test_target_subfolder_is_created(dirs):
    source, destination = dirs
    write(source / "a.txt", "a")

    preview = preview_copy(str(source), str(destination), "imported/session")

    assert preview.target == os.path.join(os.path.realpath(destination), "imported", "session")
    assert preview.entries == (CopyEntry("a.txt", "file", "new", None),)

    report = execute_copy(str(source), str(destination), "imported/session")

    assert report.copied == ("a.txt",)
    assert (destination / "imported" / "session" / "a.txt").read_text() == "a"


def test_resolve_copy_target_values(dirs):
    _, destination = dirs
    real = os.path.realpath(destination)

    assert resolve_copy_target(str(destination), None) == real
    assert resolve_copy_target(str(destination), "") == real
    assert resolve_copy_target(str(destination), ".") == real
    assert resolve_copy_target(str(destination), "a/../b") == os.path.join(real, "b")
    assert resolve_copy_target(str(destination), os.path.join(real, "c")) == os.path.join(real, "c")


def test_target_outside_refused(dirs, tmp_path):
    source, destination = dirs
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    (destination / "escape").symlink_to(elsewhere)
    (tmp_path / "project-sibling").mkdir()

    for target in ("../x", str(elsewhere), "escape", "escape/sub", "../project-sibling"):
        with pytest.raises(CopyError) as caught:
            resolve_copy_target(str(destination), target)
        assert caught.value.code == "copy_target_outside", target
        with pytest.raises(CopyError) as caught:
            preview_copy(str(source), str(destination), target)
        assert caught.value.code == "copy_target_outside", target
        with pytest.raises(CopyError) as caught:
            execute_copy(str(source), str(destination), target)
        assert caught.value.code == "copy_target_outside", target
    assert list(elsewhere.iterdir()) == []


def test_target_is_a_file_refused(dirs):
    source, destination = dirs
    write(source / "a.txt")
    write(destination / "file.txt")

    for target in ("file.txt", "file.txt/sub"):
        with pytest.raises(CopyError) as caught:
            resolve_copy_target(str(destination), target)
        assert caught.value.code == "copy_target_invalid", target
        with pytest.raises(CopyError) as caught:
            execute_copy(str(source), str(destination), target)
        assert caught.value.code == "copy_target_invalid", target


def test_target_inside_source_refused(tmp_path):
    destination = tmp_path / "project"
    source = destination / "session"
    write(source / "a.txt")

    with pytest.raises(CopyError) as caught:
        execute_copy(str(source), str(destination), "session/copy")

    assert caught.value.code == "copy_target_invalid"
    assert not (source / "copy").exists()


@pytest.fixture
def unwritable(request):
    """Make a directory unwritable for the test; restore it for tmp_path cleanup."""
    paths = []

    def make(path):
        os.chmod(path, stat.S_IRUSR | stat.S_IXUSR)
        paths.append(path)

    yield make
    for path in paths:
        os.chmod(path, stat.S_IRWXU)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores directory permissions")
def test_failure_reports_partial_copy(dirs, unwritable):
    source, destination = dirs
    write(source / "a.txt")
    write(source / "b.txt")
    write(source / "sub" / "c.txt")
    write(source / "z.txt")
    (destination / "sub").mkdir()
    unwritable(destination / "sub")

    with pytest.raises(CopyError) as caught:
        execute_copy(str(source), str(destination), None)

    error = caught.value
    assert error.code == "copy_failed"
    assert error.report.copied == ("a.txt", "b.txt")
    assert error.report.error
    assert not (destination / "z.txt").exists()


def test_cancel_stops_between_files(dirs, monkeypatch):
    source, destination = dirs
    write(source / "a.txt")
    write(source / "b.txt")
    write(source / "c.txt")
    cancelled = threading.Event()
    real_copy2 = shutil.copy2

    def copy_then_cancel(*args, **kwargs):
        result = real_copy2(*args, **kwargs)
        cancelled.set()
        return result

    monkeypatch.setattr(projectless_copy.shutil, "copy2", copy_then_cancel)

    report = execute_copy(str(source), str(destination), None, cancelled=cancelled)

    assert report.copied == ("a.txt",)
    assert report.error == "cancelled"
    assert not (destination / "b.txt").exists()
    assert not (destination / "c.txt").exists()

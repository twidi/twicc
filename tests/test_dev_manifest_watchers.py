"""The dev tips/help watchers re-parse the front-matters only when a file changes."""

import asyncio
import os
import tempfile

import pytest

from twicc import help_manifest, tips_manifest

PAGE = "---\ntitle: {title}\n---\nBody\n"


def _atomic_write(path, text: str) -> None:
    """Write as an editor saving a page does: a temp file renamed over the target.

    ``Path.write_text`` truncates, then writes: a watcher tick between the two
    sees an empty page, a change of its own, and scans once more.
    """
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.replace(tmp, path)


@pytest.mark.parametrize("module, interval, assets", [
    (tips_manifest, "TIPS_WATCH_INTERVAL_S", "get_tips_assets_dir"),
    (help_manifest, "HELP_WATCH_INTERVAL_S", "get_help_assets_dir"),
])
def test_the_dev_watcher_parses_again_only_when_a_page_changes(tmp_path, monkeypatch, module, interval, assets):
    monkeypatch.setenv("TWICC_DEBUG", "1")
    monkeypatch.setattr(module, interval, 0.002)
    monkeypatch.setattr(f"twicc.paths.{assets}", lambda: tmp_path)
    page = tmp_path / "first-page.md"
    page.write_text(PAGE.format(title="First"))
    scans = []
    original = module.init_manifest

    def counted(quiet=False):
        scans.append(quiet)
        original(quiet)

    monkeypatch.setattr(module, "init_manifest", counted)
    # Both watchers take the signature from this module, once per tick, before they decide to scan.
    signatures = []
    signature = tips_manifest.markdown_signature

    def counted_signature(directory):
        result = signature(directory)
        signatures.append(result)
        return result

    monkeypatch.setattr(tips_manifest, "markdown_signature", counted_signature)

    async def ticks(count: int) -> None:
        """Return once ``count`` ticks ran from their start to their end."""
        # The tick under way at the call does not count, and a tick is over when the next one takes its signature.
        target = len(signatures) + count + 1
        async with asyncio.timeout(10):
            while len(signatures) < target:
                await asyncio.sleep(0.001)

    async def run():
        stop = asyncio.Event()
        task = asyncio.create_task(getattr(module, "start_tips_watcher_task" if module is tips_manifest
                                           else "start_help_watcher_task")(stop))
        try:
            await ticks(15)
            assert len(scans) == 1  # the first tick only (a page may have changed since the boot scan)
            _atomic_write(page, PAGE.format(title="Renamed page"))
            await ticks(10)
            assert len(scans) == 2
            assert module.get_manifest()["first-page"].title == "Renamed page"
            _atomic_write(tmp_path / "second-page.md", PAGE.format(title="Second"))
            await ticks(10)
            assert len(scans) == 3 and set(module.get_manifest()) == {"first-page", "second-page"}
        finally:
            stop.set()
            await asyncio.wait_for(task, 1)
    asyncio.run(run())


def test_the_signature_follows_names_sizes_and_times_of_markdown_files_only(tmp_path):
    page = tmp_path / "a.md"
    page.write_text("one")
    (tmp_path / "notes.txt").write_text("ignored")
    first = tips_manifest.markdown_signature(tmp_path)
    assert [name for name, *_ in first] == ["a.md"]
    (tmp_path / "notes.txt").write_text("still ignored")
    assert tips_manifest.markdown_signature(tmp_path) == first
    stat = page.stat()
    os.utime(page, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert tips_manifest.markdown_signature(tmp_path) != first
    assert tips_manifest.markdown_signature(tmp_path / "absent") == ()


def test_a_dangling_markdown_symlink_does_not_hide_the_changes_of_the_other_files(tmp_path):
    page = tmp_path / "a.md"
    page.write_text("one")
    (tmp_path / "broken.md").symlink_to(tmp_path / "absent.md")
    first = tips_manifest.markdown_signature(tmp_path)
    assert [entry[0] for entry in first] == ["a.md", "broken.md"] and first[1][1:] == (None, None)
    page.write_text("one more")
    assert tips_manifest.markdown_signature(tmp_path) != first

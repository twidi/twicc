"""Committed search indexes built once, then copied for each test.

A fresh Tantivy directory and its first commit cost about 0.1 s of disk
flushes, far more than the few documents a test indexes. The tests of a module
that search the same committed documents build that index once and each open
a private copy of its directory: a copy of a dozen small files.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

from twicc import paths, search


def open_committed_index(templates: Path, name: str, build: Callable[[], object]) -> None:
    """Initialize the search index of the test on a private copy of the committed index ``name``.

    The first call for ``name`` in ``templates`` (a directory that outlives the
    test, typically one per module) runs ``build`` on a fresh index: it indexes
    and commits through ``twicc.search``, as the test would. The index is then
    shut down, so its directory is settled, and kept as the template. Every
    call, the first one included, copies the template into the search
    directory and initializes the index there.

    The caller points ``paths.get_search_dir`` at a directory that does not
    exist yet before the call, and shuts the index down after the test. One
    name must always stand for the same documents.
    """
    search_dir = paths.get_search_dir()
    template = templates / name
    if not template.exists():
        search.init_search_index()
        try:
            build()
        finally:
            search.shutdown_search_index()
        shutil.move(search_dir, template)
    shutil.copytree(template, search_dir)
    search.init_search_index()

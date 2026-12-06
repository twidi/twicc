"""Migrated database files kept from one run to the next.

Each run migrates the test database from zero, and a database file to 0145
for the migration tests: several seconds for a result that changes only with
the migrations. Both are kept on the disk under a key that covers everything
they are built from, and a run copies them back while the key is the same.

The key is a digest of the inputs: the migrations, what they read or import
(the content dictionaries, the models), the database backends, the settings,
the test helpers that build the files, and the versions of Django, SQLite and
Python. A change of any of them gives another key: the files are built again,
and the files of the old key are removed.

To build everything again without a change of the inputs, delete
``.pytest_cache/migrated-databases`` (``pytest --cache-clear`` does it).
"""

import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
from functools import cache
from pathlib import Path

import django

import twicc

_REPOSITORY = Path(__file__).resolve().parent.parent
_ROOT = _REPOSITORY / ".pytest_cache" / "migrated-databases"
_PACKAGE = Path(twicc.__file__).resolve().parent
# Directories and files, relative to the ``twicc`` package, then to the repository.
_PACKAGE_INPUTS = ("core/migrations", "core/content_storage", "db", "core/models.py", "settings.py", "settings_test.py")
_TEST_INPUTS = ("tests/migration_templates.py", "tests/test_sqlite_migration_integration.py", "tests/migration_cache.py")


def _files(path: Path):
    if path.is_file():
        yield path
    else:
        yield from sorted(
            entry for entry in path.rglob("*") if entry.is_file() and "__pycache__" not in entry.parts
        )


@cache
def _directory() -> Path:
    """The directory of the files built from the current inputs."""
    digest = hashlib.sha256()
    for version in (django.get_version(), sqlite3.sqlite_version, sys.version):
        digest.update(version.encode() + b"\0")
    for base, names in ((_PACKAGE, _PACKAGE_INPUTS), (_REPOSITORY, _TEST_INPUTS)):
        for name in names:
            for path in _files(base / name):
                digest.update(str(path.relative_to(base)).encode() + b"\0")
                digest.update(hashlib.sha256(path.read_bytes()).digest())
    return _ROOT / digest.hexdigest()[:32]


def kept(name: str) -> Path | None:
    """The kept file ``name`` built from the current inputs, or ``None``."""
    path = _directory() / name
    return path if path.is_file() else None


def keep(name: str, source: Path) -> None:
    """Keep a copy of the closed database file ``source`` as ``name``, and drop the files of other inputs."""
    directory = _directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        for other in _ROOT.iterdir():
            if other != directory:
                shutil.rmtree(other, ignore_errors=True)
        # Another run can keep the same file at the same time: each writes its own, then names it.
        descriptor, temporary = tempfile.mkstemp(dir=directory, prefix=f"{name}.")
        os.close(descriptor)
        shutil.copyfile(source, temporary)
        os.replace(temporary, directory / name)
    except OSError:
        # A read-only checkout: every run builds its files.
        pass


def restore_into(name: str, connection: sqlite3.Connection) -> bool:
    """Replace the content of ``connection``'s database by the kept file ``name``; ``False`` when there is none."""
    path = kept(name)
    if path is None:
        return False
    try:
        source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            source.backup(connection)
        finally:
            source.close()
    except sqlite3.Error:
        path.unlink(missing_ok=True)
        return False
    return True


def keep_from(name: str, connection: sqlite3.Connection) -> None:
    """Keep the content of ``connection``'s database as the file ``name``."""
    with tempfile.TemporaryDirectory() as directory:
        copy = Path(directory) / name
        destination = sqlite3.connect(copy)
        try:
            connection.backup(destination)
        finally:
            destination.close()
        keep(name, copy)

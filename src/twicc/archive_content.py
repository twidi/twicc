"""List the entries of an archive (zip, tar, 7z, rar) for the archive preview.

Nothing is extracted: only names, sizes and kinds are read. The zip, 7z and rar
formats hold an index, so their cost follows the number of entries. A compressed
tar has none and must be decompressed from end to end, hence its size limit.

An archive over a limit is refused: a partial listing would look complete.
"""

import logging
import os
import tarfile
import time
import zipfile

import py7zr
import rarfile
import zstandard

from twicc.core.ui_messages import ui_message_text

logger = logging.getLogger(__name__)

MAX_ENTRIES = 20_000
MAX_COMPRESSED_TAR_SIZE = 200 * 1024 * 1024
# A small compressed tar can expand to a huge one; stop reading it after this.
MAX_TAR_SECONDS = 20
# zipfile loads the whole zip index before the entries can be counted.
MAX_ZIP_INDEX_SIZE = 16 * 1024 * 1024

ZIP_EXTENSIONS = (".zip", ".jar", ".war", ".ear", ".whl", ".egg", ".apk", ".vsix", ".nupkg", ".xpi")
COMPRESSED_TAR_EXTENSIONS = (".tar.gz", ".tgz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz", ".tar.zst", ".tzst")

FILE = "file"
DIRECTORY = "directory"
LINK = "link"


class ArchiveRefused(Exception):
    """The archive cannot be listed; the argument is the message for the user."""


def archive_format(file_path: str) -> str | None:
    name = file_path.lower()
    if name.endswith(ZIP_EXTENSIONS):
        return "zip"
    if name.endswith(COMPRESSED_TAR_EXTENSIONS):
        return "compressed-tar"
    if name.endswith(".tar"):
        return "tar"
    if name.endswith(".7z"):
        return "7z"
    if name.endswith(".rar"):
        return "rar"
    return None


def _too_many_entries() -> ArchiveRefused:
    return ArchiveRefused(ui_message_text(
        f"This archive has too many entries to be listed (max {MAX_ENTRIES})",
        'backend.file_content.archive_too_many_entries', {"maximum": MAX_ENTRIES},
    ))


def _too_large() -> ArchiveRefused:
    return ArchiveRefused(ui_message_text(
        "This archive is too large to be listed",
        'backend.file_content.archive_too_large',
    ))


def _encrypted() -> ArchiveRefused:
    return ArchiveRefused(ui_message_text(
        "The file list of this archive is encrypted",
        'backend.file_content.archive_encrypted',
    ))


def _check_count(count: int) -> None:
    if count > MAX_ENTRIES:
        raise _too_many_entries()


def _list_zip(file_path: str) -> list[tuple]:
    with open(file_path, "rb") as stream:
        # The end-of-central-directory record; private, but stable for years.
        record = zipfile._EndRecData(stream)
    if record and record[zipfile._ECD_SIZE] > MAX_ZIP_INDEX_SIZE:
        raise _too_many_entries()

    with zipfile.ZipFile(file_path) as archive:
        infos = archive.infolist()
        _check_count(len(infos))
        return [
            (info.filename, None, DIRECTORY) if info.is_dir() else (info.filename, info.file_size, FILE)
            for info in infos
        ]


class _DeadlineReader:
    """Read-only stream that gives up once the deadline is passed."""

    def __init__(self, stream, deadline: float):
        self._stream = stream
        self._deadline = deadline

    def read(self, size=-1):
        if time.monotonic() > self._deadline:
            raise _too_large()
        return self._stream.read(size)


def _tar_entries(archive: tarfile.TarFile) -> list[tuple]:
    entries = []
    # next() rather than iteration, which relies on the member list emptied below.
    while (member := archive.next()) is not None:
        if member.isdir():
            entries.append((member.name, None, DIRECTORY))
        elif member.issym() or member.islnk():
            entries.append((member.name, None, LINK))
        else:
            entries.append((member.name, member.size, FILE))
        _check_count(len(entries))
        # TarFile keeps every member it read; this listing does not need them.
        archive.members = []
    return entries


def _list_tar(file_path: str) -> list[tuple]:
    # An uncompressed tar is read by seeking from header to header.
    with tarfile.open(file_path, "r:") as archive:
        return _tar_entries(archive)


def _list_compressed_tar(file_path: str) -> list[tuple]:
    if os.path.getsize(file_path) > MAX_COMPRESSED_TAR_SIZE:
        maximum = MAX_COMPRESSED_TAR_SIZE // 1024 // 1024
        raise ArchiveRefused(ui_message_text(
            f"This compressed archive is too large to be listed (max {maximum} MB)",
            'backend.file_content.archive_compressed_too_large', {"maximum": maximum},
        ))

    name = file_path.lower()
    deadline = time.monotonic() + MAX_TAR_SECONDS
    with open(file_path, "rb") as raw:
        if name.endswith((".tar.zst", ".tzst")):
            # tarfile has no zstd support before Python 3.14.
            stream = zstandard.ZstdDecompressor().stream_reader(raw, read_across_frames=True)
            mode = "r|"
        else:
            stream = raw
            mode = "r|*"
        # The deadline is checked on the compressed side for tarfile's own
        # decompressors, on the decompressed side for zstd.
        with tarfile.open(fileobj=_DeadlineReader(stream, deadline), mode=mode) as archive:
            return _tar_entries(archive)


def _list_7z(file_path: str) -> list[tuple]:
    try:
        with py7zr.SevenZipFile(file_path) as archive:
            _check_count(len(archive.files))
            return [
                (info.filename, None, DIRECTORY) if info.is_directory
                else (info.filename, None, LINK) if info.is_symlink
                else (info.filename, info.uncompressed, FILE)
                for info in archive.list()
            ]
    except py7zr.PasswordRequired:
        raise _encrypted() from None


def _list_rar(file_path: str) -> list[tuple]:
    with rarfile.RarFile(file_path) as archive:
        infos = archive.infolist()
        if not infos and archive.needs_password():
            raise _encrypted()
        _check_count(len(infos))
        return [
            (info.filename, None, DIRECTORY) if info.is_dir()
            else (info.filename, None, LINK) if info.is_symlink()
            else (info.filename, info.file_size, FILE)
            for info in infos
        ]


_LISTERS = {
    "zip": _list_zip,
    "tar": _list_tar,
    "compressed-tar": _list_compressed_tar,
    "7z": _list_7z,
    "rar": _list_rar,
}


def _printable(name: str) -> str:
    """Replace the surrogates of undecodable names, which JSON cannot carry."""
    return name.encode("utf-8", errors="replace").decode("utf-8")


def get_archive_content(file_path: str) -> dict:
    """List an archive.

    Returns {"entries": [(path, size or None, kind)], "archive_size": int},
    or {"error": str}.
    """
    lister = _LISTERS.get(archive_format(file_path))
    if lister is None:
        return {"error": ui_message_text("Unsupported archive format", 'backend.file_content.archive_unsupported')}

    try:
        archive_size = os.path.getsize(file_path)
        entries = lister(file_path)
    except ArchiveRefused as refusal:
        return {"error": refusal.args[0]}
    except Exception:
        # A broken or hostile file can fail anywhere inside the parsers.
        logger.warning("Cannot list archive %s", file_path, exc_info=True)
        return {"error": ui_message_text("Cannot read this archive", 'backend.file_content.archive_read_failed')}

    return {
        "entries": [(_printable(name), size, kind) for name, size, kind in entries],
        "archive_size": archive_size,
    }

import io
import tarfile
import zipfile
import zlib

import orjson
import py7zr
import pytest
import zstandard

from twicc import archive_content
from twicc.archive_content import get_archive_content

EXPECTED = {"docs/readme.md": 5, "main.py": 3}


def tar_bytes(mode="w"):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode=mode) as archive:
        for name, size in EXPECTED.items():
            info = tarfile.TarInfo(name)
            info.size = size
            archive.addfile(info, io.BytesIO(b"x" * size))
        link = tarfile.TarInfo("latest")
        link.type = tarfile.SYMTYPE
        link.linkname = "main.py"
        archive.addfile(link)
    return buffer.getvalue()


def vint(value):
    out = bytearray()
    while True:
        value, low = value >> 7, value & 0x7F
        out.append(low | (0x80 if value else 0))
        if not value:
            return bytes(out)


def rar_block(*fields, data=b""):
    header = b"".join(fields)
    sized = vint(len(header)) + header
    return zlib.crc32(sized).to_bytes(4, "little") + sized + data


def rar5_bytes():
    """A minimal RAR5 archive; the file data is marked compressed and is junk."""
    out = b"Rar!\x1a\x07\x01\x00" + rar_block(vint(1), vint(0), vint(0))
    entries = [("docs", None), ("docs/readme.md", 5), ("main.py", 3)]
    for name, size in entries:
        data = b"" if size is None else b"?" * 4
        out += rar_block(
            vint(2), vint(2), vint(len(data)),  # file header with a data area
            vint(1 if size is None else 0),  # directory flag
            vint(size or 0), vint(0),  # unpacked size, attributes
            vint(0 if size is None else 3 << 7),  # compression method
            vint(1), vint(len(name)), name.encode(),
            data=data,
        )
    return out + rar_block(vint(5), vint(0), vint(0))


def sizes(result):
    return {name: size for name, size, kind in result["entries"] if kind == "file"}


@pytest.mark.parametrize("filename", ["a.zip", "a.whl", "a.JAR"])
def test_zip_family(tmp_path, filename):
    path = tmp_path / filename
    with zipfile.ZipFile(path, "w") as archive:
        archive.mkdir("empty")
        for name, size in EXPECTED.items():
            archive.writestr(name, "x" * size)
    result = get_archive_content(str(path))
    assert sizes(result) == EXPECTED
    assert ("empty/", None, "directory") in result["entries"]
    assert result["archive_size"] == path.stat().st_size


@pytest.mark.parametrize(
    ("filename", "mode"),
    [("a.tar", "w"), ("a.tar.gz", "w:gz"), ("a.tgz", "w:gz"), ("a.tar.bz2", "w:bz2"), ("a.tar.xz", "w:xz")],
)
def test_tar_family(tmp_path, filename, mode):
    path = tmp_path / filename
    path.write_bytes(tar_bytes(mode))
    result = get_archive_content(str(path))
    assert result["entries"] == [("docs/readme.md", 5, "file"), ("main.py", 3, "file"), ("latest", None, "link")]


def test_tar_zst(tmp_path):
    path = tmp_path / "a.tar.zst"
    path.write_bytes(zstandard.ZstdCompressor().compress(tar_bytes()))
    assert sizes(get_archive_content(str(path))) == EXPECTED


def test_7z(tmp_path):
    path = tmp_path / "a.7z"
    with py7zr.SevenZipFile(path, "w") as archive:
        for name, size in EXPECTED.items():
            archive.writestr("x" * size, name)
    assert sizes(get_archive_content(str(path))) == EXPECTED


def test_7z_with_encrypted_file_list(tmp_path):
    path = tmp_path / "secret.7z"
    with py7zr.SevenZipFile(path, "w", password="secret", header_encryption=True) as archive:
        archive.writestr("x", "a.txt")
    result = get_archive_content(str(path))
    assert "entries" not in result
    assert "encrypted" in str(result["error"])


def test_rar_is_listed_without_unrar(tmp_path):
    path = tmp_path / "a.rar"
    path.write_bytes(rar5_bytes())
    result = get_archive_content(str(path))
    assert sizes(result) == EXPECTED
    assert [kind for _, _, kind in result["entries"]] == ["directory", "file", "file"]


@pytest.mark.parametrize("filename", ["a.zip", "a.tar", "a.tar.gz", "a.tar.zst", "a.7z", "a.rar"])
def test_broken_archive(tmp_path, filename):
    path = tmp_path / filename
    path.write_bytes(b"definitely not an archive" * 100)
    assert "Cannot read" in str(get_archive_content(str(path))["error"])


@pytest.mark.parametrize(("filename", "mode"), [("a.tar", "w"), ("a.tar.gz", "w:gz")])
def test_entry_limit_refuses_the_listing(tmp_path, monkeypatch, filename, mode):
    monkeypatch.setattr(archive_content, "MAX_ENTRIES", 2)
    path = tmp_path / filename
    path.write_bytes(tar_bytes(mode))
    result = get_archive_content(str(path))
    assert "entries" not in result
    assert "too many entries" in str(result["error"])


def test_compressed_tar_limits(tmp_path, monkeypatch):
    path = tmp_path / "a.tar.gz"
    path.write_bytes(tar_bytes("w:gz"))
    monkeypatch.setattr(archive_content, "MAX_TAR_SECONDS", -1)
    assert "too large" in str(get_archive_content(str(path))["error"])
    monkeypatch.setattr(archive_content, "MAX_COMPRESSED_TAR_SIZE", 10)
    assert "too large" in str(get_archive_content(str(path))["error"])


def test_undecodable_name_stays_serializable(tmp_path):
    path = tmp_path / "a.tar"
    with tarfile.open(path, "w", format=tarfile.GNU_FORMAT, encoding="latin-1") as archive:
        archive.addfile(tarfile.TarInfo("caf\xe9.txt"))
    result = get_archive_content(str(path))
    orjson.dumps(result)
    assert result["entries"][0][0] == "caf?.txt"

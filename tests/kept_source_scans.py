"""Results of source scans kept from one run to the next.

A source guard parses modules and walks their syntax trees: up to a second and more, for a result that
changes only with the module or with the guard. :class:`KeptScans` keeps the result of each source on
the disk, under the digest of that source. A run scans only the sources that no earlier run scanned.

The name of the file covers what the scan is made of: the files given as its definition (the test module
that holds the scan) and the Python version (the grammar and the syntax tree). A change of any of them
gives another name: every source is scanned again, and the file of the old name is removed.

To scan everything again without a change, delete ``.pytest_cache/source-scans``
(``pytest --cache-clear`` does it).
"""

import hashlib
import os
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import orjson

_ROOT = Path(__file__).resolve().parent.parent / ".pytest_cache" / "source-scans"


class KeptScans:
    """The results of one scan, by source.

    ``name`` (without a dot) identifies the scan among all the tests. ``definition`` lists the files
    whose content decides the result of the scan for a given source.
    """

    def __init__(self, name: str, *definition: Path) -> None:
        digest = hashlib.sha256(sys.version.encode() + b"\0")
        for path in definition:
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        self._name = name
        self._path = _ROOT / f"{name}.{digest.hexdigest()[:32]}.json"
        try:
            kept = orjson.loads(self._path.read_bytes())
        except (OSError, orjson.JSONDecodeError):
            kept = None
        self._kept: dict = kept if isinstance(kept, dict) else {}
        self._scanned: dict = {}

    def result(self, source: str, scan: Callable[[str], object]):
        """``scan(source)``: the kept result when a run already scanned the same source.

        The result goes through JSON, kept or not: lists (a tuple becomes a list), strings, numbers,
        ``None``.
        """
        key = hashlib.sha256(source.encode("utf-8", "surrogatepass")).hexdigest()
        if key not in self._scanned:
            self._scanned[key] = self._kept[key] if key in self._kept else orjson.loads(orjson.dumps(scan(source)))
        return self._scanned[key]

    def keep(self) -> None:
        """Keep the results of the sources this run asked for, and drop the files of other definitions."""
        if self._scanned == self._kept:
            return
        try:
            _ROOT.mkdir(parents=True, exist_ok=True)
            for other in _ROOT.glob(f"{self._name}.*.json"):
                if other != self._path:
                    other.unlink(missing_ok=True)
            # Another run can keep the same file at the same time: each writes its own, then names it.
            descriptor, temporary = tempfile.mkstemp(dir=_ROOT, prefix=f"{self._path.name}.")
            with os.fdopen(descriptor, "wb") as file:
                file.write(orjson.dumps(self._scanned))
            os.replace(temporary, self._path)
        except OSError:
            # A read-only checkout: every run scans every source.
            pass

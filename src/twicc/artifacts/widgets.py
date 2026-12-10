"""Widget discovery for a bookmarked HTML artifact (design 2026-12-09).

The widgets of a bookmark live next to its HTML file: ``<dir>/twicc_widget.html``
and the direct ``<dir>/twicc_widgets/*.html`` children. Each widget's name and
default size come from its own ``<head>``: the ``<title>`` text and a
``<meta name="twicc-widget" content="span=2; height=small">``.

Pure, synchronous filesystem helpers, no Django imports: async callers run them
through ``asyncio.to_thread``.
"""

from __future__ import annotations

import os
import stat
from html.parser import HTMLParser
from typing import NamedTuple

from twicc.artifacts.data_store import WIDGETS_DIR_NAME
from twicc.homes import FULL_SPAN, HEIGHT_LEVELS

SINGLE_WIDGET_FILE_NAME = "twicc_widget.html"
WIDGET_META_NAME = "twicc-widget"
# Only the head matters: a widget's head beyond this size is not read.
MAX_HEAD_BYTES = 64 * 1024

_WIDGET_EXTENSION = ".html"
_HTML_EXTENSIONS = (".html", ".htm")
_VALID_SPANS: dict[str, int | str] = {"1": 1, "2": 2, "3": 3, FULL_SPAN: FULL_SPAN}
_VALID_HEIGHTS = HEIGHT_LEVELS | {"normal"}
# The start tags that can appear in ``<head>``. Any other one starts the body.
_HEAD_TAGS = frozenset({"html", "head", "title", "meta", "link", "style", "script", "base", "noscript", "template"})


class WidgetInfo(NamedTuple):
    # Path relative to the bookmark's directory: ``twicc_widget.html`` or ``twicc_widgets/<name>.html``.
    path: str
    name: str
    # Declared default size, ``None`` when absent or invalid (the caller applies the type defaults).
    span: int | str | None
    height: str | None


class _HeadDone(Exception):
    """Raised by the parser once nothing more can be learned from the document."""


class _WidgetHeadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title: str | None = None
        self.meta_content: str | None = None
        self._title_seen = False
        self._title_parts: list[str] | None = None
        self._meta_seen = False
        # Depth of the open ``<template>`` elements: their content (body tags
        # included) is inert, never the end of the head, never a title or meta.
        self._template_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "template":
            self._template_depth += 1
            return
        if self._template_depth:
            return
        if tag not in _HEAD_TAGS:
            # The body started, with or without a ``<body>`` tag: only the head counts
            # (an ``<svg><title>`` in the body never names the widget).
            raise _HeadDone
        if tag == "title" and not self._title_seen:
            self._title_seen = True
            self._title_parts = []
        elif tag == "meta" and not self._meta_seen:
            values = dict(attrs)
            if (values.get("name") or "").strip().lower() == WIDGET_META_NAME:
                self._meta_seen = True
                self.meta_content = values.get("content") or ""
                self._check_done()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        if self._title_parts is not None:
            self._title_parts.append(data)

    def handle_endtag(self, tag):
        if tag == "template":
            if self._template_depth:
                self._template_depth -= 1
            return
        if self._template_depth:
            return
        if tag == "title" and self._title_parts is not None:
            self.title = "".join(self._title_parts).strip() or None
            self._title_parts = None
            self._check_done()

    def finish_title(self):
        """Close a ``<title>`` cut by the size limit or never closed."""
        if self._title_parts is not None:
            self.title = "".join(self._title_parts).strip() or None
            self._title_parts = None

    def _check_done(self):
        if self._meta_seen and self._title_seen and self._title_parts is None:
            raise _HeadDone


def _parse_meta_content(content: str) -> tuple[int | str | None, str | None]:
    values: dict[str, str] = {}
    for part in content.split(";"):
        key, sep, value = part.partition("=")
        if sep:
            values[key.strip()] = value.strip()
    span = _VALID_SPANS.get(values.get("span", ""))
    height = values.get("height")
    return span, height if height in _VALID_HEIGHTS else None


def parse_widget_head(html: bytes) -> tuple[str | None, int | str | None, str | None]:
    """The ``(title, span, height)`` declared in the head of ``html``.

    Only the first ``MAX_HEAD_BYTES`` bytes are read, and parsing stops at the
    first start tag that cannot be in ``<head>``. The content of a ``<template>``
    is inert: it neither stops the parsing nor names the widget. The title is the stripped
    text of the first head ``<title>`` (``None`` when empty or absent). ``span`` and
    ``height`` come from the first ``<meta name="twicc-widget">``; a missing or
    invalid value is ``None``.
    """
    parser = _WidgetHeadParser()
    try:
        parser.feed(html[:MAX_HEAD_BYTES].decode("utf-8", errors="replace"))
        parser.close()
    except _HeadDone:
        pass
    parser.finish_title()
    span, height = (None, None) if parser.meta_content is None else _parse_meta_content(parser.meta_content)
    return parser.title, span, height


def _read_head(path: str) -> bytes | None:
    try:
        with open(path, "rb") as file:
            return file.read(MAX_HEAD_BYTES)
    except OSError:
        return None


def _regular_file_stat(path: str) -> os.stat_result | None:
    # ``lstat``: a symlinked widget is never followed (its target may sit outside the artifacts dir).
    try:
        result = os.lstat(path)
    except OSError:
        return None
    return result if stat.S_ISREG(result.st_mode) else None


def _is_same_file(file_stat: os.stat_result, path: str) -> bool:
    # File identity, not name: a case-insensitive filesystem (macOS default)
    # gives one file several spellings.
    try:
        other = os.stat(path)
    except OSError:
        return False
    return (file_stat.st_dev, file_stat.st_ino) == (other.st_dev, other.st_ino)


def _widget(path: str, relative_path: str, fallback_name: str) -> WidgetInfo | None:
    head = _read_head(path)
    if head is None:
        return None
    title, span, height = parse_widget_head(head)
    return WidgetInfo(relative_path, title or fallback_name, span, height)


def _is_valid_widget_stem(stem: str) -> bool:
    # Same rule as a widget module path: no ``..`` and no backslash (a file name never holds ``/``).
    return bool(stem) and ".." not in stem and "\\" not in stem


def discover_widgets(bookmark_file: str, bookmark_name: str) -> list[WidgetInfo]:
    """The widgets of the bookmark of ``bookmark_file`` (an absolute, resolved path).

    ``twicc_widget.html`` first (named after the bookmark when it has no
    title), then ``twicc_widgets/*.html`` sorted by file name (named after the
    file when it has no title). A bookmark of a non-HTML file has no widgets.
    The bookmarked file itself is never a widget. Each file is read once, head
    only.
    """
    if not bookmark_file.lower().endswith(_HTML_EXTENSIONS):
        return []
    directory = os.path.dirname(bookmark_file)
    widgets: list[WidgetInfo] = []

    single = os.path.join(directory, SINGLE_WIDGET_FILE_NAME)
    if single != bookmark_file:
        single_stat = _regular_file_stat(single)
        if single_stat is not None and not _is_same_file(single_stat, bookmark_file):
            widget = _widget(single, SINGLE_WIDGET_FILE_NAME, bookmark_name)
            if widget is not None:
                widgets.append(widget)

    widgets_dir = os.path.join(directory, WIDGETS_DIR_NAME)
    try:
        # ``lstat``: a symlinked ``twicc_widgets`` is never followed.
        if not stat.S_ISDIR(os.lstat(widgets_dir).st_mode):
            return widgets
        with os.scandir(widgets_dir) as entries:
            candidates = sorted(
                (entry.name, entry.path)
                for entry in entries
                if entry.name.endswith(_WIDGET_EXTENSION)
                and _is_valid_widget_stem(entry.name[: -len(_WIDGET_EXTENSION)])
                and entry.is_file(follow_symlinks=False)
            )
    except OSError:
        return widgets

    for file_name, path in candidates:
        widget = _widget(path, f"{WIDGETS_DIR_NAME}/{file_name}", file_name[: -len(_WIDGET_EXTENSION)])
        if widget is not None:
            widgets.append(widget)
    return widgets

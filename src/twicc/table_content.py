"""Parse delimiter-separated files (CSV, TSV, PSV) for the table preview.

Built on the stdlib ``csv`` module, with the tolerance real-world files need:
legacy encodings, an unknown delimiter, ragged rows and stray quotes. The first
record is the header. Rows keep their own length so the viewer can mark the ones
whose number of columns is wrong.
"""

import codecs
import csv
import io
import os
from collections import Counter

from twicc.core.ui_messages import ui_message_text
from twicc.file_content import MAX_FILE_SIZE

# One cell can hold the whole file; the stdlib default (128 KB) would reject it.
csv.field_size_limit(MAX_FILE_SIZE)

DELIMITERS = (",", ";", "\t", "|")
# Delimiter tried first for an extension, and the winner of a tie.
EXTENSION_DELIMITERS = {".csv": ",", ".tsv": "\t", ".tab": "\t", ".psv": "|"}
# Records read per candidate to guess the delimiter.
SNIFF_RECORDS = 100
# A broken file can produce absurd widths; the viewer cannot use them anyway.
MAX_COLUMNS = 500


def decode_table_bytes(raw: bytes) -> str | None:
    """Decode a text table, or return None for a binary file.

    UTF-8 (with or without BOM), UTF-16 with a BOM, then Windows-1252, the usual
    encoding of spreadsheet exports that are not UTF-8.
    """
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    if b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def detect_delimiter(text: str, extension: str) -> str:
    """Pick the delimiter that splits the first records most consistently."""
    preferred = EXTENSION_DELIMITERS.get(extension, ",")
    # The extension of a TSV/PSV file is explicit; a .csv often uses ";".
    if preferred != "," and preferred in text:
        return preferred

    best, best_score = preferred, (0.0, 0)
    for delimiter in sorted(DELIMITERS, key=lambda d: d != preferred):
        widths = []
        try:
            for record in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter):
                if record:
                    widths.append(len(record))
                if len(widths) >= SNIFF_RECORDS:
                    break
        except csv.Error:
            continue
        if not widths:
            continue
        width, count = Counter(widths).most_common(1)[0]
        if width < 2:
            continue
        score = (count / len(widths), width)
        if score > best_score:
            best, best_score = delimiter, score
    return best


def _has_unterminated_quote(lines: list[str], delimiter: str) -> bool:
    try:
        for _record in csv.reader(lines, delimiter=delimiter, strict=True):
            pass
    except csv.Error as error:
        return "unexpected end of data" in str(error)
    return False


def _read_records(text: str, delimiter: str) -> tuple[list[tuple[int, list[str]]], bool]:
    """Return ``([(first_line_number, cells), ...], unterminated_quote)``.

    A quote that is never closed makes ``csv`` swallow the rest of the file into
    one cell. In that case the lines from the faulty record on are read again,
    one record per line, with quotes taken literally.
    """
    lines = io.StringIO(text, newline="").readlines()
    reader = csv.reader(lines, delimiter=delimiter)
    records = []
    consumed = 0
    for record in reader:
        records.append((consumed + 1, record))
        consumed = reader.line_num

    if not records or not _has_unterminated_quote(lines[records[-1][0] - 1:], delimiter):
        return records, False

    start = records.pop()[0]
    literal = csv.reader(lines[start - 1:], delimiter=delimiter, quoting=csv.QUOTE_NONE)
    records.extend((start + literal.line_num - 1, record) for record in literal)
    return records, True


def parse_table(text: str, extension: str) -> dict:
    """Parse a table document.

    Returns:
        {
            "header": list[str],        # first non-empty record
            "rows": list[list[str]],    # other non-empty records, ragged as found
            "lines": list[int],         # first file line of each row
            "delimiter": str,
            "unterminated_quote": bool,
            "truncated_columns": bool,  # a record had more than MAX_COLUMNS cells
        }
    """
    text = text.removeprefix("﻿")
    delimiter = detect_delimiter(text, extension)
    records, unterminated_quote = _read_records(text, delimiter)

    truncated_columns = False
    header: list[str] = []
    rows: list[list[str]] = []
    lines: list[int] = []
    for line, record in records:
        if not record:
            continue
        if len(record) > MAX_COLUMNS:
            record = record[:MAX_COLUMNS]
            truncated_columns = True
        if not header:
            header = record
        else:
            rows.append(record)
            lines.append(line)

    return {
        "header": header,
        "rows": rows,
        "lines": lines,
        "delimiter": delimiter,
        "unterminated_quote": unterminated_quote,
        "truncated_columns": truncated_columns,
    }


def get_table_content(file_path: str) -> dict:
    """Read and parse a table file. Returns the table, or {"error": str}."""
    try:
        with open(file_path, "rb") as f:
            raw = f.read(MAX_FILE_SIZE + 1)
    except OSError:
        return {"error": ui_message_text("Cannot read file", 'backend.file_content.read_failed')}

    if len(raw) > MAX_FILE_SIZE:
        size = os.path.getsize(file_path)
        return {
            "error": ui_message_text(f"File too large ({size / 1024 / 1024:.1f} MB, max {MAX_FILE_SIZE / 1024 / 1024:.0f} MB)", 'backend.file_content.file_too_large', {"size": f"{size / 1024 / 1024:.1f}", "maximum": f"{MAX_FILE_SIZE / 1024 / 1024:.0f}"}),
            "too_large": True,
        }

    text = decode_table_bytes(raw)
    if text is None:
        return {"error": ui_message_text("Cannot read file", 'backend.file_content.read_failed')}

    try:
        return parse_table(text, os.path.splitext(file_path)[1].lower())
    except csv.Error as error:
        return {"error": ui_message_text(f"Cannot parse table: {error}", 'backend.file_content.table_parse_failed', {"detail": str(error)})}

"""Parse delimiter-separated (CSV, TSV, PSV) and JSON Lines files for the table preview.

Spreadsheets go through ``spreadsheet_content``.

Built on the stdlib ``csv`` module, with the tolerance real-world files need:
legacy encodings, an unknown delimiter, ragged rows and stray quotes. The first
record is the header. Rows keep their own length so the viewer can mark the ones
whose number of columns is wrong.

A JSON Lines file is a table when its lines are objects with mostly the same
keys, and a plain list of lines otherwise.
"""

import codecs
import csv
import io
import os
from collections import Counter

import orjson

from twicc.core.ui_messages import ui_message_text
from twicc.file_content import MAX_FILE_SIZE
from twicc.spreadsheet_content import SPREADSHEET_EXTENSIONS, get_spreadsheet_content

# One cell can hold the whole file; the stdlib default (128 KB) would reject it.
csv.field_size_limit(MAX_FILE_SIZE)

DELIMITERS = (",", ";", "\t", "|")
# Delimiter tried first for an extension, and the winner of a tie.
EXTENSION_DELIMITERS = {".csv": ",", ".tsv": "\t", ".tab": "\t", ".psv": "|"}
# Records read per candidate to guess the delimiter.
SNIFF_RECORDS = 100
# A broken file can produce absurd widths; the viewer cannot use them anyway.
MAX_COLUMNS = 500
JSON_LINES_EXTENSIONS = (".jsonl", ".ndjson")
# Share of filled cells under which JSON Lines are not worth a table.
MIN_TABLE_FILL = 0.6
# Keys whose value usually says what kind of record a line is, by priority.
LABEL_KEYS = (
    "type", "event", "event_type", "eventType", "kind", "level", "severity", "log.level",
    "role", "action", "op", "operation", "category", "status", "method", "name",
)
# A key labels the lines when it is on at least this share of them...
MIN_LABEL_COVERAGE = 0.5
# ...and takes a few short values.
MAX_LABELS = 20
MAX_LABEL_LENGTH = 40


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


def _json_cell(value) -> str:
    return value if isinstance(value, str) else orjson.dumps(value).decode()


def _label(value) -> str | None:
    """The value as a line label, or None when it cannot be one."""
    if isinstance(value, str) and 0 < len(value) <= MAX_LABEL_LENGTH:
        return value
    return None


def _find_label_key(objects: list[dict], line_count: int) -> str | None:
    """The key that best sorts the lines into a few kinds.

    The usual names come first; otherwise any key that behaves like one: frequent,
    with few distinct values, each shared by several lines.
    """
    values: dict[str, list[str]] = {}
    for record in objects:
        for key, value in record.items():
            label = _label(value)
            if label is not None:
                values.setdefault(key, []).append(label)

    needed = line_count * MIN_LABEL_COVERAGE
    candidates = {}
    for key, labels in values.items():
        distinct = len(set(labels))
        if len(labels) >= needed and distinct <= MAX_LABELS:
            candidates[key] = (len(labels), distinct)

    for key in LABEL_KEYS:
        if key in candidates:
            return key
    # Unknown name: it must really group lines (two kinds, repeated values).
    grouping = [
        (count, -distinct, key)
        for key, (count, distinct) in candidates.items()
        if distinct >= 2 and distinct * 2 <= count
    ]
    return max(grouping, key=lambda item: item[:2])[2] if grouping else None


def parse_json_lines(text: str) -> dict:
    """Parse a JSON Lines document, as a table or as a list of lines.

    A table needs lines that are objects (a few invalid lines are tolerated) with
    at least ``MIN_TABLE_FILL`` of the cells filled. It has the same shape as
    ``parse_table``: columns are the keys in order of first appearance, a row
    without a key has None there, and a first column without a name holds the
    invalid lines.

    Returns, for a table:
        {
            "format": "jsonl", "mode": "table",
            "header": list[str],
            "rows": list[list[str | None]],
            "lines": list[int],
            "raw_column": int | None,   # the unnamed column, when there is one
            "invalid_rows": list[int],  # row indices of the unparsable lines
            "truncated_columns": bool,
        }

    and for a list:
        {
            "format": "jsonl", "mode": "list",
            "entries": list[str],       # the lines as written
            "lines": list[int],
            "invalid_rows": list[int],
            "label_key": str | None,    # the key that tells the kinds apart
            "labels": list[str | None], # its value on each line
        }
    """
    entries: list[str] = []
    values: list = []  # parsed line, None for an invalid one
    lines: list[int] = []
    invalid_rows: list[int] = []

    # Split on "\n" only: str.splitlines also splits on U+2028, legal inside a string.
    for number, line in enumerate(text.removeprefix("﻿").split("\n"), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            value = orjson.loads(line)
        except orjson.JSONDecodeError:
            value = None
            invalid_rows.append(len(entries))
        entries.append(line)
        values.append(value)
        lines.append(number)

    invalid = set(invalid_rows)
    valid = [value for index, value in enumerate(values) if index not in invalid]
    objects = [value for value in valid if isinstance(value, dict)]
    keys: dict[str, None] = {}  # insertion-ordered set
    for record in objects:
        keys.update(dict.fromkeys(record))

    # A table: only objects, mostly valid, sharing most of their keys.
    is_table = (
        len(objects) == len(valid)
        and len(objects) > len(invalid_rows)
        and 0 < len(keys) <= MAX_COLUMNS
        and sum(map(len, objects)) >= MIN_TABLE_FILL * len(objects) * len(keys)
    )
    if not is_table:
        label_key = _find_label_key(objects, len(valid))
        return {
            "format": "jsonl",
            "mode": "list",
            "entries": entries,
            "lines": lines,
            "invalid_rows": invalid_rows,
            "label_key": label_key,
            "labels": [
                _label(value.get(label_key)) if label_key is not None and isinstance(value, dict) else None
                for value in values
            ],
        }

    columns = list(keys)
    has_raw = bool(invalid_rows)
    rows = []
    for index, (value, entry) in enumerate(zip(values, entries)):
        if index in invalid:
            rows.append([entry] + [None] * len(columns))
            continue
        row = [None] if has_raw else []
        row.extend(_json_cell(value[key]) if key in value else None for key in columns)
        rows.append(row)

    return {
        "format": "jsonl",
        "mode": "table",
        "header": [""] + columns if has_raw else columns,
        "rows": rows,
        "lines": lines,
        "raw_column": 0 if has_raw else None,
        "invalid_rows": invalid_rows,
        "truncated_columns": False,
    }


def read_text_file(file_path: str) -> dict:
    """Read a file for a parsed preview: ``{"text": str}`` or ``{"error": str}``."""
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
    return {"text": text}


def get_table_content(file_path: str, sheet: str | None = None) -> dict:
    """Read and parse a table file. Returns the table, or {"error": str}.

    `sheet` is the sheet index of a spreadsheet, as received in the query.
    """
    if file_path.lower().endswith(SPREADSHEET_EXTENSIONS):
        return get_spreadsheet_content(file_path, int(sheet) if sheet and sheet.isdecimal() else 0)

    result = read_text_file(file_path)
    if "error" in result:
        return result

    extension = os.path.splitext(file_path)[1].lower()
    if extension in JSON_LINES_EXTENSIONS:
        return parse_json_lines(result["text"])
    try:
        return parse_table(result["text"], extension)
    except csv.Error as error:
        return {"error": ui_message_text(f"Cannot parse table: {error}", 'backend.file_content.table_parse_failed', {"detail": str(error)})}

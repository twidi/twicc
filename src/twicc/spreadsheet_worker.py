"""Read one sheet of a spreadsheet and print it as JSON. Run as a child process.

calamine loads a sheet as a dense grid before anything can check its size: a
2 KB file with one far away cell makes it abort the whole process, which no
``except`` catches. ``spreadsheet_content`` therefore runs this file as a script
(``python -I``, no ``twicc`` import) and survives whatever happens here.

Usage: spreadsheet_worker.py PATH SHEET_INDEX

Prints two JSON lines: the sheet names, as soon as the workbook is open, then
the sheet. If the sheet kills the process, the parent still has the names.
"""

import datetime
import sys

import orjson
from python_calamine import CalamineWorkbook

MAX_COLUMNS = 500
MAX_CELLS = 500_000
MAX_MEMORY = 1024 * 1024 * 1024


def cell_text(value) -> str:
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        # Excel stores integers as floats.
        return str(int(value)) if value.is_integer() and abs(value) < 1e15 else repr(value)
    if isinstance(value, datetime.datetime):
        if value.time() == datetime.time():
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    return str(value)


def emit(data: dict) -> None:
    sys.stdout.buffer.write(orjson.dumps(data) + b"\n")
    sys.stdout.buffer.flush()


def read_sheet(path: str, index: int) -> dict:
    workbook = CalamineWorkbook.from_path(path)
    names = workbook.sheet_names
    if not 0 <= index < len(names):
        index = 0
    emit({"sheets": names, "sheet": index})
    sheet = workbook.get_sheet_by_index(index)
    if sheet.height * min(sheet.width, MAX_COLUMNS) > MAX_CELLS:
        return {"failure": "too_large"}

    first_line = (sheet.start or (0, 0))[0] + 1
    header: list[str] = []
    rows: list[list[str]] = []
    lines: list[int] = []
    truncated_columns = False
    for line, values in enumerate(sheet.to_python(skip_empty_area=True), first_line):
        if all(value == "" for value in values):
            continue
        if len(values) > MAX_COLUMNS:
            values = values[:MAX_COLUMNS]
            truncated_columns = True
        cells = [cell_text(value) for value in values]
        if not header:
            header = cells
        else:
            rows.append(cells)
            lines.append(line)
    return {"header": header, "rows": rows, "lines": lines, "truncated_columns": truncated_columns}


def limit_resources() -> None:
    try:
        import resource

        # An abort is an expected outcome: no core file in the server's directory.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
    except (ImportError, OSError, ValueError):
        pass  # Not enforceable everywhere (macOS); the parent still survives.


def main(path: str, index: int) -> None:
    limit_resources()
    try:
        result = read_sheet(path, index)
    except Exception as error:
        result = {"failure": "encrypted" if "password" in f"{type(error).__name__} {error}".lower() else "unreadable"}
    emit(result)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]))

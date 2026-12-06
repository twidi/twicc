import datetime
import zipfile
from xml.sax.saxutils import escape

import pytest

from twicc import spreadsheet_content
from twicc.spreadsheet_content import get_spreadsheet_content
from twicc.spreadsheet_worker import cell_text
from twicc.table_content import get_table_content

NS = "http://schemas.openxmlformats.org"


def column_name(index):
    name = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        name = chr(65 + rest) + name
    return name


def cell(ref, value):
    if isinstance(value, bool):
        return f'<c r="{ref}" t="b"><v>{int(value)}</v></c>'
    if isinstance(value, str):
        return f'<c r="{ref}" t="inlineStr"><is><t>{escape(value)}</t></is></c>'
    return f'<c r="{ref}"><v>{value}</v></c>'


def write_xlsx(path, sheets):
    """A minimal workbook. `sheets` is {name: {cell reference: value}}."""
    office = f"{NS}/officeDocument/2006/relationships"
    main = f"{NS}/spreadsheetml/2006/main"
    kind = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    with zipfile.ZipFile(path, "w") as archive:
        parts = "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="{kind}.worksheet+xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        archive.writestr("[Content_Types].xml", (
            f'<Types xmlns="{NS}/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{kind}.sheet.main+xml"/>{parts}</Types>'
        ))
        archive.writestr("_rels/.rels", (
            f'<Relationships xmlns="{NS}/package/2006/relationships">'
            f'<Relationship Id="r1" Type="{office}/officeDocument" Target="xl/workbook.xml"/></Relationships>'
        ))
        entries = "".join(
            f'<sheet name="{escape(name)}" sheetId="{i}" r:id="r{i}"/>' for i, name in enumerate(sheets, 1)
        )
        archive.writestr("xl/workbook.xml", f'<workbook xmlns="{main}" xmlns:r="{office}"><sheets>{entries}</sheets></workbook>')
        relations = "".join(
            f'<Relationship Id="r{i}" Type="{office}/worksheet" Target="worksheets/sheet{i}.xml"/>'
            for i in range(1, len(sheets) + 1)
        )
        archive.writestr("xl/_rels/workbook.xml.rels", f'<Relationships xmlns="{NS}/package/2006/relationships">{relations}</Relationships>')
        for i, cells in enumerate(sheets.values(), 1):
            rows = {}
            for ref, value in cells.items():
                rows.setdefault(int(ref.lstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ")), []).append(cell(ref, value))
            data = "".join(f'<row r="{r}">{"".join(items)}</row>' for r, items in sorted(rows.items()))
            archive.writestr(f"xl/worksheets/sheet{i}.xml", f'<worksheet xmlns="{main}"><sheetData>{data}</sheetData></worksheet>')


def table(rows, start=1):
    return {f"{column_name(c)}{r}": value for r, row in enumerate(rows, start) for c, value in enumerate(row)}


def test_sheets_values_and_row_numbers(tmp_path):
    path = tmp_path / "book.xlsx"
    cells = table([["name", "count", "ok"], ["a", 3, True]], start=3) | {"A6": "b", "B6": 2.5}
    write_xlsx(path, {"First": cells, "Second": table([["x"], [1]])})

    result = get_table_content(str(path))
    assert result["format"] == "spreadsheet"
    assert (result["sheets"], result["sheet"]) == (["First", "Second"], 0)
    assert result["header"] == ["name", "count", "ok"]
    assert result["rows"] == [["a", "3", "TRUE"], ["b", "2.5", ""]]
    assert result["lines"] == [4, 6]

    assert get_table_content(str(path), "1")["rows"] == [["1"]]
    assert get_table_content(str(path), "9")["sheet"] == 0
    assert get_table_content(str(path), "junk")["sheet"] == 0


def test_cell_text():
    assert cell_text(datetime.datetime(2026, 12, 6)) == "2026-12-06"
    assert cell_text(datetime.datetime(2026, 12, 6, 8, 30)) == "2026-12-06 08:30:00"
    assert cell_text(1e20) == "1e+20"
    assert cell_text(False) == "FALSE"


def test_a_huge_sparse_sheet_does_not_take_the_server_down(tmp_path):
    path = tmp_path / "sparse.xlsx"
    write_xlsx(path, {"Sparse": {"A1": 1, "XFD1048576": 1}, "Small": {"A1": "x"}})
    result = get_spreadsheet_content(str(path))
    assert "too large" in str(result["error"])
    assert result["sheets"] == ["Sparse", "Small"]
    assert get_spreadsheet_content(str(path), 1)["header"] == ["x"]


def test_a_sheet_over_the_cell_limit_keeps_the_sheet_names(tmp_path):
    path = tmp_path / "big.xlsx"
    write_xlsx(path, {"Big": {"A1": 1, "T30000": 1}, "Small": {"A1": "x"}})
    result = get_spreadsheet_content(str(path))
    assert "too large" in str(result["error"])
    assert result["sheets"] == ["Big", "Small"]


@pytest.mark.parametrize("filename", ["a.xlsx", "a.xls", "a.ods", "a.xlsb"])
def test_broken_file(tmp_path, filename):
    path = tmp_path / filename
    path.write_bytes(b"not a spreadsheet" * 50)
    assert "Cannot read" in str(get_spreadsheet_content(str(path))["error"])


def test_size_limits(tmp_path, monkeypatch):
    path = tmp_path / "book.xlsx"
    write_xlsx(path, {"S": {"A1": 1}})
    monkeypatch.setattr(spreadsheet_content, "MAX_EXPANDED_SIZE", 10)
    assert "too large" in str(get_spreadsheet_content(str(path))["error"])
    monkeypatch.setattr(spreadsheet_content, "MAX_FILE_SIZE", 10)
    assert "too large" in str(get_spreadsheet_content(str(path))["error"])

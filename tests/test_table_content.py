import pytest

from twicc.table_content import MAX_COLUMNS, get_table_content, parse_table


@pytest.mark.parametrize("delimiter", [",", ";", "\t", "|"])
def test_delimiter_is_detected(delimiter):
    text = delimiter.join(["a", "b", "c"]) + "\n" + delimiter.join(["1", "2", "3"]) + "\n"
    table = parse_table(text, ".csv")
    assert table["delimiter"] == delimiter
    assert table["header"] == ["a", "b", "c"]
    assert table["rows"] == [["1", "2", "3"]]


def test_semicolon_file_with_decimal_commas():
    table = parse_table("name;price;qty\nfoo;1,5;2\nbar;3;4\n", ".csv")
    assert table["delimiter"] == ";"
    assert table["rows"][0] == ["foo", "1,5", "2"]


def test_single_column_file():
    table = parse_table("name\nfoo\nbar\n", ".csv")
    assert table["header"] == ["name"]
    assert table["rows"] == [["foo"], ["bar"]]


def test_ragged_rows_and_file_line_numbers():
    table = parse_table('a,b\n"multi\nline",2\n\n3\n4,5,6\n', ".csv")
    assert table["rows"] == [["multi\nline", "2"], ["3"], ["4", "5", "6"]]
    assert table["lines"] == [2, 5, 6]
    assert not table["unterminated_quote"]


def test_unterminated_quote_does_not_swallow_the_file():
    table = parse_table('a,b\n1,2\n"oops,3\n4,5\n', ".csv")
    assert table["unterminated_quote"]
    assert table["rows"] == [["1", "2"], ['"oops', "3"], ["4", "5"]]
    assert table["lines"] == [2, 3, 4]


def test_literal_quote_inside_a_cell_is_not_an_error():
    table = parse_table('size,name\n5" pipe,x\n', ".csv")
    assert table["rows"] == [['5" pipe', "x"]]
    assert not table["unterminated_quote"]


def test_columns_are_capped():
    table = parse_table(",".join("x" * 1 for _ in range(MAX_COLUMNS + 1)), ".csv")
    assert len(table["header"]) == MAX_COLUMNS
    assert table["truncated_columns"]


def test_empty_file():
    table = parse_table("", ".csv")
    assert table["header"] == []
    assert table["rows"] == []


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_file_encodings(tmp_path, encoding):
    path = tmp_path / "data.csv"
    path.write_bytes("name,city\nRené,Orléans\n".encode(encoding))
    table = get_table_content(str(path))
    assert table["header"] == ["name", "city"]
    assert table["rows"] == [["René", "Orléans"]]


def test_binary_file_is_an_error(tmp_path):
    path = tmp_path / "data.csv"
    path.write_bytes(b"\x00\x01\x02")
    assert "error" in get_table_content(str(path))

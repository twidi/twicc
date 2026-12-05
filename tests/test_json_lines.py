import pytest

from twicc.table_content import get_table_content, parse_json_lines


def test_json_lines_with_shared_keys_are_a_table():
    table = parse_json_lines('{"a": "x", "b": {"c": 1}}\n\n{"b": null, "a": 2}\n{broken\n{"a": 3}\n')
    assert table["mode"] == "table"
    assert table["header"] == ["", "a", "b"]
    assert table["rows"] == [
        [None, "x", '{"c":1}'], [None, "2", "null"], ["{broken", None, None], [None, "3", None],
    ]
    assert table["lines"] == [1, 3, 4, 5]
    assert table["raw_column"] == 0
    assert table["invalid_rows"] == [2]


@pytest.mark.parametrize("text", [
    '{"a": 1}\n{"b": 2}\n{"c": 3}\n',  # no shared keys
    '{"a": 1}\n[1, 2]\n',  # not only objects
    "{}\n{}\n",  # nothing to put in columns
    "{broken\n{broken\n",
    "",
])
def test_json_lines_that_do_not_make_a_table_are_a_list(text):
    assert parse_json_lines(text)["mode"] == "list"


def test_json_lines_list_keeps_the_lines_and_labels_them():
    result = parse_json_lines('{"type": "a", "x": 1}\n{"type": "b", "y": "line separator"}\n"text"\n')
    assert result["entries"][2] == '"text"'
    assert result["label_key"] == "type"
    assert result["labels"] == ["a", "b", None]


def test_json_lines_label_key_with_an_unknown_name():
    lines = [f'{{"who": "{who}", "id": "{i}", "k{i}": 1}}' for i, who in enumerate("aabbab")]
    result = parse_json_lines("\n".join(lines))
    assert result["label_key"] == "who"


def test_json_lines_without_a_label_key():
    result = parse_json_lines('{"id": "1"}\n{"other": 2}\n{"third": 3}\n')
    assert result["label_key"] is None
    assert result["labels"] == [None, None, None]


def test_json_lines_extension_is_dispatched(tmp_path):
    path = tmp_path / "log.ndjson"
    path.write_text('{"a": 1}\n')
    assert get_table_content(str(path))["format"] == "jsonl"

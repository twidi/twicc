"""Home-pages configuration (``twicc.homes``): sanitizing and reading homes.json.

Design: docs/plans/2026-12-06-home-modules-design.md.
"""

import orjson
import pytest

from twicc import homes, paths

EMPTY = {"homes": [], "defaultHomeId": None, "hiddenHomeIds": [], "order": []}


def test_non_dict_gives_the_empty_configuration():
    assert homes.sanitize_homes_config(None) == EMPTY
    assert homes.sanitize_homes_config([1, 2]) == EMPTY


def test_valid_configuration_is_kept():
    config = {
        "homes": [{
            "id": "mine",
            "name": "Mine",
            "maxColumns": 3,
            "modules": [
                {"key": "a", "type": "projects", "span": "full"},
                {"key": "b", "type": "timeline", "span": 2},
            ],
        }],
        "defaultHomeId": "mine",
        "hiddenHomeIds": ["overview"],
        "order": ["mine", "classic"],
    }
    assert homes.sanitize_homes_config(config) == config


def test_bad_entries_are_dropped_one_by_one():
    config = {
        "homes": [
            "not a dict",
            {"id": "", "name": "No id"},
            {"id": "no-name", "name": "  "},
            {
                "id": "ok",
                "name": "  Spaced  ",
                "maxColumns": 9,
                "modules": [
                    {"key": "a", "type": "projects", "span": 0},
                    {"key": "a", "type": "timeline"},
                    {"key": "b", "type": "x", "span": True},
                    {"type": "missing-key"},
                    "nope",
                ],
            },
            {"id": "ok", "name": "Duplicate id"},
        ],
        "defaultHomeId": 3,
        "hiddenHomeIds": ["a", "a", 1, ""],
        "order": "nope",
    }
    assert homes.sanitize_homes_config(config) == {
        "homes": [{
            "id": "ok",
            "name": "Spaced",
            "maxColumns": 6,
            "modules": [
                {"key": "a", "type": "projects", "span": 1},
                {"key": "b", "type": "x", "span": 1},
            ],
        }],
        "defaultHomeId": None,
        "hiddenHomeIds": ["a"],
        "order": [],
    }


def test_unknown_module_types_survive():
    config = {"homes": [{"id": "h", "name": "H", "modules": [{"key": "k", "type": "future-module", "span": 3}]}]}
    assert homes.sanitize_homes_config(config)["homes"][0]["modules"] == [
        {"key": "k", "type": "future-module", "span": 3},
    ]


def test_module_columns_are_kept_when_valid_and_dropped_otherwise():
    modules = [
        {"key": "a", "type": "t", "column": {"index": 2, "of": 4}},
        {"key": "b", "type": "t", "column": {"index": 4, "of": 4}},
        {"key": "c", "type": "t", "column": {"index": 0, "of": 7}},
        {"key": "d", "type": "t", "column": {"index": True, "of": 3}},
        {"key": "e", "type": "t", "column": "1/3"},
        {"key": "f", "type": "t"},
    ]
    clean = homes.sanitize_homes_config({"homes": [{"id": "h", "name": "H", "modules": modules}]})
    assert clean["homes"][0]["modules"] == [
        {"key": "a", "type": "t", "span": 1, "column": {"index": 2, "of": 4}},
        {"key": "b", "type": "t", "span": 1},
        {"key": "c", "type": "t", "span": 1},
        {"key": "d", "type": "t", "span": 1},
        {"key": "e", "type": "t", "span": 1},
        {"key": "f", "type": "t", "span": 1},
    ]


def test_max_columns_is_kept_when_valid_and_unlimited_otherwise():
    raw = [3, 1, 6, 0, 7, True, "3", 2.0, None]
    config = {"homes": [{"id": f"h{i}", "name": "H", "maxColumns": value} for i, value in enumerate(raw)]}
    clean = homes.sanitize_homes_config(config)
    assert [home["maxColumns"] for home in clean["homes"]] == [3, 1, 6, 6, 6, 6, 6, 6, 6]


def test_limits_are_applied():
    config = {"homes": [
        {"id": f"h{i}", "name": "x" * 500, "modules": [{"key": f"m{j}", "type": "t"} for j in range(300)]}
        for i in range(80)
    ]}
    clean = homes.sanitize_homes_config(config)
    assert len(clean["homes"]) == homes.MAX_HOMES
    assert len(clean["homes"][0]["name"]) == homes.MAX_NAME_LENGTH
    assert len(clean["homes"][0]["modules"]) == homes.MAX_MODULES_PER_HOME


@pytest.mark.usefixtures("fresh_data_dir")
def test_read_missing_or_invalid_file_gives_the_empty_configuration():
    path = paths.get_homes_path()
    assert homes.read_homes_config() == EMPTY
    path.write_bytes(b"{not json")
    assert homes.read_homes_config() == EMPTY


@pytest.mark.usefixtures("fresh_data_dir")
def test_read_sanitizes_the_file():
    paths.get_homes_path().write_bytes(orjson.dumps({"homes": [{"id": "a", "name": "A"}], "defaultHomeId": "a"}))
    assert homes.read_homes_config() == {
        "homes": [{"id": "a", "name": "A", "maxColumns": 6, "modules": []}],
        "defaultHomeId": "a",
        "hiddenHomeIds": [],
        "order": [],
    }


def test_module_heights_are_kept_only_for_stored_level_names():
    modules = [
        {"key": "a", "type": "t", "height": "compact"},
        {"key": "b", "type": "t", "height": "xlarge"},
        {"key": "c", "type": "t", "height": "normal"},
        {"key": "d", "type": "t", "height": "Large"},
        {"key": "e", "type": "t", "height": " small"},
        {"key": "f", "type": "t", "height": 3},
        {"key": "g", "type": "future-module", "height": "large"},
    ]
    result = homes.sanitize_homes_config({"homes": [{"id": "h", "name": "H", "modules": modules}]})
    assert [module.get("height") for module in result["homes"][0]["modules"]] == [
        "compact", "xlarge", None, None, None, None, "large",
    ]


def _widget(key, bid=1, path="twicc_widget.html", **extra):
    return {"key": key, "type": "widget", "span": 1, "widget": {"bookmarkId": bid, "path": path}, **extra}


def test_widget_modules_keep_a_valid_target_and_drop_otherwise():
    bad = [
        {"key": "w1", "type": "widget", "span": 1},
        _widget("w2", bid=0), _widget("w3", bid=True), _widget("w4", bid="1"),
        _widget("w5", path="other.html"), _widget("w6", path="twicc_widgets/a/b.html"),
        _widget("w7", path="twicc_widgets/../x.html"), _widget("w8", path="twicc_widgets\\x.html"),
        _widget("w9", path="twicc_widgets/x.htm"),
        _widget("w10", path="twicc_widgets/a..b.html"), _widget("w11", path="twicc_widgets/a\\b.html"),
    ]
    good = [_widget("g1"), _widget("g2", bid=2, path="twicc_widgets/sales.html")]
    config = {"homes": [{"id": "custom-a", "name": "A", "modules": bad + good}]}
    modules = homes.sanitize_homes_config(config)["homes"][0]["modules"]
    assert [m["key"] for m in modules] == ["g1", "g2"]
    assert modules[1]["widget"] == {"bookmarkId": 2, "path": "twicc_widgets/sales.html"}


def test_a_widget_appears_once_per_home():
    config = {"homes": [{"id": "custom-a", "name": "A", "modules": [_widget("a"), _widget("b")]}]}
    assert [m["key"] for m in homes.sanitize_homes_config(config)["homes"][0]["modules"]] == ["a"]


def test_widget_field_is_ignored_on_other_types():
    config = {"homes": [{"id": "custom-a", "name": "A", "modules": [
        {"key": "t", "type": "timeline", "span": 1, "widget": {"bookmarkId": 1, "path": "twicc_widget.html"}}]}]}
    assert "widget" not in homes.sanitize_homes_config(config)["homes"][0]["modules"][0]


def test_the_board_does_not_count_toward_the_home_limit():
    custom = [{"id": f"custom-{i}", "name": "N", "modules": []} for i in range(homes.MAX_HOMES)]
    board = {"id": homes.ARTIFACTS_BOARD_HOME_ID, "name": "Artifacts", "modules": []}
    ids = [h["id"] for h in homes.sanitize_homes_config({"homes": [*custom, board]})["homes"]]
    assert homes.ARTIFACTS_BOARD_HOME_ID in ids
    assert len(ids) == homes.MAX_HOMES + 1
    extras = [{"id": f"extra-{i}", "name": "N", "modules": []} for i in range(3)]
    custom_ids = [h["id"] for h in custom]
    # The board after more than MAX_HOMES custom homes: the extras are dropped, the board is kept.
    ids = [h["id"] for h in homes.sanitize_homes_config({"homes": [*custom, *extras, board]})["homes"]]
    assert ids == [*custom_ids, homes.ARTIFACTS_BOARD_HOME_ID]
    # The board first: it takes no slot, MAX_HOMES custom homes are still kept.
    ids = [h["id"] for h in homes.sanitize_homes_config({"homes": [board, *custom, *extras]})["homes"]]
    assert ids == [homes.ARTIFACTS_BOARD_HOME_ID, *custom_ids]

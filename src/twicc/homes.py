"""
Read and sanitize the home-pages configuration (``<data_dir>/homes.json``).

The home page shows one "home": an ordered list of modules placed on an
adaptive grid. Official homes are defined in the frontend code
(``frontend/src/homes/officialHomes.js``) and are never stored. This file holds
the user's side only:

- ``homes``: the custom homes, each ``{"id", "name", "maxColumns", "modules"}``,
  where ``maxColumns`` (1 to 6) caps the number of columns of the grid and
  ``modules`` is an ordered list of ``{"key", "type", "span"}``, plus an
  optional ``"column": {"index", "of"}`` (the position the user chose: column
  ``index`` of a grid of ``of`` columns; absent = placed automatically) and an
  optional ``"height"`` (the name of a maximum-height level; absent = the
  default level, never stored; for a ``"widget"`` module the level is a fixed
  height, not a maximum). A module of type ``"widget"`` also stores
  ``"widget": {"bookmarkId", "path"}``: the bookmarked artifact (a positive
  integer id) and the widget file in its directory (``twicc_widget.html`` or
  ``twicc_widgets/<name>.html``). A widget module without a valid target is
  dropped, and each widget appears at most once per home. The board of the
  Artifacts page is the reserved home ``ARTIFACTS_BOARD_HOME_ID``: it is stored
  with the custom homes but does not count toward ``MAX_HOMES``;
- ``defaultHomeId``: the home shown when the home page opens (an official or a
  custom id, ``None`` = the frontend's built-in default);
- ``hiddenHomeIds``: homes left out of the home switcher;
- ``order``: the display order of the homes in the switcher (ids; unknown ids
  are ignored and missing ones are appended by the frontend).

The configuration is user-global config (like ``layouts.json``), synced across
devices over the websocket and written WHOLE-BLOB from the frontend (see
``UpdatesConsumer._handle_update_homes``). The backend does not know the module
types: an unknown type is kept, so a newer frontend's module survives a round
trip through an older one. Only the shape is checked, plus the target of the
``widget`` type.

Design: docs/plans/2026-12-06-home-modules-design.md and
docs/plans/2026-12-09-artifact-widgets-design.md.
"""

import orjson

from twicc.artifacts.data_store import WIDGETS_DIR_NAME
from twicc.paths import get_homes_path

MAX_HOMES = 50
MAX_MODULES_PER_HOME = 100
MAX_NAME_LENGTH = 100
MAX_ID_LENGTH = 100
FULL_SPAN = "full"
MAX_SPAN = 6
MAX_COLUMNS = 6
# The named maximum-height levels a module can store. The default level ("normal") is never stored.
HEIGHT_LEVELS = frozenset({"compact", "small", "large", "xlarge"})
# The reserved home that holds the board of the Artifacts page. Never shown in a home list.
ARTIFACTS_BOARD_HOME_ID = "twicc-artifacts-board"
# Mirror of the ids of ``OFFICIAL_HOMES`` (``frontend/src/homes/officialHomes.js``), in
# their order: ``DEFAULT_HOME_ID`` then ``COMPLETE_HOME_ID``. A drift test compares them.
DEFAULT_HOME_ID = "classic"
OFFICIAL_HOME_IDS = (DEFAULT_HOME_ID, "complete")
WIDGET_MODULE_TYPE = "widget"
SINGLE_WIDGET_PATH = "twicc_widget.html"
WIDGETS_DIR_PREFIX = f"{WIDGETS_DIR_NAME}/"
WIDGET_SUFFIX = ".html"


def _clean_id(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or len(value) > MAX_ID_LENGTH:
        return None
    return value


def _clean_span(value: object) -> int | str:
    if value == FULL_SPAN:
        return FULL_SPAN
    # bool is an int subclass: reject it explicitly.
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_SPAN:
        return value
    return 1


def _clean_height(value: object) -> str | None:
    return value if isinstance(value, str) and value in HEIGHT_LEVELS else None


def _is_int(value: object) -> bool:
    # bool is an int subclass: reject it explicitly.
    return isinstance(value, int) and not isinstance(value, bool)


def _clean_column(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    index, of = value.get("index"), value.get("of")
    if not (_is_int(of) and 1 <= of <= MAX_COLUMNS and _is_int(index) and 0 <= index < of):
        return None
    return {"index": index, "of": of}


def _is_widget_path(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if value == SINGLE_WIDGET_PATH:
        return True
    if not value.startswith(WIDGETS_DIR_PREFIX):
        return False
    name = value[len(WIDGETS_DIR_PREFIX):]
    return (
        "/" not in name
        and "\\" not in name
        and ".." not in name
        and name.endswith(WIDGET_SUFFIX)
        and len(name) > len(WIDGET_SUFFIX)
    )


def _clean_widget(value: object) -> dict | None:
    """Return the ``{"bookmarkId", "path"}`` target of a widget module, or None if invalid."""
    if not isinstance(value, dict):
        return None
    bookmark_id, path = value.get("bookmarkId"), value.get("path")
    if not (_is_int(bookmark_id) and bookmark_id > 0 and _is_widget_path(path)):
        return None
    return {"bookmarkId": bookmark_id, "path": path}


def _clean_module(module: object) -> dict | None:
    if not isinstance(module, dict):
        return None
    key = _clean_id(module.get("key"))
    module_type = _clean_id(module.get("type"))
    if key is None or module_type is None:
        return None
    widget = None
    if module_type == WIDGET_MODULE_TYPE:
        widget = _clean_widget(module.get("widget"))
        if widget is None:
            return None
    cleaned = {"key": key, "type": module_type, "span": _clean_span(module.get("span"))}
    column = _clean_column(module.get("column"))
    if column is not None:
        cleaned["column"] = column
    height = _clean_height(module.get("height"))
    if height is not None:
        cleaned["height"] = height
    if widget is not None:
        cleaned["widget"] = widget
    return cleaned


def _clean_home(home: object) -> dict | None:
    if not isinstance(home, dict):
        return None
    home_id = _clean_id(home.get("id"))
    name = home.get("name")
    if home_id is None or not isinstance(name, str) or not name.strip():
        return None
    modules: list[dict] = []
    seen_keys: set[str] = set()
    seen_widgets: set[tuple[int, str]] = set()
    raw_modules = home.get("modules")
    for raw in raw_modules if isinstance(raw_modules, list) else []:
        module = _clean_module(raw)
        if module is None or module["key"] in seen_keys:
            continue
        widget = module.get("widget")
        if widget is not None:
            target = (widget["bookmarkId"], widget["path"])
            if target in seen_widgets:
                continue
            seen_widgets.add(target)
        seen_keys.add(module["key"])
        modules.append(module)
        if len(modules) >= MAX_MODULES_PER_HOME:
            break
    max_columns = home.get("maxColumns")
    return {
        "id": home_id,
        "name": name.strip()[:MAX_NAME_LENGTH],
        "maxColumns": max_columns if _is_int(max_columns) and 1 <= max_columns <= MAX_COLUMNS else MAX_COLUMNS,
        "modules": modules,
    }


def _clean_id_list(value: object) -> list[str]:
    ids: list[str] = []
    for raw in value if isinstance(value, list) else []:
        cleaned = _clean_id(raw)
        if cleaned is not None and cleaned not in ids:
            ids.append(cleaned)
    return ids


def sanitize_homes_config(config: object) -> dict:
    """Return a well-formed copy of a homes configuration.

    Invalid entries are dropped one by one (a bad module does not drop its
    home, a bad home does not drop the others). Duplicate home ids, module
    keys and widgets of a home keep their first occurrence. The artifacts
    board does not count toward ``MAX_HOMES``.
    """
    data = config if isinstance(config, dict) else {}
    homes: list[dict] = []
    seen_ids: set[str] = set()
    custom_count = 0
    raw_homes = data.get("homes")
    for raw in raw_homes if isinstance(raw_homes, list) else []:
        if custom_count >= MAX_HOMES:
            if ARTIFACTS_BOARD_HOME_ID in seen_ids:
                break
            # The custom homes are full: only the board can still be kept.
            if not isinstance(raw, dict) or _clean_id(raw.get("id")) != ARTIFACTS_BOARD_HOME_ID:
                continue
        home = _clean_home(raw)
        if home is None or home["id"] in seen_ids:
            continue
        seen_ids.add(home["id"])
        homes.append(home)
        if home["id"] != ARTIFACTS_BOARD_HOME_ID:
            custom_count += 1
    return {
        "homes": homes,
        "defaultHomeId": _clean_id(data.get("defaultHomeId")),
        "hiddenHomeIds": _clean_id_list(data.get("hiddenHomeIds")),
        "order": _clean_id_list(data.get("order")),
    }


def resolve_default_home_id(config: dict) -> str:
    """The id of the home the home page opens, from a sanitized configuration.

    Mirrors ``resolveDefaultHomeId()`` over ``listHomes()``
    (``frontend/src/homes/homeConfig.js``): the chosen home when it exists and is
    not hidden, else the first visible home in switcher order, else the default
    official home. Never the artifacts board.
    """
    hidden = set(config["hiddenHomeIds"])
    all_ids = [*OFFICIAL_HOME_IDS, *(home["id"] for home in config["homes"] if home["id"] != ARTIFACTS_BOARD_HOME_ID)]
    wanted = config["defaultHomeId"] or DEFAULT_HOME_ID
    if wanted in all_ids and wanted not in hidden:
        return wanted
    known = set(all_ids)
    ordered = [home_id for home_id in config["order"] if home_id in known]
    listed = set(ordered)
    ordered += [home_id for home_id in all_ids if home_id not in listed]
    return next((home_id for home_id in ordered if home_id not in hidden), DEFAULT_HOME_ID)


def read_homes_config() -> dict:
    """Read the homes configuration from homes.json, sanitized.

    A missing or invalid file gives the empty configuration (no custom home,
    built-in default).
    """
    try:
        raw = orjson.loads(get_homes_path().read_bytes())
    except (FileNotFoundError, orjson.JSONDecodeError):
        raw = {}
    return sanitize_homes_config(raw)

# Artifact widgets Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A bookmarked HTML artifact can ship widgets (`twicc_widget.html`, `twicc_widgets/*.html`). The user places them on a widget board (the empty page of the Artifacts mode) and on custom homes.

**Architecture:** A widget is a home module of a new type `widget` that carries `{ bookmarkId, path }`. The board is a reserved home inside `homes.json`, so it reuses the homes store, sync, sanitizer, grid and edit mode. A widget frame is served by the bookmark route `/artifacts/<id>/<path>`, wrapped by the broker like any artifact document. The broker host treats the bookmark as the unit of consent. A path rule maps `twicc_widgets/data/…` to `data/…` on the server and in the broker host.

**Tech Stack:** Django 6 async views, pytest. Vue 3 `<script setup>`, Pinia, Web Awesome 3, `node --test` for frontend unit tests.

**Spec:** [docs/plans/2026-12-09-artifact-widgets-design.md](2026-12-09-artifact-widgets-design.md). Read it before any task. Every task implicitly includes its rules.

## Global Constraints

- Widget file names: exactly `twicc_widget.html` and `twicc_widgets/<name>.html` (direct children only), in the directory of the bookmarked HTML file.
- `<meta name="twicc-widget" content="span=2; height=small">`: `span` in `1`, `2`, `3`, `full`; `height` in `compact`, `small`, `normal`, `large`, `xlarge`. Invalid or missing values fall back to the type defaults (span `1`, height `normal`).
- Widget name: `<title>` text, else the file name without `.html`; for `twicc_widget.html`, the bookmark's name.
- Widget module: `{ key, type: "widget", span, column?, height?, widget: { bookmarkId, path } }`. `bookmarkId` is a positive integer. `path` is `twicc_widget.html` or `twicc_widgets/<name>.html` with no other `/`, no `..`, no `\`.
- Each widget (`bookmarkId` + `path`) appears at most once per home. The type `widget` may appear many times. Every other type stays once per home.
- For a widget, the height level is a **fixed** height (not a cap).
- The reserved board home id: `twicc-artifacts-board` (constant `ARTIFACTS_BOARD_HOME_ID`). Stored name: `Artifacts`. It never shows in any home list, does not count toward the 50-home limit, and keeps the 100-module limit.
- Path rule, server and broker host: `<dir>/twicc_widgets/data` and `<dir>/twicc_widgets/data/…` resolve to `<dir>/data` and `<dir>/data/…`. A document in `<dir>/twicc_widgets/` has `<dir>/` as its own directory for local files and data.
- Widget iframes exist only while their page (board or home) is shown.
- Consent unit for a bookmarked artifact and its widgets: `consentKey = "bookmark:<id>"`. Without a bookmark: today's per-document key.
- All UI text goes through i18n, in the five catalogs (`frontend/src/i18n/locales/{en,fr,de,es,pt-BR}.json`, flat keys, same position in each).
- Python: `orjson`, never `json`. `NamedTuple` for immutable data. Blocking file I/O in async views runs through `asyncio.to_thread`.
- `<checkout>` = the root of the checkout where the plan is executed (a worktree if the owner asked for one, else the main checkout). Every command starts with `cd <checkout>`; never a path of another checkout.
- Python tests: `cd <checkout> && uv run pytest <file> -q`. Frontend unit tests: `cd <checkout>/frontend && node --test <file>`.
- `frontend/src/artifact-broker/` and `frontend/src/artifact-shell/` are not HMR'd: run `cd <checkout>/frontend && npm run build` after editing them, before any manual check.
- Commits: Conventional Commit subject, a body, trailer `Co-Authored-By: Claude <model> <noreply@anthropic.com>` with the executing model's exact name. `git add` file by file. Commit only if the owner asked for commits during execution; otherwise skip the commit steps and leave the changes in the working tree. **Shared checkout:** other agents and the owner may have uncommitted changes in the same files (the locale catalogs, `src/twicc/urls.py`, `SKILLS-AND-CLI.md` and `plugin.json` are the usual ones). Before each commit, run `git diff <file>` on every file to stage; if a file holds changes this task did not make, do not stage it and tell the owner. Interactive staging (`git add -p`) is not available. Never revert or overwrite those changes.

## Review Focus

1. **Bookmark list not loaded or failed to load** while a home with widgets is written: no widget module may be dropped. Pinned by the store test in Task 5 ("never prunes before a successful snapshot").
2. **Two widget frames of one bookmark call the same new host at load**: one prompt, one answer for both. Pinned by Task 6 ("shares one gate across hosts with the same consentKey").
3. **The user leaves the page while a prompt is open**: teardown must not record a denial nor remember a refusal. Pinned by Task 6 ("dismiss neither records nor remembers") and the updated lifecycle tests.
4. **A widget in `twicc_widgets/` writes `data/x.json` and loads `<img src="data/y.png">`**: both hit `<dir>/data/`, on the bookmark route and on the standalone route. Pinned by Task 1 tests.
5. **A move on the board while the filter hides some widgets**: hidden widgets keep their stored index and column. Pinned by Task 5 ("a move keeps the places of modules the page does not show").

---

## File map

| File | Change | Role |
| --- | --- | --- |
| `src/twicc/artifacts/data_store.py` | Modify | `remap_widget_data_path`, `widget_document_dir` |
| `src/twicc/views.py` | Modify | Apply the path rule in `file_raw`, `standalone_file_raw`, `artifact_serve`, `_doc_dir_from_header`; wrap sibling HTML documents in `artifact_serve`; new view `artifact_bookmark_widgets` |
| `src/twicc/urls.py` | Modify | Route `api/artifact-bookmarks/widgets/` |
| `src/twicc/artifacts/widgets.py` | Create | Widget discovery and head parsing |
| `src/twicc/homes.py` | Modify | `widget` field, board exempt from the home limit, duplicate widgets dropped |
| `tests/test_artifact_data_writes.py` | Modify | Path rule tests |
| `tests/test_artifact_widgets.py` | Create | Discovery and endpoint tests |
| `tests/test_homes.py` | Modify | Sanitizer tests |
| `frontend/src/homes/officialHomes.js` | Modify | `ARTIFACTS_BOARD_HOME_ID` |
| `frontend/src/homes/homeConfig.js` | Modify | Mirror of the sanitizer, board excluded from `listHomes`, `widgetIdentity`, `dropDanglingWidgets` |
| `frontend/src/homes/moduleRegistry.js` | Modify | Type `widget` (`multiple`, `moduleProp`, `fixedHeight`) |
| `frontend/src/stores/homes.js` | Modify | `ensureBoard`, `addWidgetModule`, `arrangeModules` predicate, pruning |
| `frontend/src/stores/data.js` | Modify | `artifactBookmarksSnapshotReceived` |
| `frontend/src/main.js` | Modify | Wire the known-bookmark provider of the homes store |
| `frontend/src/stores/artifactWidgets.js` | Create | Batched discovery cache |
| `frontend/src/artifact-broker/host.js` | Modify | Widget base dir, data mapping, `consentKey`, shared gates, session denials, `dismiss` |
| `frontend/src/composables/useArtifactBroker.js` | Modify | Teardown settles `dismiss` |
| `frontend/src/components/files/FilePane.vue`, `frontend/src/artifact-shell/ArtifactShellApp.vue` | Modify | Pass `consentKey` |
| `frontend/src/components/artifacts/ArtifactBrokerPrompt.vue` | Modify | Optional `source` line |
| `frontend/src/composables/useWidgetPromptQueue.js` | Create | One prompt at a time per page |
| `frontend/src/components/home/HomeModuleHost.vue`, `HomeModuleGrid.vue` | Modify | Pass `module`, per-module labels, span for a new module, drag state, frame geometry |
| `frontend/src/components/home/modules/ArtifactWidgetModule.vue` | Create | The widget module |
| `frontend/src/homes/gridColumns.js` | Modify | Injection keys `HOME_GRID_EDITING`, `HOME_FRAME_CLIP`, next to `HOME_GRID_COLUMNS` |
| `frontend/src/stores/framePool.js` | Modify | Host flag becomes a counter |
| `frontend/src/components/artifacts/ArtifactWidgetPickerDialog.vue` | Create | "Add a widget" dialog |
| `frontend/src/components/home/HomeEditBar.vue` | Create | Edit bar shared by the home and the board |
| `frontend/src/views/HomeView.vue` | Modify | Use `HomeEditBar`, widget entry, `FrameHost`, prompt queue |
| `frontend/src/components/artifacts/ArtifactWidgetBoard.vue` | Create | The board |
| `frontend/src/views/ArtifactsBrowserView.vue`, `frontend/src/views/ProjectView.vue` | Modify | Board mount, re-click toggle |
| `frontend/public/help/artifact-widgets.md` + `fr/`, `de/`, `es/`, `pt-BR/` | Create | Help page |
| `frontend/src/stores/contentMetadata.js` | Modify | Register the help page |
| `src/twicc/agent/plugin/twicc/skills/twicc-artifact-authoring/html.md`, `SKILL.md`, `.claude-plugin/plugin.json` | Modify | Agent docs, version bump |

---

### Task 1: Server path rule for widget data and widget documents

**Files:**
- Modify: `src/twicc/artifacts/data_store.py`
- Modify: `src/twicc/views.py` (`_doc_dir_from_header` ~2772, `file_raw` ~2840-2880, `standalone_file_raw` ~2964-3030, `artifact_serve` ~4956-5050)
- Test: `tests/test_artifact_data_writes.py`

**Interfaces:**
- Produces: `remap_widget_data_path(path: str) -> str` and `widget_document_dir(doc_dir: str) -> str` in `twicc.artifacts.data_store`.

- [ ] **Step 1: Write the failing tests** in `tests/test_artifact_data_writes.py`, reusing the existing fixtures (`client`, `artifact`, `bookmark`, `_url`, `_bm_headers`):

```python
def test_remap_widget_data_path():
    from twicc.artifacts.data_store import remap_widget_data_path as r
    assert r("/a/demo/twicc_widgets/data/x.json") == "/a/demo/data/x.json"
    assert r("/a/demo/twicc_widgets/data") == "/a/demo/data"
    assert r("/a/demo/twicc_widgets/sales.html") == "/a/demo/twicc_widgets/sales.html"
    assert r("/a/demo/data/x.json") == "/a/demo/data/x.json"
    assert r("/a/demo/twicc_widgets/database.json") == "/a/demo/twicc_widgets/database.json"

def test_widget_document_dir():
    from twicc.artifacts.data_store import widget_document_dir as d
    assert d("/a/demo/twicc_widgets") == "/a/demo"
    assert d("/a/demo") == "/a/demo"

def test_standalone_widget_doc_writes_the_artifact_data(client, artifact):
    (artifact["doc_dir"] / "twicc_widgets").mkdir()
    root = _b64(str(artifact["root"]))
    doc = f"/api/file-raw/{root}{artifact['doc_dir']}/twicc_widgets/sales.html"
    url = f"/api/file-raw/{root}{artifact['doc_dir']}/twicc_widgets/data/x.json"
    resp = _run(client.put(url, b"{}", headers={"x-twicc-artifact-doc": doc}))
    assert resp.status_code == 200
    assert (artifact["doc_dir"] / "data" / "x.json").read_bytes() == b"{}"
    assert not (artifact["doc_dir"] / "twicc_widgets" / "data").exists()

def test_standalone_plain_get_of_widget_data_reads_the_artifact_data(client, artifact):
    (artifact["doc_dir"] / "data").mkdir()
    (artifact["doc_dir"] / "data" / "y.png").write_bytes(b"png")
    url = f"/api/file-raw/{_b64(str(artifact['root']))}{artifact['doc_dir']}/twicc_widgets/data/y.png"
    resp = _run(client.get(url))
    assert resp.status_code == 200

def test_bookmark_route_widget_writes_the_bookmark_data(client, bookmark, artifacts_root):
    headers = {"x-twicc-artifact-doc": f"/artifacts/{bookmark.id}/twicc_widgets/sales.html"}
    resp = _run(client.put(f"/artifacts/{bookmark.id}/twicc_widgets/data/x.json", b"1", headers=headers))
    assert resp.status_code == 200
    assert (artifacts_root / bookmark.session_id / "demo" / "data" / "x.json").read_bytes() == b"1"

def test_bookmark_route_serves_a_sibling_html_document_wrapped(client, bookmark, artifacts_root):
    widget = artifacts_root / bookmark.session_id / "demo" / "twicc_widget.html"
    widget.write_bytes(b"<html><head></head><body>w</body></html>")
    resp = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widget.html", headers={"sec-fetch-dest": "iframe"}))
    assert resp.status_code == 200
    assert "Content-Security-Policy" in resp
    assert b"artifact-broker-shim.js" in resp.content
    raw = _run(client.get(f"/artifacts/{bookmark.id}/twicc_widget.html"))
    assert "Content-Security-Policy" not in raw
```

Add three more tests in the same style:
- **Project route** (like `test_project_route_put_creates_file`): doc `<doc_dir>/twicc_widgets/sales.html`, target `<doc_dir>/twicc_widgets/data/x.json`; the file lands in `<doc_dir>/data/x.json`.
- **Bookmark of the widget file itself**: an `ArtifactBookmark` with `relative_path="demo/twicc_widgets/sales.html"` (file created); `PUT /artifacts/<id>/data/x.json` with header `/artifacts/<id>/__twicc_doc__` → 200, the file lands in `<session>/demo/data/x.json`; `GET /artifacts/<id>/data/` with the header lists it.
- **Bookmark at the artifacts root**: `relative_path="index.html"`; `PUT /artifacts/<id>/twicc_widgets/data/x.json` with header `/artifacts/<id>/twicc_widgets/s.html` → 200, the file lands in `<session>/data/x.json`, and `<session>/twicc_widgets/data` does not exist.
- **Nothing outside `data/`**: with header `/artifacts/<id>/twicc_widgets/s.html`, `PUT /artifacts/<id>/twicc_widgets/x.json` → 403 and `PUT /artifacts/<id>/other.txt` → 403.
- **Symlink escape stays closed**: `<session>/demo/data` is a symlink to a directory outside the artifacts dir holding `secret.txt`; `GET /artifacts/<id>/twicc_widgets/data/secret.txt` → 404, exactly like `GET /artifacts/<id>/data/secret.txt`.

- [ ] **Step 2: Run the tests to verify they fail**

Run: `cd <checkout> && uv run pytest tests/test_artifact_data_writes.py -q`
Expected: the new tests FAIL (import error, then 403/404 or missing CSP).

- [ ] **Step 3: Implement**
  - `remap_widget_data_path(path)`: replace the first `/twicc_widgets/data/` segment pair with `/data/`; a path ending in `/twicc_widgets/data` ends in `/data`. Segment-exact: `database.json` is untouched. Pure string work on the normalized path.
  - `widget_document_dir(doc_dir)`: the parent when `os.path.basename(doc_dir) == "twicc_widgets"`, else `doc_dir`.
  - Both helpers work on **absolute** paths only.
  - `_doc_dir_from_header`: return `widget_document_dir(<current result>)`.
  - `file_raw` and `standalone_file_raw`: apply `remap_widget_data_path` to `normalized` (absolute) right after `_normalize_raw_filepath`, before every validation, dispatch and serve.
  - `artifact_serve`:
    - `doc_dir_fs = widget_document_dir(os.path.dirname(abs_root))` (a bookmark of a widget file itself uses its artifact directory).
    - Apply `remap_widget_data_path` to the **absolute** result of `confined_artifact_path(...)`, in both the data branch (`target`) and the raw sibling branch (`abs_path`). Never to the relative joined path: for a bookmark at the session artifacts root, that path has no leading `/`.
    - **Confine again after the remap**: `confined_artifact_path(bookmark.session_id, remapped)` (it accepts an absolute path and re-runs `realpath` + the prefix check). The remap changes the path after the first check; without this, a symlinked `<dir>/data` would escape the artifacts dir through `…/twicc_widgets/data/…`. `file_raw` and `standalone_file_raw` are safe because they remap before their own checks.
    - In the raw sibling branch, set `as_document = is_artifact_document_request(request.headers.get("Sec-Fetch-Dest"))` instead of `False` (the HTML check stays inside `_serve_artifact_file`).

- [ ] **Step 4: Run the tests to verify they pass**

Run: `cd <checkout> && uv run pytest tests/test_artifact_data_writes.py tests/test_artifact_data_store.py tests/test_artifact_broker_html.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twicc/artifacts/data_store.py src/twicc/views.py tests/test_artifact_data_writes.py
git commit -m "feat(artifacts): map twicc_widgets data to the artifact data store"
```

---

### Task 2: Widget discovery and its endpoint

**Files:**
- Create: `src/twicc/artifacts/widgets.py`
- Modify: `src/twicc/views.py` (new view next to `artifact_bookmark_list`), `src/twicc/urls.py` (before `api/artifact-bookmarks/<int:bookmark_id>/`)
- Test: `tests/test_artifact_widgets.py`

**Interfaces:**
- Produces:
  - `class WidgetInfo(NamedTuple): path: str; name: str; span: int | str | None; height: str | None`
  - `parse_widget_head(html: bytes) -> tuple[str | None, int | str | None, str | None]` (title, span, height)
  - `discover_widgets(bookmark_file: str, bookmark_name: str) -> list[WidgetInfo]`
  - `GET /api/artifact-bookmarks/widgets/?ids=1,2` → `{"widgets": {"1": [{"path", "name", "span", "height"}], "2": []}}`. Unknown ids are absent. Non-numeric ids → 400. More than 200 ids → 400.

- [ ] **Step 1: Write the failing tests** (`tests/test_artifact_widgets.py`, `pytestmark = pytest.mark.django_db(transaction=True)`, fixtures copied from `tests/test_artifact_data_writes.py`: `client`, `project`, `session`, `artifacts_root`, `bookmark`):

```python
def test_parse_head_reads_title_and_meta():
    html = b'<html><head><title> Sales </title><meta name="twicc-widget" content="span=2; height=small"></head></html>'
    assert parse_widget_head(html) == ("Sales", 2, "small")

def test_parse_head_invalid_values_are_none():
    html = b'<head><meta name="twicc-widget" content="span=9; height=huge"></head>'
    assert parse_widget_head(html) == (None, None, None)

def test_parse_head_full_span_and_normal_height():
    html = b'<meta name="twicc-widget" content="height=normal;span=full">'
    assert parse_widget_head(html) == (None, "full", "normal")

def test_discover_lists_both_forms_sorted(tmp_path):
    (tmp_path / "index.html").write_bytes(b"<title>App</title>")
    (tmp_path / "twicc_widget.html").write_bytes(b"<p>no title</p>")
    (tmp_path / "twicc_widgets").mkdir()
    (tmp_path / "twicc_widgets" / "b.html").write_bytes(b"<title>Bee</title>")
    (tmp_path / "twicc_widgets" / "a.html").write_bytes(b"")
    (tmp_path / "twicc_widgets" / "notes.txt").write_bytes(b"")
    (tmp_path / "twicc_widgets" / "sub").mkdir()
    (tmp_path / "twicc_widgets" / "sub" / "c.html").write_bytes(b"")
    result = discover_widgets(str(tmp_path / "index.html"), "My app")
    assert [(w.path, w.name) for w in result] == [
        ("twicc_widget.html", "My app"),
        ("twicc_widgets/a.html", "a"),
        ("twicc_widgets/b.html", "Bee"),
    ]

def test_discover_excludes_the_bookmarked_file_and_non_html(tmp_path):
    (tmp_path / "twicc_widget.html").write_bytes(b"")
    assert discover_widgets(str(tmp_path / "twicc_widget.html"), "x") == []
    (tmp_path / "doc.pdf").write_bytes(b"")
    assert discover_widgets(str(tmp_path / "doc.pdf"), "x") == []

def test_endpoint_returns_widgets_per_bookmark(client, bookmark, artifacts_root):
    (artifacts_root / bookmark.session_id / "demo" / "twicc_widget.html").write_bytes(b"<title>W</title>")
    resp = _run(client.get(f"/api/artifact-bookmarks/widgets/?ids={bookmark.id},999999"))
    assert resp.status_code == 200
    assert orjson.loads(resp.content) == {"widgets": {str(bookmark.id): [
        {"path": "twicc_widget.html", "name": "W", "span": None, "height": None}]}}

def test_endpoint_rejects_bad_ids(client):
    assert _run(client.get("/api/artifact-bookmarks/widgets/?ids=a")).status_code == 400
    ids = ",".join(str(i) for i in range(1, 202))
    assert _run(client.get(f"/api/artifact-bookmarks/widgets/?ids={ids}")).status_code == 400
```

- [ ] **Step 2: Run to verify failure**

Run: `cd <checkout> && uv run pytest tests/test_artifact_widgets.py -q`
Expected: FAIL (module not found).

- [ ] **Step 3: Implement**
  - `parse_widget_head`: read at most the first 64 KiB; parse with a `html.parser.HTMLParser` subclass (no regex on the body). Title: stripped text of the first `<title>`, `None` when empty. Meta: the first `<meta name="twicc-widget">`; split `content` on `;`, then `key=value`, trimmed, case-sensitive keys. Valid spans: `1`, `2`, `3` (as int) and `"full"`. Valid heights: `homes.HEIGHT_LEVELS | {"normal"}`.
  - `discover_widgets`: return `[]` unless the bookmarked file ends in `.html`/`.htm` (case-insensitive). Candidates: `<dir>/twicc_widget.html`, then `<dir>/twicc_widgets/*.html` regular files sorted by name, excluding the bookmarked file itself. Name rule from Global Constraints. Each file is read once (head only).
  - View `artifact_bookmark_widgets(request)`: GET only. Parse `ids`. One query `ArtifactBookmark.objects.filter(id__in=ids)`. For each, `confined_artifact_path(session_id, relative_path)`; `None` → `[]`. Run all discovery in one `asyncio.to_thread` call. Serialize `WidgetInfo._asdict()`.

- [ ] **Step 4: Run to verify pass**

Run: `cd <checkout> && uv run pytest tests/test_artifact_widgets.py -q`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twicc/artifacts/widgets.py src/twicc/views.py src/twicc/urls.py tests/test_artifact_widgets.py
git commit -m "feat(artifacts): discover the widgets of a bookmark"
```

---

### Task 3: Backend sanitizer for widget modules and the board

**Files:**
- Modify: `src/twicc/homes.py`
- Test: `tests/test_homes.py`

**Interfaces:**
- Produces: `ARTIFACTS_BOARD_HOME_ID = "twicc-artifacts-board"` in `twicc.homes`.

- [ ] **Step 1: Write the failing tests**

```python
def _widget(key, bid=1, path="twicc_widget.html", **extra):
    return {"key": key, "type": "widget", "span": 1, "widget": {"bookmarkId": bid, "path": path}, **extra}

def test_widget_modules_keep_a_valid_target_and_drop_otherwise():
    bad = [
        {"key": "w1", "type": "widget", "span": 1},
        _widget("w2", bid=0), _widget("w3", bid=True), _widget("w4", bid="1"),
        _widget("w5", path="other.html"), _widget("w6", path="twicc_widgets/a/b.html"),
        _widget("w7", path="twicc_widgets/../x.html"), _widget("w8", path="twicc_widgets\\x.html"),
        _widget("w9", path="twicc_widgets/x.htm"),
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
```

- [ ] **Step 2: Run to verify failure** — `cd <checkout> && uv run pytest tests/test_homes.py -q`. Expected: new tests FAIL.

- [ ] **Step 3: Implement** in `homes.py`: `_clean_widget(value) -> dict | None` (rules of Global Constraints; regex-free path check: `path == "twicc_widget.html"` or `path.startswith("twicc_widgets/")`, rest has no `/`, no `\`, not `..`, non-empty stem, ends in `.html`). `_clean_module`: for `type == "widget"`, a `None` target drops the module, else store `widget`. `_clean_home`: drop a widget module whose `(bookmarkId, path)` was already seen. `sanitize_homes_config`: the `MAX_HOMES` cut counts only homes whose id is not `ARTIFACTS_BOARD_HOME_ID`. Update the module docstring.

- [ ] **Step 4: Run to verify pass** — same command. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/twicc/homes.py tests/test_homes.py
git commit -m "feat(homes): store widget modules and the artifacts board"
```

---

### Task 4: Frontend config mirror and the widget module type

**Files:**
- Modify: `frontend/src/homes/officialHomes.js`, `frontend/src/homes/homeConfig.js`, `frontend/src/homes/moduleRegistry.js`
- Test: `frontend/src/homes/homeConfig.test.js`

**Interfaces:**
- Produces:
  - `ARTIFACTS_BOARD_HOME_ID = 'twicc-artifacts-board'` (`officialHomes.js`).
  - `cleanWidget(value) -> { bookmarkId: number, path: string } | null` and `widgetIdentity(module) -> string | null` (`"<bookmarkId>:<path>"`) in `homeConfig.js`.
  - `dropDanglingWidgets(modules, knownBookmarkIds: Set<string> | null) -> modules`: returns `modules` unchanged when `knownBookmarkIds` is `null`; else drops widget modules whose `String(bookmarkId)` is not in the set.
  - Registry entry `{ type: 'widget', icon: 'puzzle-piece', spans: ALL_SPANS, defaultSpan: 1, height: true, fixedHeight: true, multiple: true, moduleProp: true, placeholderHeight: 61.5, load: () => import('../components/home/modules/ArtifactWidgetModule.vue') }`. `placeholderHeight` 61.5 = the largest level (60) + the title allowance: the nominal height is then always `level + 1.5`, so the grid weight follows the fixed height without grid changes.

- [ ] **Step 1: Write the failing tests** (append to `homeConfig.test.js`, same `node:test` style):

```js
test('widget modules keep a valid target, once per home', () => {
    const w = (key, bookmarkId, path) => ({ key, type: 'widget', span: 1, widget: { bookmarkId, path } })
    const config = normalizeHomesConfig({ homes: [{ id: 'custom-a', name: 'A', modules: [
        w('a', 1, 'twicc_widget.html'), w('b', 1, 'twicc_widget.html'), w('c', 0, 'twicc_widget.html'),
        w('d', 2, 'twicc_widgets/x/y.html'), { key: 'e', type: 'widget', span: 1 }, w('f', 2, 'twicc_widgets/s.html'),
    ] }] })
    assert.deepEqual(config.homes[0].modules.map((m) => m.key), ['a', 'f'])
    assert.deepEqual(config.homes[0].modules[1].widget, { bookmarkId: 2, path: 'twicc_widgets/s.html' })
})

test('the artifacts board is never listed as a home', () => {
    const config = normalizeHomesConfig({ homes: [{ id: ARTIFACTS_BOARD_HOME_ID, name: 'Artifacts', modules: [] }] })
    assert.equal(listHomes(config, (k) => k).some((home) => home.id === ARTIFACTS_BOARD_HOME_ID), false)
})

test('dangling widgets are dropped only with a known bookmark set', () => {
    const modules = [{ key: 'a', type: 'widget', span: 1, widget: { bookmarkId: 1, path: 'twicc_widget.html' } },
        { key: 't', type: 'timeline', span: 1 }]
    assert.equal(dropDanglingWidgets(modules, null), modules)
    assert.deepEqual(dropDanglingWidgets(modules, new Set(['2'])).map((m) => m.key), ['t'])
    assert.deepEqual(dropDanglingWidgets(modules, new Set(['1'])).map((m) => m.key), ['a', 't'])
})
```

Also update the existing test of `homeConfig.test.js` (~142-144) that asserts the complete home holds every type of `HOME_MODULE_TYPES`: it must exclude `widget` (spec: the complete home never holds a widget).

- [ ] **Step 2: Run to verify failure** — `cd <checkout>/frontend && node --test src/homes/homeConfig.test.js`. Expected: FAIL.

- [ ] **Step 3: Implement** the interfaces above. Create `frontend/src/components/home/modules/ArtifactWidgetModule.vue` as a stub (`<template><div></div></template>` with a `module` prop) so the registry's static `import()` resolves and `npm run build` passes from this task on; Task 9 fills it. `cloneModules` keeps `widget` (via `cleanWidget`) on `widget` modules only, drops a `widget` module without a valid target, and drops a repeated `widgetIdentity`. `listHomes` and `visibleHomes` never include `ARTIFACTS_BOARD_HOME_ID`; `resolveDefaultHomeId` cannot return it. Add the `home.modules.widget.label` i18n key ("Widget") to the five catalogs.

- [ ] **Step 4: Run to verify pass** — `cd <checkout>/frontend && node --test src/homes/`. Expected: PASS (all homes tests).

- [ ] **Step 5: Commit**

```bash
git add frontend/src/homes/officialHomes.js frontend/src/homes/homeConfig.js frontend/src/homes/moduleRegistry.js frontend/src/homes/homeConfig.test.js frontend/src/components/home/modules/ArtifactWidgetModule.vue frontend/src/i18n/locales/*.json
git commit -m "feat(homes): add the widget module type to the frontend config"
```

---

### Task 5: Homes store actions for widgets and the board

**Files:**
- Modify: `frontend/src/stores/homes.js`, `frontend/src/stores/data.js`
- Test: `frontend/src/stores/homes.test.js`

**Interfaces:**
- Consumes: Task 4 helpers.
- Produces:
  - `data.js` state `artifactBookmarksSnapshotReceived: false`, set to `true` only in `setArtifactBookmarks`.
  - `homes` getter `board` → the stored board home or `null`.
  - `ensureBoard() -> string` (creates `{ id: ARTIFACTS_BOARD_HOME_ID, name: 'Artifacts', maxColumns: MAX_COLUMNS, modules: [] }` if absent; returns the id).
  - `addWidgetModule(homeId, { bookmarkId, path }, { span = 1, height = null, column = null, columns = null } = {}) -> string | null` (null when that widget is already in the home).
  - `arrangeModules(id, entries, isShown = (module) => !!getHomeModuleType(module.type))`: modules for which `isShown` is false keep their index, like unknown types today.
  - `setKnownBookmarkIdsProvider(fn: () => Set<string> | null)` exported from `homes.js` (module-level, default `() => null`). `homes.js` does not import `data.js`: that store pulls most of the app, and `homes.test.js` runs under plain `node --test`. `frontend/src/main.js` calls it once after Pinia is installed with `() => (dataStore.artifactBookmarksSnapshotReceived ? new Set(Object.keys(dataStore.artifactBookmarks)) : null)`.
  - `_updateCustom` prunes with `dropDanglingWidgets(modules, provider())`.

- [ ] **Step 1: Write the failing tests** (append to `homes.test.js`; `known(ids)` is a test helper calling `setKnownBookmarkIdsProvider(() => new Set(ids.map(String)))`, `unknown()` sets `() => null`; reset to `() => null` in `context.after`):

```js
test('the board is created on demand and never listed', (context) => {
    const { store } = setup(context)
    assert.equal(store.board, null)
    const id = store.ensureBoard()
    assert.equal(id, ARTIFACTS_BOARD_HOME_ID)
    assert.equal(store.ensureBoard(), id)
    assert.equal(store.allHomes.some((home) => home.id === id), false)
})

test('a widget is added once per home with its declared size', (context) => {
    const { store } = setup(context)
    known([5])
    const id = store.ensureBoard()
    const key = store.addWidgetModule(id, { bookmarkId: 5, path: 'twicc_widget.html' }, { span: 2, height: 'small' })
    assert.ok(key)
    assert.equal(store.addWidgetModule(id, { bookmarkId: 5, path: 'twicc_widget.html' }), null)
    assert.deepEqual(store.board.modules.map(({ type, span, height }) => ({ type, span, height })),
        [{ type: 'widget', span: 2, height: 'small' }])
})

test('never prunes before a successful snapshot, prunes after', (context) => {
    const { store } = setup(context)
    unknown()
    const id = store.ensureBoard()
    store.addWidgetModule(id, { bookmarkId: 7, path: 'twicc_widget.html' })
    store.setModuleSpan(id, store.board.modules[0].key, 2)
    assert.equal(store.board.modules.length, 1)
    known([])
    store.setHomeMaxColumns(id, 3)
    assert.equal(store.board.modules.length, 0)
})

test('a move keeps the places of modules the page does not show', (context) => {
    const { store } = setup(context)
    known([1, 2, 3])
    const id = store.ensureBoard()
    const a = store.addWidgetModule(id, { bookmarkId: 1, path: 'twicc_widget.html' })
    const hidden = store.addWidgetModule(id, { bookmarkId: 2, path: 'twicc_widget.html' })
    const c = store.addWidgetModule(id, { bookmarkId: 3, path: 'twicc_widget.html' })
    const isShown = (module) => module.key !== hidden
    store.arrangeModules(id, [{ key: c, column: null }, { key: a, column: null }], isShown)
    assert.deepEqual(store.board.modules.map((m) => m.key), [c, hidden, a])
})
```

- [ ] **Step 2: Run to verify failure** — `cd <checkout>/frontend && node --test src/stores/homes.test.js`. Expected: FAIL.

- [ ] **Step 3: Implement.** `ensureBoard` commits through `_commit` like `createHome`, without touching `order`. Add `artifactBookmarksSnapshotReceived` to `data.js` (state + set in `setArtifactBookmarks` only; `loadArtifactBookmarks`'s `finally` does not set it). Wire the provider in `frontend/src/main.js`.

- [ ] **Step 4: Run to verify pass** — same command, plus `node --test src/homes/`. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/stores/homes.js frontend/src/stores/data.js frontend/src/stores/homes.test.js frontend/src/main.js
git commit -m "feat(homes): board and widget actions in the homes store"
```

---

### Task 6: Broker host — widget paths, bookmark consent, dismiss

**Files:**
- Modify: `frontend/src/artifact-broker/host.js`, `frontend/src/composables/useArtifactBroker.js`, `frontend/src/components/files/FilePane.vue` (broker config ~408), `frontend/src/artifact-shell/ArtifactShellApp.vue` (broker config ~62)
- Modify: `frontend/src/inline-artifacts/brokerLifecycle.test.js`
- Create: `frontend/src/artifact-broker/host.test.js`

**Interfaces:**
- Produces:
  - `artifactBaseDir(documentUrl: string) -> string` (exported from `host.js`): `new URL('.', documentUrl).href`, or its parent when that directory's last segment is `twicc_widgets`.
  - `createBrokerHost` option `consentKey?: string`. When given, it keys `sessionGrants`, the **per-host shared decision**, the session denials and `hostBookmarkGetters`.
  - Shared decision: module-level `sharedDecisions: Map<"<consentKey>|<hostKey>", { decision: Promise<string>, settle(d), participants: Set<AbortController> }>`. Every host that needs that host key **joins** the entry and shows the prompt **through its own `showPrompt`**, passing `{ signal }` (an `AbortSignal`). The first **user** answer (`'session'`, `'forever'` or `'deny'`) from any participant settles the entry and aborts the other participants' prompts; every waiting request then follows that one answer. A participant's `'dismiss'` (teardown, reload, removal) is not an answer: it only removes that participant, whose own waiting requests reject; the other participants' prompts stay. The entry is dropped, without settling the others, when its last participant leaves. Reason: a joiner never waits on a prompt that only a hidden view shows (a `v-show`-hidden session Artifacts tab keeps its broker bound). On one page, the page queue (Task 7) shows the participants' prompts one at a time; once one is answered, the others are withdrawn.
  - `showPrompt(target, { signal } = {})`: `createArtifactBrokerBinding`'s `showPrompt` accepts the signal; on abort, it removes the prompt from its pending list and resolves `'dismiss'` (the host ignores answers after the entry is settled). The serialization chain (`gateChain`) stays **per host instance**, as today: a prompt left pending in a hidden view (a KeepAlive'd session Artifacts tab) must never block another view's prompts. One dialog at a time per page comes from the page queue (Task 7). Without `consentKey`: `artifactKeyFor(documentUrl)` as today, per-instance pending map, no session denials.
  - Prompt decision `'dismiss'`: rejects the waiting requests like `'deny'`, calls neither `onDenied` nor records a session denial.
  - **Only explicit grants grant.** The network gate grants on `'session'` or `'forever'` only; the data-write gate grants on `'session'` only. Any other value (`'deny'`, `'dismiss'`, anything unknown) refuses. Today any non-`'deny'` value grants: that must not survive.
  - Session denial (only with `consentKey`): after a user `'deny'`, a later request to that host key throws `denied by user` without a prompt until the page reloads. It is checked twice: before the preflight, and again inside the gate's serialized run (next to the existing "approved while we waited" check), so a request already in its preflight when the user denies does not prompt again. A later "Forever" in the bookmark dialog does not clear it (accepted: it ends at reload).
  - `createArtifactBrokerBinding` teardown and stale-epoch prompts settle `'dismiss'` instead of `'deny'`.

- [ ] **Step 1: Write the failing tests** in `host.test.js`. Stub `globalThis.fetch` and `globalThis.location = { origin: 'http://twicc' }`; the preflight stub answers `{ target: { ip: '1.2.3.4', kind: 'public' } }` and the fetch stub `{ status: 200, headers: {} }`. A `showPrompt` spy records calls and resolves on demand.

```js
test('a widget document uses its artifact directory', () => {
    assert.equal(artifactBaseDir('http://twicc/artifacts/4/twicc_widgets/s.html'), 'http://twicc/artifacts/4/')
    assert.equal(artifactBaseDir('http://twicc/artifacts/4/index.html'), 'http://twicc/artifacts/4/')
})

test('a widget reads the artifact files and writes data/ without a prompt', async () => { /* proxyFetch GET ../app.js and PUT twicc_widgets/data/x.json → no showPrompt call, hostDirectFetch used, doc header = widget pathname */ })

test('hosts with the same consentKey share one decision per host', async () => {
    // two hosts, consentKey 'bookmark:4', different documentUrl, each with its own showPrompt spy;
    // both proxyFetch https://api.example/x → each spy is called once; answering 'session' on host B's
    // prompt resolves both requests, and host A's prompt signal is aborted
})

test('a dismissed participant does not settle the others', async () => {
    // hosts A and B join the same host key; A's prompt resolves 'dismiss' (teardown)
    // → A's request rejects; B's prompt is not aborted; B's 'session' answer resolves B's request
})

test('a joiner still gets a prompt when the first prompt is never answered', async () => {
    // host A's showPrompt never resolves (a hidden view); host B joins the same host key
    // → host B's showPrompt is called; its answer settles both requests
})

test('a session grant covers every document of the bookmark', async () => { /* grant via host A, host B passes without prompt */ })

test('deny is remembered for the bookmark until reload, once recorded', async () => {
    // onDenied called once; a second request (host A or B) rejects with no new prompt
})

test('dismiss neither records nor remembers', async () => {
    // showPrompt resolves 'dismiss' → request rejects, onDenied not called, next request prompts again
})

test('without consentKey a deny re-asks as today', async () => { /* second request prompts again */ })

test('a dismissed data-write prompt grants nothing', async () => {
    // inArtifactsRoot: false; showPrompt resolves 'dismiss' for the data-write prompt
    // → the PUT rejects; a second PUT prompts again (no tab grant was stored)
})

test('a deny during another request preflight does not prompt again', async () => {
    // request 1 reaches the prompt; request 2 (same host, same consentKey) is held in its preflight stub;
    // answer 'deny' to request 1, then release request 2's preflight → it rejects with no second prompt
})
```

Write each body with concrete assertions as in the comments. The module-level maps persist across tests: give each test its own `consentKey` and `documentUrl`.

- [ ] **Step 2: Run to verify failure** — `cd <checkout>/frontend && node --test src/artifact-broker/host.test.js`. Expected: FAIL.

- [ ] **Step 3: Implement** in `host.js`: `ownDir = artifactBaseDir(documentUrl)`; data dir test accepts `ownDir + 'data/'` and `ownDir + 'twicc_widgets/data/'`; module-level `sharedDecisions` (see Interfaces) and `sessionDenials = new Map()` (`consentKey -> Set<hostKey>`); the session-denial check runs right after the persisted-deny check and again inside the gate run. In `FilePane.vue`, `getDataDirLabel` applies the same directory rule: when the document's folder is `twicc_widgets`, the label is its parent folder + `data/`. In `useArtifactBroker.js`, teardown and stale `showPrompt` settle `'dismiss'`, and `showPrompt` honours the `signal` (see Interfaces); add a binding test in `brokerLifecycle.test.js`: an aborted signal removes the prompt from `brokerPrompt` and resolves `'dismiss'`. `ArtifactBrokerPrompt` still emits `'deny'` on a user close (no change). In `FilePane.vue`, pass `consentKey: artifactBookmark.value ? \`bookmark:${artifactBookmark.value.id}\` : undefined` (read once per bind; not part of the binding identity). In `ArtifactShellApp.vue`, pass `consentKey: props.mode !== 'share' && props.bookmarkId != null ? \`bookmark:${props.bookmarkId}\` : undefined`.

- [ ] **Step 4: Update the lifecycle tests.** In `brokerLifecycle.test.js`, apply one rule to every `'deny'` assertion: a promise settled by `dispose()`, `f.dispose()` or a rebind (new binding identity) becomes `'dismiss'`; a promise settled by a user close (`f.dialog.requestClose`, a dialog `wa-hide`, `f.decisions`) stays `'deny'`. Read each test to classify it; do not trust line numbers.

- [ ] **Step 5: Run** — `cd <checkout>/frontend && node --test src/artifact-broker/ src/inline-artifacts/ && npm run build`. Expected: PASS, build OK.

- [ ] **Step 6: Commit**

```bash
git add frontend/src/artifact-broker/host.js frontend/src/artifact-broker/host.test.js frontend/src/composables/useArtifactBroker.js frontend/src/components/files/FilePane.vue frontend/src/artifact-shell/ArtifactShellApp.vue frontend/src/inline-artifacts/brokerLifecycle.test.js
git commit -m "feat(artifacts): share broker consent across a bookmark and its widgets"
```

---

### Task 7: Page-level prompt queue and the prompt source line

**Files:**
- Create: `frontend/src/composables/useWidgetPromptQueue.js`, `frontend/src/composables/useWidgetPromptQueue.test.js`
- Modify: `frontend/src/components/artifacts/ArtifactBrokerPrompt.vue`, the five catalogs

**Interfaces:**
- Produces:
  - `createWidgetPromptQueue() -> { current: ComputedRef<{ prompt: object, source, decide } | null>, register(id: string, entry: { prompt: Ref, source: { bookmarkName, widgetName }, decide: (d) => void }) -> () => void }`. `current` is built from the first registered entry (registration order) whose `prompt.value` is not null, with `prompt` **unwrapped** (`entry.prompt.value`, a plain object ready for `ArtifactBrokerPrompt`'s `prompt` prop). The function returned by `register` removes the entry.
  - `provideWidgetPromptQueue()` / `useWidgetPromptQueue()` (provide/inject key `WIDGET_PROMPT_QUEUE`; inject returns `null` outside a provider).
  - `ArtifactBrokerPrompt` prop `source: { bookmarkName: string, widgetName: string } | null` → one line above the host: i18n `artifacts.broker.widgetSource` = "Widget “{widget}” of “{bookmark}” asks:".

- [ ] **Step 1: Write the failing test**

```js
test('shows one prompt at a time, in registration order', () => {
    const queue = createWidgetPromptQueue()
    const a = ref(null), b = ref({ type: 'network', host: 'h' })
    const offA = queue.register('a', { prompt: a, source: { bookmarkName: 'A', widgetName: 'a' }, decide() {} })
    queue.register('b', { prompt: b, source: { bookmarkName: 'B', widgetName: 'b' }, decide() {} })
    assert.equal(queue.current.value.source.bookmarkName, 'B')
    assert.equal(queue.current.value.prompt.host, 'h')
    a.value = { type: 'network', host: 'g' }
    assert.equal(queue.current.value.source.bookmarkName, 'A')
    offA()
    assert.equal(queue.current.value.source.bookmarkName, 'B')
})
```

- [ ] **Step 2: Run to verify failure** — `cd <checkout>/frontend && node --test src/composables/useWidgetPromptQueue.test.js`. Expected: FAIL.

- [ ] **Step 3: Implement** the queue (a `shallowRef` list + `computed`) and the `source` line; add `artifacts.broker.widgetSource` to the five catalogs.

- [ ] **Step 4: Run to verify pass** — same command. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/composables/useWidgetPromptQueue.js frontend/src/composables/useWidgetPromptQueue.test.js frontend/src/components/artifacts/ArtifactBrokerPrompt.vue frontend/src/i18n/locales/*.json
git commit -m "feat(artifacts): queue widget consent prompts per page"
```

---

### Task 8: Discovery cache store

**Files:**
- Create: `frontend/src/stores/artifactWidgets.js`, `frontend/src/stores/artifactWidgets.test.js`

**Interfaces:**
- Produces: `useArtifactWidgetsStore()` with
  - state `byBookmark: { [id: string]: Array<{ path, name, span, height }> }`;
  - `request(ids: Array<number|string>, { force = false } = {}) -> Promise<void>`: ids already cached are skipped unless `force`; ids already in flight are never requested twice (a later caller awaits the in-flight request). All calls in the same microtask merge into **one** `GET /api/artifact-bookmarks/widgets/?ids=…` (chunks of 200). A failed request leaves the cache unchanged and **rejects**: every caller waiting on it gets the same rejection. Fire-and-forget callers (the widget module on mount, the page's forced refresh) catch it and rely on `known()`; the picker dialog shows its error state.
  - getter `widget(bookmarkId, path) -> { path, name, span, height } | null`;
  - getter `known(bookmarkId) -> boolean` (a result arrived for it).
  - exported `widgetsTransport = { async fetch(ids) }` for tests (same pattern as `homesTransport`).

- [ ] **Step 1: Write the failing tests**

```js
test('requests in one tick merge into one fetch and skip cached ids', async (context) => {
    const calls = []
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async (ids) => { calls.push(ids); return Object.fromEntries(ids.map((id) => [String(id), []])) }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    await Promise.all([store.request([1, 2]), store.request([2, 3])])
    assert.deepEqual(calls, [[1, 2, 3]])
    await store.request([1])
    assert.equal(calls.length, 1)
    await store.request([1], { force: true })
    assert.deepEqual(calls[1], [1])
})

test('a failed fetch rejects every waiting caller and caches nothing', async (context) => {
    const original = widgetsTransport.fetch
    widgetsTransport.fetch = async () => { throw new Error('offline') }
    context.after(() => { widgetsTransport.fetch = original })
    setActivePinia(createPinia())
    const store = useArtifactWidgetsStore()
    const results = await Promise.allSettled([store.request([9]), store.request([9])])
    assert.deepEqual(results.map((r) => r.status), ['rejected', 'rejected'])
    assert.equal(store.known(9), false)
})
```

- [ ] **Step 2: Run to verify failure** — `cd <checkout>/frontend && node --test src/stores/artifactWidgets.test.js`. Expected: FAIL.
- [ ] **Step 3: Implement** with `apiFetch` in the default transport.
- [ ] **Step 4: Run to verify pass.** Expected: PASS.
- [ ] **Step 5: Commit**

```bash
git add frontend/src/stores/artifactWidgets.js frontend/src/stores/artifactWidgets.test.js
git commit -m "feat(artifacts): cache widget discovery per bookmark"
```

---

### Task 9: The widget module and grid support

**Files:**
- Create: `frontend/src/components/home/modules/ArtifactWidgetModule.vue`
- Modify: `frontend/src/components/home/HomeModuleHost.vue`, `frontend/src/components/home/HomeModuleGrid.vue`, five catalogs

**Interfaces:**
- Consumes: Task 4 registry flags, Task 6 `consentKey`, Task 7 `useWidgetPromptQueue`, Task 8 store.
- Produces:
  - `HomeModuleHost` prop `module` (Object, optional), bound to the component only when the type entry has `moduleProp`.
  - `HomeModuleGrid`: label of a module = widget name (from the widgets store, else the file name) for `widget`, else the type label; `newModuleColumn(type, span = null)`; provides `HOME_GRID_EDITING` (a `Ref<boolean>` mirroring its `editing` prop).
  - Frame geometry: a pooled frame follows its placeholder only on resize and scroll. A module moved by `transform` is neither. The grid calls `useFramePoolStore().bumpGeometry()`: after every placement change (a `watch` on the placement, `flush: 'post'`), when `editing` changes, at drag end, and on each `.home-module` section's own `transitionend` (only when `event.target === event.currentTarget` and `event.propertyName === 'transform'`: the event bubbles from every hover transition inside) and `animationend` when `event.animationName === 'home-card-in'` (no target check: that enter animation, `frontend/src/styles/motion.css`, runs on the descendant `.home-module-host.is-entering > .home-module-content`, `frontend/src/components/home/HomeModuleHost.vue:154-157`, and translates the content after the placement watch fired). With reduced motion there is no transition, so the placement watch is the one that must always fire. Content above the grid that appears or disappears (edit bar, startup callout) changes the grid's offset: the page that owns the grid also bumps on those changes (Tasks 11 and 12).
  - `ArtifactWidgetModule` props `module` (Object, required). Root height = `var(--home-module-max-height)` (the grid sets it for `height: true` types; `fixedHeight` means the root uses `height`, not `max-height`).

- [ ] **Step 1: Implement `HomeModuleHost` and `HomeModuleGrid` changes**, and keep existing grid tests green: `cd <checkout>/frontend && node --test src/homes/`.

- [ ] **Step 2: Implement `ArtifactWidgetModule.vue`**:
  - Calls `widgetsStore.request([bookmarkId])` on mount (no `force`: the page already forced a fresh batch, see Tasks 11 and 12; ids in flight are not requested again).
  - Header: widget name (`title` attribute = bookmark name), **Reload** (bumps the `PersistentFrame` `remountKey`), **Open** (router push `artifactBookmarkRouteLocation(bookmark, route)` from `frontend/src/utils/artifactBookmark.js`).
  - Frame: `PersistentFrame` with `frameId` from `useId()`, `src` `/artifacts/<bookmarkId>/<path>`, `attrs` = a stable computed `{ sandbox: 'allow-scripts allow-same-origin allow-forms', title: t('artifacts.widgets.frameTitle', { name }) }` (the same sandbox as `HTML_PREVIEW_FRAME_ATTRS`, `frontend/src/components/files/FilePane.vue:39`), `suppressed` while `HOME_GRID_EDITING` is true (the iframe keeps running, only its cell is hidden: the pooled frame paints above every module, so a visible frame would cover the module's edit toolbar; the module shows the widget name on a neutral surface instead), and `clipEl` = the scroll container injected by the page (Tasks 11 and 12) so a scrolled-out widget never paints over the page chrome.
  - Broker: `useArtifactBroker(frameRef, config)` with `documentUrl` (absolute `src`), `consentKey: \`bookmark:${id}\``, live getters on the data store bookmark (`allowed_hosts`, `denied_hosts`, id), `persistAllow` and `onDenied` posting to `/api/artifact-bookmarks/<id>/allowed-hosts/` and `/network-denials/` exactly like `FilePane.vue`, `inArtifactsRoot: true`.
  - Prompt: register `{ prompt: brokerPrompt, source, decide: onBrokerDecision }` in the page queue (`useWidgetPromptQueue()`); unregister on unmount.
  - Missing file: when `widgetsStore.known(id)` and `widget(id, path)` is null, show a "file missing" state with the Open action and no frame. i18n: `artifacts.widgets.missing`, `artifacts.widgets.reload`, `artifacts.widgets.open`, `artifacts.widgets.frameTitle`.
  - Scroll container: injected with the key `HOME_FRAME_CLIP`; `null` when not provided. `HOME_GRID_EDITING` and `HOME_FRAME_CLIP` are `Symbol`s exported from `frontend/src/homes/gridColumns.js`, next to `HOME_GRID_COLUMNS` (`<script setup>` cannot export them).

- [ ] **Step 3: Verify** — `cd <checkout>/frontend && node --test src/homes/ src/stores/ && npm run build`. Expected: PASS, build OK. (Behaviour is checked in Task 14.)

- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/home/modules/ArtifactWidgetModule.vue frontend/src/components/home/HomeModuleHost.vue frontend/src/components/home/HomeModuleGrid.vue frontend/src/homes/gridColumns.js frontend/src/i18n/locales/*.json
git commit -m "feat(homes): render artifact widgets as home modules"
```

---

### Task 10: "Add a widget" dialog

**Files:**
- Create: `frontend/src/components/artifacts/ArtifactWidgetPickerDialog.vue`
- Modify: five catalogs

**Interfaces:**
- Produces: component with exposed `open({ bookmarks: Array<bookmark>, placed: Set<string> })` (`placed` = `widgetIdentity` values already in the page) and event `add` with `{ bookmarkId, path, span, height }` (`span`/`height` from discovery, defaults applied by the caller).

- [ ] **Step 1: Implement.** Follow `frontend/src/components/project/ProjectEditDialog.vue` for the dialog structure, width `--width: min(40rem, calc(100vw - 2rem))`, `@wa-show`/`@wa-hide` guarded with `event.target !== event.currentTarget`. On open: keep only HTML bookmarks (`isHtmlArtifactPath`, `frontend/src/utils/artifactBookmark.js`), call `widgetsStore.request(ids, { force: true })`, show a spinner until it resolves. List bookmarks that have widgets, each widget as a row (name, path, an "Added" badge and disabled state when placed). Empty: `artifacts.widgets.none` text and a `HelpTextLink` (`frontend/src/components/help/HelpTextLink.vue`) to `artifact-widgets`. Failure: `wa-callout variant="danger"` with `artifacts.widgets.loadError`. i18n keys: `artifacts.widgets.addTitle`, `artifacts.widgets.add`, `artifacts.widgets.added`, `artifacts.widgets.none`, `artifacts.widgets.noneHelp`, `artifacts.widgets.loadError`.
- [ ] **Step 2: Verify** — `cd <checkout>/frontend && npm run build`. Expected: OK.
- [ ] **Step 3: Commit**

```bash
git add frontend/src/components/artifacts/ArtifactWidgetPickerDialog.vue frontend/src/i18n/locales/*.json
git commit -m "feat(artifacts): add the widget picker dialog"
```

---

### Task 11: Shared edit bar and widgets on homes

**Files:**
- Create: `frontend/src/components/home/HomeEditBar.vue`
- Modify: `frontend/src/views/HomeView.vue`

**Interfaces:**
- Produces: `HomeEditBar` props `title: string`, `maxColumns: number`; events `update:maxColumns` (number), `done`; slot `add` for the add control. It holds the markup and styles now inline in `HomeView.vue` (`.home-edit-bar`, ~284-316) and exposes its root element for `pageInsetTop`.

- [ ] **Step 1: Frame host as a counter.** In `frontend/src/stores/framePool.js`, `setHostMounted(mounted)` keeps its signature but counts: `hostCount += mounted ? 1 : -1` (never below 0), `hostMounted = hostCount > 0`. Reason: HomeView and ProjectView are sibling routes under one `<router-view>`; the old view's `onUnmounted` runs after the new view's setup, so a plain boolean would let the leaving view switch pooling off for the arriving one. Test in `frontend/src/stores/framePool.test.js`:

```js
test('the frame host stays mounted while any owner holds it', () => {
    setActivePinia(createPinia())
    const pool = useFramePoolStore()
    pool.setHostMounted(true)   // the leaving view
    pool.setHostMounted(true)   // the arriving view, set up before the other unmounts
    pool.setHostMounted(false)  // the leaving view unmounts
    assert.equal(pool.hostMounted, true)
    pool.setHostMounted(false)
    pool.setHostMounted(false)
    assert.equal(pool.hostMounted, false)
})
```

Run: `cd <checkout>/frontend && node --test src/stores/framePool.test.js`. Expected: FAIL, then PASS after the change.
- [ ] **Step 2: Extract `HomeEditBar`** from `HomeView.vue` with no visual change. Run `cd <checkout>/frontend && node --test src/stores/homes.test.js src/homes/ src/views/HomeView.test.js`.
- [ ] **Step 3: Widgets on homes.**
  - `addableModuleTypes` keeps `widget` always (entries with `multiple`). Selecting `widget` opens `ArtifactWidgetPickerDialog` with every bookmark and the home's placed identities; `add` calls `homesStore.addWidgetModule(currentHome.id, target, { span, height, column: grid.newModuleColumn('widget', span), columns: grid.shownColumns() })`.
  - Discovery: each time the home with widget modules is shown, call `widgetsStore.request(<its widget bookmark ids>, { force: true })` once (one batched request per page shown), so a deleted or new widget file is seen without a tab reload.
  - Shown modules: also hide `widget` modules whose bookmark is not in the data store (add one case to the existing "shows the modules of the current home whose type is known" test of `frontend/src/views/HomeView.test.js`: a widget module of an unknown bookmark is not shown). `onModuleArrange` passes the **same** predicate to `arrangeModules` (otherwise the length guard rejects every move while a widget is hidden).
  - Frame host: `useFramePoolStore().setHostMounted(true)` in setup and `setHostMounted(false)` in `onUnmounted`, as `frontend/src/views/ProjectView.vue:83-85`. `<FrameHost />` goes inside a new wrapper around the page content with `position: relative` and the full content height (`.home-view` has no positioning today; `.frame-host` is `position: absolute; inset: 0`). Provide `HOME_FRAME_CLIP` = `null` (the home scrolls the window; no inner scroll container).
  - Geometry: call `bumpGeometry()` when the edit bar shows or hides and when `StartupProgressCallout` changes height (a `useResizeObserver` on the header block above the grid is enough).
  - `provideWidgetPromptQueue()` in setup; one `<ArtifactBrokerPrompt :prompt="queue.current.value?.prompt ?? null" :source="queue.current.value?.source ?? null" @decision="queue.current.value?.decide($event)" />`.
  - `frontend/src/views/HomeView.test.js` stubs every imported binding with `{}` (~36): add callable stubs for the new bindings (`useFramePoolStore`, `provideWidgetPromptQueue`, the picker and prompt components) so its setup tests keep passing. Its arrange assertion (~170-176) compares the JSON of the recorded `arrangeModules` call: the new predicate argument breaks it. Assert on `calls[0].slice(0, 3)` and `typeof calls[0][3] === 'function'` instead (record the raw call, not its JSON).
- [ ] **Step 4: Verify** — `cd <checkout>/frontend && node --test src/views/HomeView.test.js src/stores/framePool.test.js src/homes/ && npm run build`. Expected: PASS, build OK.
- [ ] **Step 5: Commit**

```bash
git add frontend/src/stores/framePool.js frontend/src/stores/framePool.test.js frontend/src/components/home/HomeEditBar.vue frontend/src/views/HomeView.vue frontend/src/views/HomeView.test.js
git commit -m "feat(homes): add artifact widgets to custom homes"
```

---

### Task 12: The widget board in the Artifacts mode

**Files:**
- Create: `frontend/src/components/artifacts/ArtifactWidgetBoard.vue`
- Modify: `frontend/src/views/ArtifactsBrowserView.vue`, `frontend/src/views/ProjectView.vue` (props of `ArtifactsBrowserView` ~2029-2036)

**Interfaces:**
- Consumes: Tasks 5, 9, 10, 11; `computeArtifactBookmarkList` (`frontend/src/utils/sidebarArtifactBookmarks.js:28`).
- Produces: `ArtifactWidgetBoard` props `effectiveProjectId: String|null`, `activeWorkspaceId: String|null`. `ArtifactsBrowserView` new prop `visible: Boolean` (ProjectView passes `isArtifactsMode`).

- [ ] **Step 1: Implement the board.**
  - Filter: bookmark ids from `computeArtifactBookmarkList` with the same inputs as `ArtifactBookmarkList.vue:82-89` (`showAll: settingsStore.isShowAllArtifacts`), no search text. Shown modules: `widget` modules of the board whose bookmark is in that set.
  - Empty (no shown module): today's empty content of `ArtifactsBrowserView` (icon, `artifacts.browser.select`, `ArtifactsHelpButton`) plus an **Add a widget** button (`artifacts.widgets.add`) and a `HelpTextLink` to the `artifact-widgets` help page (`artifacts.widgets.whatAreWidgets`).
  - Discovery: on each board mount, `widgetsStore.request(<shown widget bookmark ids>, { force: true })` once.
  - Frames: provide `HOME_FRAME_CLIP` = the board's own scroll container (the board scrolls inside `.artifacts-browser-content`, not the window). Call `bumpGeometry()` when the edit bar shows or hides.
  - Non-empty: an "Edit" button (outside edit mode), `HomeEditBar` in edit mode (title `artifacts.widgets.boardTitle`, column limit, add button opening the picker with the filtered bookmarks), `HomeModuleGrid` on `ARTIFACTS_BOARD_HOME_ID`. `arrange` passes the filter predicate to `arrangeModules`.
  - Add: `ensureBoard()` then `addWidgetModule(...)`.
  - `provideWidgetPromptQueue()` and one `ArtifactBrokerPrompt`, as in Task 11.
- [ ] **Step 2: Mount rule.** In `ArtifactsBrowserView`, replace the `bookmarkId == null` empty block by `<ArtifactWidgetBoard v-if="bookmarkId == null && boardActive" …>`. `boardActive = visible && isActive`, where `isActive` follows `onActivated`/`onDeactivated` (the view is in a `KeepAlive` keyed by project). The board and its iframes are therefore removed when the user leaves the Artifacts mode, opens a bookmark, or switches project.
- [ ] **Step 3: Verify** — `cd <checkout>/frontend && npm run build`. Expected: OK.
- [ ] **Step 4: Commit**

```bash
git add frontend/src/components/artifacts/ArtifactWidgetBoard.vue frontend/src/views/ArtifactsBrowserView.vue frontend/src/views/ProjectView.vue frontend/src/i18n/locales/*.json
git commit -m "feat(artifacts): add the widget board to the artifacts mode"
```

---

### Task 13: Re-click returns to the board

**Files:**
- Modify: `frontend/src/views/ProjectView.vue` (`onArtifactBookmarkSelect`, ~671)
- Create: `frontend/src/views/ProjectViewArtifactReclick.test.js` (copy the setup-compiling harness of `frontend/src/views/ProjectViewRail.test.js`)

- [ ] **Step 1: Write the failing test.** Three cases on `onArtifactBookmarkSelect`, with a recorded `router.push`:
  - route `projects-artifacts-bookmark`-family with `bookmarkId: '5'`, `query.workspace: 'w'`, select `{ id: 5 }` → push `{ name: 'projects-artifacts', query: { workspace: 'w' } }`;
  - route of a project with `projectId: 'p'`, `bookmarkId: '5'`, select `{ id: 5 }` → push `{ name: 'project-artifacts', params: { projectId: 'p' } }`;
  - select `{ id: 6 }` → push `artifactBookmarkRouteLocation(b, route)` as today.

  Read `frontend/src/router.js` for the exact bookmark route names. Run: `cd <checkout>/frontend && node --test src/views/ProjectViewArtifactReclick.test.js`. Expected: FAIL.
- [ ] **Step 2: Implement.** When `String(b.id) === String(route.params.bookmarkId)`, push `{ name: 'projects-artifacts', query: workspace ? { workspace } : {} }` in all-projects mode, else `{ name: 'project-artifacts', params: { projectId } }` (same targets as `backToList` in `ArtifactsBrowserView.vue`). Otherwise keep today's push. Modified clicks are already left to the link (`ArtifactBookmarkList.vue:209-214`).
- [ ] **Step 3: Verify** — the test above passes, then `npm run build`. Expected: PASS, OK.
- [ ] **Step 4: Commit**

```bash
git add frontend/src/views/ProjectView.vue frontend/src/views/ProjectViewArtifactReclick.test.js
git commit -m "feat(artifacts): click the open bookmark again to return to the board"
```

---

### Task 14: Help page, agent skill, end-to-end check

**Files:**
- Create: `frontend/public/help/artifact-widgets.md`, `frontend/public/help/{fr,de,es,pt-BR}/artifact-widgets.md`
- Modify: `frontend/src/stores/contentMetadata.js` (help entry `artifact-widgets`, `titleKey: 'help.entries.artifactWidgets.title'`), five catalogs
- Modify: `src/twicc/agent/plugin/twicc/skills/twicc-artifact-authoring/html.md`, `SKILL.md`, `src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json` (patch bump of the version at execution time: `0.128.0` → `0.128.1` when the plan was written. If `HEAD` or the working tree already moved past `0.128.0`, bump the patch of that newer version instead, so this change gets its own version)
- Modify: `SKILLS-AND-CLI.md` (the one-line summary of `twicc-artifact-authoring` gains widgets)

- [ ] **Step 1: Help page.** English source with front matter `title: "Artifact widgets"`; body: what a widget is, how to ask an agent ("make a widget for this artifact that shows …, refreshing every 5 minutes"), how to place it (board and custom homes), that it shares the artifact's files, data and network permissions. Translations hold bodies only (`docs/internationalization.md`, "Help and tip content").
- [ ] **Step 2: Skill.** In `html.md`, a "Widgets" section: the two file forms, own subfolder, `<title>` and the `<meta>` syntax, `../` for the artifact files from `twicc_widgets/`, plain `data/…` and `window.twicc.data` for data (also in a direct preview), self-refresh with a timer plus a pause on `document.visibilitychange`, the user places widgets. One line in `SKILL.md` pointing to it. Bump `plugin.json` (rule in Files above). Add widgets to the `twicc-artifact-authoring` summary in `SKILLS-AND-CLI.md` (section "Authoring artifacts (no CLI command)", ~361-363).
- [ ] **Step 3: Full test run** — `cd <checkout> && uv run pytest -q` and `cd <checkout>/frontend && npm test && npm run build`. Expected: all PASS, build OK.
- [ ] **Step 4: Manual check.** In a worktree execution: `cd <checkout> && uv run ./devctl.py start`, then check on the URLs it prints. In a main-checkout execution: do not restart the main servers (reserved to the owner); give the owner this list and ask them to restart and check. Create an artifact folder with `index.html`, `twicc_widget.html` and `twicc_widgets/a.html` that fetch one public host and write `data/`. Check, in order:
  1. Bookmark it; the board shows the empty state with "Add a widget"; the dialog lists the two widgets.
  2. Add both; one network prompt appears for the host, naming bookmark and widget; "This session" lets both run.
  3. Edit mode hides the frames (the edit toolbar stays visible) and shows them again on Done; move, span and level changes reload no widget.
  4. Open the bookmark, come back: widgets reload (frames were removed).
  5. Re-click the open bookmark: back to the board.
  6. Add a widget to a custom home; it shows there whatever the scope.
  7. Delete the widget file, leave the board and come back: "file missing" state. Delete the bookmark: the widget disappears.
- [ ] **Step 5: Commit**

```bash
git add frontend/public/help/artifact-widgets.md frontend/public/help/fr/artifact-widgets.md frontend/public/help/de/artifact-widgets.md frontend/public/help/es/artifact-widgets.md frontend/public/help/pt-BR/artifact-widgets.md frontend/src/stores/contentMetadata.js frontend/src/i18n/locales/*.json src/twicc/agent/plugin/twicc/skills/twicc-artifact-authoring/html.md src/twicc/agent/plugin/twicc/skills/twicc-artifact-authoring/SKILL.md src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json SKILLS-AND-CLI.md
git commit -m "docs(artifacts): document artifact widgets for users and agents"
```

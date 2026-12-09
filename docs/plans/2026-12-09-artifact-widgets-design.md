# Artifact widgets — design

A bookmarked HTML artifact can ship **widgets**: small HTML pages that show one part of it. The user places widgets on a **widget board** (the empty page of the Artifacts mode) and on their **custom homes**.

Builds on:
- [Home modules](2026-12-06-home-modules-design.md) and [Home module height](2026-12-09-home-module-height-design.md): grid, spans, columns, height levels, edit mode, `homes.json`.
- [Artifact network broker](../archives/plans/2026-06-18-artifact-network-broker-design.md): shim, CSP, consent, per-bookmark `allowed_hosts`.
- [Artifact network access](../archives/plans/2026-07-10-artifact-network-access-design.md): per-bookmark `denied_hosts`, recorded denials.
- The artifact data store (`data/` folder next to the artifact document, `src/twicc/artifacts/data_store.py`).

## Intent

- A user builds an HTML artifact with an agent, for example a dashboard. The user then wants one piece of it in view, all the time, without opening the full artifact.
- The user and the agent decide what a widget shows. It can be one indicator of a dashboard, a summary, or a control. TwiCC imposes nothing on the content.
- TwiCC gives the frame: the artifact's files, its data store and its network rights.

## Goals

- An agent can create widgets for an artifact by a file convention only. No registration step.
- The Artifacts mode shows a widget board when no bookmark is selected. The user adds, moves, sizes and removes widgets there.
- The board follows the scope filter of the artifacts sidebar.
- The user can add widgets to their custom homes, in the same release.
- A widget runs only while it is on screen (its page is shown). TwiCC does no background work for widgets.

## Non-goals

- No widgets on public share links.
- No TwiCC setting for a refresh interval. A widget refreshes itself (see [Refresh](#refresh)).
- No reload of a widget when its file changes on disk. The widget header has a reload button.
- No free-size widgets and no row-based grid. Widgets use the home grid as it is.
- No widget on an official home. Official homes stay read-only and never contain a widget.
- No CLI or MCP command to list or place widgets.

## Anti-goals

- A board or home with widgets must not cost anything while it is not shown: no live iframe, no timer, no request.
- A widget must not get more rights than its artifact: no other files, no other data store, no other network grants.
- The board must not scan every bookmark's folder at each page load.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Widget | One HTML file of the convention below, attached to a bookmark. |
| Widget path | The widget file's path relative to the bookmark's directory: `twicc_widget.html` or `twicc_widgets/<name>.html`. |
| Widget board | The page of the Artifacts mode when no bookmark is selected, once it shows widgets. |
| Widget module | A home module of type `widget`. It points at one widget. |

## Widget files

### Convention

A widget belongs to a **bookmark of an HTML file**. Let `D` be the directory of the bookmarked file. The widgets of the bookmark are:

- `D/twicc_widget.html`, if it exists;
- every `D/twicc_widgets/*.html`, direct children only, no recursion.

Rules:
- A bookmark of a non-HTML file has no widgets.
- The bookmarked file itself is never a widget, even if its name matches.
- Two bookmarks of two HTML files in the same directory show the same widgets. This matches the data store, which the directory also owns.
- The authoring skill tells agents to put an artifact with widgets in its own subfolder (it already does for an artifact with assets or `data/`).

### Name

- The widget's name is the text of its `<title>`.
- Without a usable `<title>`, the name is the file name without `.html`. For `twicc_widget.html`, it is the bookmark's name.

### Default size

A widget can declare its default size in its own HTML:

```html
<meta name="twicc-widget" content="span=2; height=small">
```

- `span`: one of the spans the widget module type offers (see [Widget module](#widget-module)).
- `height`: a level name of the home height levels (`compact`, `small`, `normal`, `large`, `xlarge`).
- A missing or invalid value uses the type's default.
- The declared size applies only when the user adds the widget. Afterwards, the stored span and level win. A change of the `<meta>` does not move a placed widget.

### Discovery

- TwiCC lists the widgets of a bookmark on demand only:
  - when the "Add a widget" dialog opens, for the bookmarks it lists;
  - when a board or home shows widget modules, for their bookmarks only.
- No scan at bookmark list load, at startup, or in the background.
- The backend reads the name and the `<meta>` from the file. The frontend never parses widget files.
- The frontend can keep a discovery result in memory until the browser tab reloads. The dialog lists again on each open, so a widget the agent just created appears.

## Runtime

### Same rights as the artifact

A widget runs exactly like its artifact in the in-app preview:

- **Files**: relative URLs resolve from the widget's own location. A widget in `twicc_widgets/` reaches the artifact's files with `../`. Like the artifact's own file reads, these reads never raise a consent prompt.
- **Network**: the broker shim and the strict CSP apply. The widget uses the bookmark's `allowed_hosts` and `denied_hosts`.
- **Consent**: a request to a new host shows the existing broker dialog (a modal, outside the widget's frame, so edit mode does not block it). The bookmark, not the document, is the unit of consent. The artifact and all its widgets share it:
  - **Forever**: as today, it writes the bookmark's `allowed_hosts`. It covers the artifact and every widget.
  - **This session**: the grant covers the artifact and every widget of the same bookmark, until the browser tab reloads or closes, as today. Leaving the board or a home does not end it. Today such a grant is per document.
  - **Deny**: as today, it records **one** denial on the bookmark (shown in the bookmark dialog), not one per frame. It refuses the request in every frame of the bookmark waiting on that host. **New**: the refusal also holds for the artifact and every widget of the bookmark until the browser tab reloads or closes, symmetric to "This session". No new prompt for that host in that time, and nothing more is persisted. Without it, a self-refreshing widget would raise the dialog at each refresh. This also applies to the full artifact view of a bookmark.
  - **One prompt per host per bookmark**: when several frames of one bookmark call the same new host, the user sees one prompt. Its answer settles all of them.
  - **One dialog at a time per page**: a board or a home can show widgets of several bookmarks. Their prompts queue: the user answers one dialog, then the next.
  - **Honest prompt**: when the prompt comes from a widget, the dialog also names the bookmark and the widget asking, since "Forever" persists on that bookmark.
  - An artifact shown without a bookmark (session Artifacts tab) keeps today's per-document behaviour.
- **Data store**: a widget reads and writes the **bookmark directory's** `data/`, never a `data/` of its own. A widget in `twicc_widgets/` therefore shares the artifact's data. Today the data store root is the directory of the serving document. The widget case needs the bookmark directory instead.
  - A widget uses the data store exactly as the artifact does: `window.twicc.data` and relative `data/…` URLs work unchanged.
  - The mapping depends on the **path**, not on the context: on every route that serves HTML documents with a data store (widget, session Artifacts tab, project Files tab, a direct link, a bookmark of the widget file itself), `<dir>/twicc_widgets/data/…` resolves to `<dir>/data/…`. Reads, writes, listings and plain element loads (`<img src="data/…">`) all follow it. The same file therefore always shows the same data, also when an agent previews its widget directly.
  - This is the one exception to "relative URLs resolve from the widget's own location". An agent never writes `../data/`.
  - A real `twicc_widgets/data/` folder is therefore never read nor written.
- **Theme**: the TwiCC theme stylesheet is injected, as for any artifact document.

### Lifecycle

- A widget's iframe exists only while its page is shown: the widget board, or the home that contains it.
- When the user leaves the page (selects a bookmark, opens a session, switches home), every widget iframe of that page is removed. When the user comes back, the widgets load again. This is the price of "no cost when not shown".
- On a shown page, every placed widget is loaded, including widgets below the fold. No viewport-based pausing in this version.
- A layout change on a shown page (move, span or level change, window resize, column count change) must not reload a widget.
- In edit mode, a widget stays loaded and is inert, like every home module body.

### Refresh

- TwiCC has no refresh mechanism. A widget that needs fresh data refreshes itself, with its own timer. The user asks the agent for it ("refresh every 5 minutes").
- Because the iframe exists only while its page is shown, the timer runs only then.
- The authoring skill tells agents to also pause on `document.visibilitychange` (hidden browser tab).

### Widget header

Each widget shows a header above its frame:

- the widget's name; the bookmark's name in its tooltip;
- **Reload**: reloads the widget's frame;
- **Open**: opens the bookmark in the Artifacts mode.

### Missing pieces

| Case | Behaviour |
| --- | --- |
| The widget file is gone | The module stays in place and shows a "file missing" state with the Open action. The agent can create the file again. |
| The bookmark does not exist (deleted by any path, including a cascade; an old tab or a backup restore wrote the module back) | The module is not shown. It leaves the stored layout at the next write of that home or board, and only once the full bookmark list is loaded **successfully**: a module is never dropped because the list is still loading or failed to load. |
| The bookmark leaves the board's filter (scope change, another project) | The widget is not shown on that board. Its stored place is kept (see [Board filter](#board-filter)). |

## Widget board

### Reaching it

- The board is the page of the routes `project-artifacts` and `projects-artifacts` (no bookmark selected).
- **Click on the selected bookmark** in the artifacts sidebar: navigates back to the board, keeping the project or workspace context. It mirrors `handleSessionSelect` (`frontend/src/views/ProjectView.vue`), which already does this for sessions. Modified clicks (middle, Ctrl/Cmd, Shift) keep their link behaviour.

### Empty board

- No widget placed (or none in the current filter): the current empty page stays ("select an artifact", the help button). An **Add a widget** button is added to it.

### Board filter

- The board shows the widgets whose bookmark the artifacts sidebar lists in the current context: same project, workspace and "all" rules, same worktree mapping, same "Show all (ignore scope)" setting. The sidebar's search text does **not** filter the board.
- The board has **one stored layout** for every context. Each context shows the subset that passes its filter.
- A move in one context keeps the stored places of the widgets hidden by the filter, exactly as the home keeps a module of an unknown type.

### Edit mode

- The board has the edit controls of a custom home: edit mode, move, span, height level, remove, column limit, "Add a widget".
- No rename, copy, delete, default or visibility controls: the board is not a home of the home menu.

### Add a widget

- A dialog lists the HTML bookmarks with widgets, and their widgets (name, widget path).
- On the board, it lists the bookmarks that pass the board filter. On a home, it lists every bookmark.
- A widget already placed on the page shows as added and cannot be added twice.
- No widget found: the dialog says so and links to the help page on widgets.
- Adding a widget places it at the end, with its declared default size.

## Widgets on homes

- The "Add a module" menu of a custom home offers **Widget**. It opens the same dialog.
- A home shows its widgets whatever their bookmark's scope: the user picked each one explicitly. No filter.
- Lifecycle, header, missing pieces: as on the board.
- Copying a home copies its widget modules.
- Exception to the home modules design: the "complete" official home shows every module type, but not `widget`, which needs a target the code cannot know.

## Data

### Widget module

A widget module is a home module with one more field:

```json
{ "key": "widget-3", "type": "widget", "span": 2, "height": "small",
  "column": { "index": 0, "of": 3 },
  "widget": { "bookmarkId": 42, "path": "twicc_widgets/sales.html" } }
```

- `widget.bookmarkId`: a positive integer.
- `widget.path`: `twicc_widget.html`, or `twicc_widgets/<name>.html` with no other `/`, no `..`, no backslash.
- A widget module without a valid `widget` field is dropped.
- The frontend normalizer and the backend sanitizer of `homes.json` apply the same rules and stay mirrors. They stay blind to other module types.
- An older TwiCC drops the `widget` field when it rewrites `homes.json`. The newer TwiCC then drops the module. This loss is accepted, as for `height`.

Module type `widget`:
- **Many per home**: a home can hold many widget modules. Each widget (`bookmarkId` + `path`) appears **at most once** per home. Every other type stays once per home.
- **Height**: the level is the widget's **fixed** height, not a cap. An iframe has no natural height. The grid's nominal height follows the level, so the layout is exact.
- **Spans**: the spans of the other module types.
- **Label**: in edit mode and for accessibility, the widget's name, not a generic type label.

### Where the board lives

- The board is a **reserved home** inside `homes.json`. Its id is reserved: it never collides with an official or a custom home.
- It is created at the first widget added to the board.
- It does not count toward the limit of 50 homes. The limit of 100 modules per home applies to it.
- Every home list leaves it out: the home menu, Settings → Home, the order, the default home choice, the hidden homes, copy sources.
- It reuses the rest of the homes system as it is: store, websocket sync, sanitizer, backups, remembered heights.

## Agent skill and help

- **`twicc-artifact-authoring` skill**: document the convention (file names, own subfolder), the `<meta>`, the shared files, network and data store, `../` from `twicc_widgets/` for files but plain `data/…` for the data store (also in a direct preview of the widget file), the self-refresh pattern with the `visibilitychange` pause, and that the user places widgets themselves. Bump the plugin version (`src/twicc/agent/plugin/twicc/.claude-plugin/plugin.json`).
- **Help page**: a new "Artifact widgets" page in `frontend/public/help/` and its translations, registered like `what-are-artifacts`. It explains what a widget is, how to ask an agent for one, and how to place it. The dialog's "no widget" state and the board's empty state link to it.
- **i18n**: every new label, tooltip, state and error goes through i18n, in every catalog.

## Efficiency

| Point | Rule |
| --- | --- |
| Discovery | On demand only, for the bookmarks concerned. One request for a whole page, not one per widget. |
| Iframes | Only on the shown page. Removed on leave. |
| Timers | None in TwiCC. A widget's own timer dies with its iframe. |
| Layout sync | Rides on the existing `homes.json` whole-blob write and broadcast. |
| Bookmark deletion | No extra work: no rewrite of `homes.json` at deletion. The dangling module is hidden, then dropped with the next layout write. |

## Approaches considered

| Approach | Trade-off | Decision |
| --- | --- | --- |
| **Board as a reserved home in `homes.json`** | Reuses store, sync, sanitizer, backups, edit mode. Every home list must exclude one id. | **Chosen** (owner agreed). |
| Board in its own `artifact_widgets.json` | Clean separation. Duplicates the sanitizer, the websocket message, the backup entry and the store. | Rejected: two systems that drift. |
| Board layout per bookmark, in the database | The layout is one global grid, not a property of a bookmark. | Rejected. |
| One board per context (project, workspace, all) | A clean layout per context. Many empty boards to configure. | Rejected: the bookmark scope already says where an artifact belongs. |
| Row-based dashboard grid | Aligned rows. A new grid engine, and a bridge to put widgets on homes. | Rejected: the home grid with fixed-height levels is enough. |
| Refresh interval set in TwiCC | A UI for something the widget's own code does better. | Rejected. |

## Left to the builder

- The reserved home's id and stored name.
- The discovery endpoint's shape and how the frontend batches it.
- How a widget document is served with the broker (shell, inner document route, in-app preview path), as long as the rights above hold.
- How the routes apply the `twicc_widgets/data/` path mapping, as long as the agent-facing API stays the artifact's.
- How the board reuses `HomeView`'s edit bar and grid wiring.
- The widget header's exact look, within the home module style.

## Tests

- Normalizer and sanitizer: valid and invalid `widget` fields, a widget module without `widget`, duplicate widgets in one home.
- Discovery: both file forms, non-HTML bookmark, bookmarked file excluded, `<title>` and `<meta>` parsing with fallbacks.
- Data store: a widget in `twicc_widgets/` reads and writes the bookmark directory's `data/` through `data/…` and `window.twicc.data`, and nothing outside it. Same result when the widget file is opened directly (session Artifacts tab, bookmark of the widget file).
- Board filter: hidden widgets keep their stored places after a move.
- A module whose bookmark does not exist is hidden, dropped at the next write, and never dropped while the bookmark list is loading.
- Re-click on the selected bookmark navigates to the board.

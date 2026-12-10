# HTML pages — network, saved data and widgets

How an HTML artifact talks to the network, saves data, and ships widgets. Read `SKILL.md` first: it holds the directory, folder, and link rules. For the look, read `design.md`.

## Network

Call `fetch` / `XMLHttpRequest` normally. Requests run server-side, so there is no browser CORS. The first contact with a host prompts the user to approve it.

## Links

Write external links as plain `<a href="https://…" target="_blank">`. A click opens the URL in a new browser tab. The first link to a host prompts the user to approve it. That approval is separate from network access: it never allows `fetch` to the host.

- Only real clicks on `<a href>` / `<area href>` to an `http(s)` URL of another origin open a tab. A cross-origin link without `target` also opens a new tab: the page never navigates away.
- `window.open()`, `mailto:` and other schemes do nothing. Same-origin links (the artifact's own pages, `#anchors`) keep their normal behavior.
- In a public share, viewers open only the hosts the owner allowed.

## Saved data

An HTML artifact can save files under its own `data/` subfolder: `await window.twicc.data.set('config.json', obj)`, `.get`, `.list()`, `.remove` — or plain `fetch('data/x.json', {method: 'PUT', body})`.

- Use it to let the user make choices you read back later: seed `<artifact dir>/data/config.json` yourself, have the page load it, edit it, save it — then Read the file.
- This turns an artifact into a rich form for decisions, settings, selections on ANY topic: hand the user the link, ask them to tell you when they are done, then read their choices from `data/`.
- Writes are silent, confined to `data/`, and capped (10 MB per file, 100 MB total). The user sees the files in the Artifacts tab.

## Widgets

A widget is a small HTML page that shows one part of a bookmarked HTML artifact. The user places it on the widget board of the Artifacts view or on a custom home. TwiCC offers widgets only for a bookmarked HTML file: the user bookmarks it, or you do with `$TWICC artifacts bookmark <SESSION_ID|self|parent> <PATH>` (skill `twicc-artifacts`).

- **Files**, in the directory of the bookmarked HTML file:
  - `twicc_widget.html`: one widget;
  - `twicc_widgets/<name>.html`: one widget per file, direct children only.
- Put an artifact with widgets in its **own subfolder** (see `SKILL.md`): every HTML bookmark of a directory shows the same widgets.
- **Name**: the `<title>` text in `<head>`. Without it: the file name without `.html`; for `twicc_widget.html`, the bookmark's name.
- **Default size**, in `<head>`, next to the `<title>`: `<meta name="twicc-widget" content="span=2; height=small">`.
  - `span`: `1`, `2`, `3` or `full` (grid columns). Default `1`. The width follows the span and the screen: keep the layout fluid.
  - `height`: `compact` (6rem), `small` (10rem), `normal` (15rem, default), `large` (22rem) or `xlarge` (30rem). It is the frame's **fixed** height: fit the page to it.
  - A missing or invalid value uses the default. The size applies when the user adds the widget only: a later change does not move a placed widget.
- **Same rights as the artifact**: the network rules above (the user's host grants and denials cover the artifact and all its widgets), the saved data, the theme (`design.md`).
- **Artifact files** from `twicc_widgets/`: relative URLs with `../` (`../app.js`, `../style.css`).
- **Saved data**: plain `data/…` URLs and `window.twicc.data`, exactly as in the artifact, never `../data/`. From `twicc_widgets/` they reach the artifact's own `data/`, also when the widget file is opened directly.
- **Refresh**: TwiCC never refreshes a widget, and its frame exists only while its page is shown. For fresh data, refresh with your own timer, and pause it while the browser tab is hidden:

```js
let timer = null;
function start() { if (!timer) { refresh(); timer = setInterval(refresh, 5 * 60 * 1000); } }
function stop() { clearInterval(timer); timer = null; }
document.addEventListener('visibilitychange', () => (document.hidden ? stop() : start()));
if (!document.hidden) start();
```

- **Placement**: the user places widgets; no command does it. Tell the user to add the widget with **Add a widget** on the widget board (Artifacts view, no artifact selected) or with **Add a module** → **Widget** on a custom home.

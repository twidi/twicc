# Home modules — design

The home page shows one **home** at a time. A home is an ordered list of
**modules** on an adaptive grid. Several homes exist. The user switches between
them, copies them, and arranges the modules of their own homes.

This document describes the technical base. The modules shipped with it only
wrap existing components. New modules plug into the same registry later.

## Vocabulary

| Term | Meaning |
| --- | --- |
| Home | One arrangement of modules: `{ id, name, maxColumns, modules }`. |
| Official home | A home defined in code. Read-only. Never stored. |
| Custom home | A home the user created or copied. Stored in `homes.json`. |
| Module | One block of a home: `{ key, type, span, column? }`. |
| Module type | An entry of the module registry: component, icon, allowed spans. |
| Span | Number of grid columns a module covers: `1`..`6` or `"full"`. |
| Column | The position across the width of a module: `{ index, of }`, "column `index` (from 0) of a grid of `of` columns". Official homes set it for every module; the user changes it in edit mode. Absent: placed automatically, as a fallback (data written before the columns, a column dropped as invalid). |
| Column limit | `maxColumns`: the most columns a home's grid shows (1..6), whatever the screen width. The home's width follows it. |

## Data

### `homes.json` (data dir, synced)

```json
{
  "homes": [
    {
      "id": "custom-my-home",
      "name": "My home",
      "maxColumns": 4,
      "modules": [
        { "key": "projects", "type": "projects", "span": 2, "column": { "index": 0, "of": 4 } },
        { "key": "timeline", "type": "timeline", "span": 1, "column": { "index": 2, "of": 4 } }
      ]
    }
  ],
  "defaultHomeId": "custom-my-home",
  "hiddenHomeIds": ["complete"],
  "order": ["custom-my-home", "classic", "complete"]
}
```

- `homes`: custom homes only.
- `defaultHomeId`: the home shown when the page opens. `null` = `classic`.
- `hiddenHomeIds`: homes left out of the home menu.
- `order`: home menu order. Unknown ids are ignored. Missing homes are appended: official homes in code order, then custom homes in stored order.
- `maxColumns`: the column limit, 1..6. Missing or invalid: 6 (no limit). The home is at most `maxColumns × 36rem` plus the gaps and its side paddings wide, never more than 1800px: a home of few columns keeps them at a readable width on a wide screen. It replaced a `width` of `narrow` (900px) or `wide` (1800px), never released.

### Backend

- `src/twicc/paths.py`: `get_homes_path()`.
- `src/twicc/homes.py`: `read_homes_config()` and `sanitize_homes_config()`.
  - The sanitizer checks the shape only. It drops bad entries one by one, and duplicate ids and keys.
  - It does not know module types. An unknown type survives a round trip, so a newer frontend's module is not lost by an older one.
  - Limits: 50 homes, 100 modules per home, 100-character names and ids.
- `src/twicc/asgi.py`:
  - On connect: `{"type": "homes_updated", "config": …}`.
  - `{"type": "update_homes", "config": …}` from a client: sanitize, write under `file_lock` with `atomic_write_json`, broadcast `homes_updated`.
- `src/twicc/data_backups.py` covers `homes.json`.

The design copies the named-layouts catalog (`layouts.json`): whole-blob writes,
no per-entry CLI.

### Frontend

| File | Role |
| --- | --- |
| `frontend/src/homes/officialHomes.js` | Official homes, `DEFAULT_HOME_ID`, `CUSTOM_HOME_ID_PREFIX`. |
| `frontend/src/homes/moduleRegistry.js` | Module types. |
| `frontend/src/homes/homeConfig.js` | Pure helpers: normalize, list, default resolution, ids, copy names. |
| `frontend/src/homes/masonry.js` | Pure grid layout and drop-index computation. |
| `frontend/src/homes/dragGesture.js` | Pointer gesture: mouse threshold, touch long press, auto-scroll. |
| `frontend/src/stores/homes.js` | Pinia store: configuration, actions, `homes_updated` / `update_homes`. |
| `frontend/src/components/home/` | Grid, home menu, name dialog, module components. |
| `frontend/src/components/settings/HomeSettings.vue` | Settings → Home. |

The store caches the last configuration in `localStorage` (`twicc-homes`). The
page shows the right home at once on the next load, before the websocket push.

The home shown right now (`currentHomeId`) lives in memory. A new page load
shows the default home. The home menu has "Make it the default home".

## Header

- First line: the animated logo and the "Welcome to TwiCC" title, never split:
  when the line is too narrow, the title's font shrinks below `2xl`
  (`(100cqi - logo - gap) / title width in em`; the width in em depends on the
  language and is measured). The home menu
  button (the shown home's name and a caret, no icon) sits at the right end of
  that line. When it does not fit there, it goes to the next line, still at its
  right end.
- Second line, under the title: plain links "All N sessions →" and
  "Artifacts →", at the normal text size.
- No global activity sparkline and no separate edit button: the home menu has
  "Edit this home".

## Official homes

Official homes give every module its column, like a home the user arranged: a copy keeps them. The list order is the order on one column (a phone), and the order inside each column on the others.

A module's `column` may use its own reference grid (`of`): modules of one home do not need the same one. The complete home uses it so that each module keeps its side on 4, 3 and 2 columns.

On 2 columns, a module of span 2 covers the whole width, and every module listed before it stays above it. A home whose modules of span 2 sit in the middle of the list leaves a hole beside the modules above them; listing them first avoids it.

| Id | Column limit | Modules |
| --- | --- | --- |
| `classic` (default) | 3 | The useful modules, kept simple. Listed column by column. Composer (full width). Column 1: attention, recent, projectless. Column 2: workspaces, projects. Column 3: quotas, timeline. Statistics (full width). On 2 columns, columns 1 and 2 merge. Shown as "Default home": the name tells the user it can be changed. The id stays `classic` (stored as `defaultHomeId`). |
| `complete` | 4 | Every module type, so the user sees all a home can show. Every new module type is added here. Shown as "Complete home". Composer (full width), then, on 4 columns: column 1, quotas then the sessions (attention, active, pinned, drafts, recent, projectless; `0/4`); columns 2 and 3, the card modules on span 2 (workspaces, projects, quotaDetails; `1/3`), then bookmarks below them in column 2 (`1/3`), peerInbox in column 3 (`2/4`); column 4, timeline and shares (`3/4`). Statistics (full width). The card modules come first in the list (see above), so on a phone they come right after the composer. On 3 columns: quotas, sessions · card modules on columns 2 and 3, then bookmarks, peerInbox below them in column 2, timeline, shares in column 3. On 2: card modules on the whole width, then quotas, sessions, bookmarks · peerInbox, timeline, shares. The simple quotas are away from the quota details: right below them, they would repeat them. The columns come from an exhaustive search: every module on a reference grid of 2, 3 or 4 columns, scored on the gap between the longest and the shortest column on 4, 3 and 2 columns, for four profiles (a new user, a usual one, two advanced ones with short or full lists), with no hole, the quota details on 2 columns, the sessions at the top left with projectless, and the simple quotas away from the quota details. Every best result keeps the card modules on a grid of 3. Weak case: a new user on 3 columns (the sessions column is short, the timeline goes below the card modules). It replaced an `overview` home placed automatically, never released. |

Official ids never start with `custom-`. Custom ids always do. A future official
home cannot collide with a home a user already created.

## Modules

| Type | Component | Default span |
| --- | --- | --- |
| `composer` | `ComposerModule` (the chat's `MessageInput`, see below) | full |
| `projectless` | `ProjectlessModule`: the projectless sessions (see "Session modules") | 1 |
| `workspaces` | `WorkspaceList` | full |
| `projects` | `ProjectList` | full |
| `attention` | `AttentionModule`: sessions waiting for the user (see "Session modules") | 1 |
| `drafts` | `DraftsModule`: the user's drafts (see "Session modules") | 1 |
| `recent` | `RecentSessionsModule`: the last touched sessions (see "Session modules") | 1 |
| `active` | `ActiveSessionsModule`: the sessions with a live process (see "Session modules") | 1 |
| `pinned` | `PinnedSessionsModule`: the pinned sessions (see "Session modules") | 1 |
| `bookmarks` | `BookmarksModule`: every bookmarked artifact, grouped (see "Bookmarked artifacts module") | 1 |
| `peerInbox` | `PeerInboxModule`: the peer inbox (see "Peer inbox module") | 1 |
| `shares` | `SharesModule`: the public links, grouped by shared object (see "Shared links module") | 1 |
| `timeline` | `TimelinePanel` for all projects, 30rem box (see below) | 1 |
| `quotas` | `QuotasModule`: the usage quotas, compact (see "Quota modules") | 1 |
| `quotaDetails` | `QuotaDetailsModule`: the usage quotas, detailed (see "Quota modules") | full |
| `statistics` | `ContributionGraphs` for all projects | full |

- Each type appears once per home in this version. The "Add a module" menu offers the missing types.
- A module asks the page for the project and workspace dialogs with the existing window events (`twicc:open-new-project-dialog`, `twicc:open-manage-workspaces-dialog`, …).
- A type unknown to the registry is not shown. It stays in the stored home.

### Session modules

- One base, `HomeSessionListModule`: the sidebar's own list component,
  `SessionList`, for "All projects" (or one project: `projectId`), always in
  compact rows (a home card has no room for the full rows), with the sidebar's
  other list settings ("Show as tree", provider icons; no archived session or
  project). Rows,
  sections, date separators, tree, title scrolling and the row look are the
  sidebar's: nothing is redrawn. A module only gives `sessionFilter`
  (`utils/homeSessionRows.js`): given the sidebar's natural block, in its
  order, it returns the sessions to keep.
- `SessionList` `embedded` mode: no next page (the module decides what it
  loads); no multi-selection, no drag and drop, no tree detach. A click opens
  the session. The rows keep the sidebar's actions menu: its dialogs (rename,
  share, move, trust) are mounted once in `App.vue`, for every page.
- The list sits in a card with the composer module's look (`--block-card-bg`,
  `--block-card-border`), under the module title. The separator lines stop
  where the rows' content does (project icon, state icon), and the first one
  has no top margin.
- The list is as high as its rows, up to 30rem; past that, it scrolls. At its
  ends, the wheel goes on with the home (`overscroll-behavior: auto`; the
  sidebar keeps `contain`). The
  list stays mounted when empty, to count its sessions (`sessionCount`).
- `limit`: the list keeps that many sessions of the natural block at most.
  Once it holds that many, the module's `end` slot shows after the last row
  (`SessionList` `end` slot, `VirtualScroller` `after` slot): a "view all"
  link (`HomeViewAllLink`, shared with the timeline module).
- `recent`: the 10 last touched sessions (`mtime`) of the sidebar's list,
  without drafts. The title leads to the "All projects" sessions list.
  It loads the first page of "All projects" when nobody did (the sidebar's
  paginated load, one shared cursor). Empty: "No session yet".
- `attention`: the sessions with a live process waiting for a response (an
  approval, a question; ephemeral ones included), or with new content to read
  (`isSessionUnread`). No load: the startup load (`loadStickySessions`) puts
  them in the store. Empty: the module renders nothing.
- `drafts`: the user's drafts (`userDrafts`: not the composer's empty slot).
  Independent of the composer's "Drafts" menu, which lists the same drafts.
  No title link (no page lists the drafts). No load: every draft lives in the
  store (IndexedDB of the browser). Empty: the module renders nothing.
- `active`: the sessions with a live process, as the rail lists them
  (`isRailActiveSession`, shared with the rail: an idle session whose only
  activity is a cron is left out). No load: the startup load
  (`loadStickySessions`) puts them in the store. Empty: the module renders
  nothing.
- `pinned`: the pinned sessions of every project. No load: the startup load
  puts them in the store. Empty: the module renders nothing.
- `projectless`: the sessions of the projectless project, all of them, in the
  sidebar's order, without the project column, at most 30. Past 30: "View all
  projectless sessions", which leads to that project's sessions list, as the
  title does. It loads the first page of the projectless project when nobody
  did. Empty: the module renders nothing.

### Bookmarked artifacts module

- The list is the sidebar's own artifacts list, `ArtifactBookmarkList`,
  `embedded` (no count published to the sidebar, no empty state): its rows,
  actions menu, always in compact rows (as the session modules). A click
  opens the bookmark in its project's artifacts page. The title leads to the
  "All projects" artifacts page.
- The home has no project context, so the scope does not filter: every
  bookmark shows. The list's `bookmarkGroups` function (the counterpart of
  `SessionList`'s `sessionFilter`) receives every bookmark, newest first, and
  returns the groups; a separator names each group instead of the date
  buckets. The separator leads with the icon of the group's kind (workspace
  `layer-group`, project `folder`, everywhere `globe`): a workspace and a
  project can share a name. `SidebarListSeparator`'s `icon` prop is optional:
  the sidebar's separators have none. The groups
  (`utils/homeArtifactGroups.js`):
  - `all` scope: the "Everywhere" group;
  - `workspace` scope: the group of the first non-archived workspace, in the
    user's order, that holds its project. A workspace bookmark carries no
    workspace (it shows in every workspace that holds its project): the home
    lists it once. In no workspace: its project's group;
  - `project` scope: its project's group; a worktree's bookmarks go to its main
    repository's group.
- The bookmarks of an archived project are left out.
- Inside a group: newest first. The groups: "Everywhere" first, then the
  workspace and project groups mixed, by their newest bookmark. "Newest" is the bookmark's `updated_at` (creation, rename,
  rescope), the sidebar's sort: the file's own date is not known.
- Same box as the session modules: up to 30rem, then the list scrolls. No
  load: the bookmarks are in the store from the app's boot. Without bookmarks,
  the module renders nothing.

### Peer inbox module

- The body is the inbox dialog's own, `PeerInboxContent`: the pending peer
  requests, the messages awaiting review and the history. `PeerInboxDialog`
  keeps only its title and footer. Its `active` prop (the dialog's `open`, the
  module's `true`) allows the requests: the project filter list and the
  searches.
- The module turns off two options of the content:
  - `filters`: no filter row (peer, project, text), so no search;
  - `soloTitle`: a section alone shows no title. With several sections, each
    shows its title, one step smaller than in the dialog (size m, not l);
  - `routes`: the rows drop their routing lines ("In reply to…", "Sent from
    session…", "in <project>"). A row keeps the peer, the status, the title and
    the message's start.
- The rows' title line carries the message's local project (`ProjectBadge`, at
  its right) in the dialog and here: the routing lines are hidden here, the
  project still shows before the message. A cut title scrolls under the
  finger on a touch screen (`ScrollableText`), its tooltip with a mouse.
- The rows' peer, title and message are at the session rows' size (size s),
  through PeerInboxRow's `--pir-text-size` variable; the dialog keeps its size.
- The rows' tags (status) are reduced: size xs, 1.6em high (a WA tag takes
  the form controls' height, too tall beside the smaller text).
- The header's only action is the peers manager.
- A message row opens its review dialog without the inbox chain: closing it
  comes back to the home, not to the inbox dialog. A pending request row opens
  the peers manager.
- Shown only when the peer system is configured (`usePeerSystemConfigured`,
  the condition of the other inbox entry points). An empty inbox shows its
  empty message.
- The pending requests and the messages awaiting review all show: they are the
  actions. The history keeps its 15 newest rows (`historyLimit`; about 3
  heights of the box on a phone, the box scrolls). When it is cut, the content's `history-more`
  slot holds a `HomeViewAllLink` that opens the full inbox dialog, with its
  filters and search. The dialog has no URL: `HomeViewAllLink` without `to` is
  a button that runs `navigate`, with the link's look.
- No frame around the inbox: each entry (a message, a pending request) is its
  own card on the home's background, with the home cards' look. Up to 30rem,
  then the body scrolls.

### Shared links module

- The body is the "Shared links" dialog's own, `ShareLinksContent`: the links
  grouped by the object they share (a session or an artifact), each group with
  its kind, title, project (`ProjectBadge`) and links (`ShareListPanel`: copy,
  edit, revoke, delete). `ShareManagerDialog` keeps only its title and footer.
- `actionsMenu`: each link's actions are one vertical "⋮" menu (`LazyRowMenu`)
  at the end of the link's line, not a row of icons. The line stays one line:
  only the label gives way. The delete confirmation takes the menu's place.
- The newest 20 objects show (`groupLimit`; a group keeps all its links; about
  3 heights of the box on a phone, the box scrolls). When
  the list is cut, the content's `more` slot holds a `HomeViewAllLink` that
  opens the full dialog (no URL: a button running `navigate`).
- Shown only when a share host is configured (the command palette's condition
  for this screen) and at least one link exists: links are created from a
  session or an artifact, so an empty module has nothing to offer.
- No frame around the list: each object's card sits on the home's background,
  with the home cards' look. Up to 30rem, then the body scrolls. No load: the links are in the
  store from the websocket connection.

### Quota modules

- The readings of one provider come from `useProviderQuota()`
  (`composables/useProviderQuota.js`), shared with the sidebar footer: 5h and
  7d quotas, extra usage, staleness, manual refresh. The providers are the
  enabled ones that track usage (`useUsageProviders()`); a module lists those
  with usage data (`providerHasUsage`). Without any, the module is hidden.
- `quotas`: the sidebar footer's card (`UsageQuotaCard`, extracted from
  `ProjectView`), one per provider, one under the other in one home card. No
  provider cycling: every provider is shown. The row tooltips open above the
  rows.
- `quotaDetails`: the bodies of the sidebar's quota tooltips
  (`QuotaTooltipContent` for 5h and 7d, `QuotaExtraUsageContent`,
  `QuotaStaleContent` when the data is stale), each in its own card. The cards
  of every provider share one grid, as many per line as fit
  (`UsageQuotaDetails`, one per provider, has `display: contents`). The
  extra usage and stale cards get a title line (provider, block name): in the
  sidebar, their row says what they are.
- With both the 5h and 7d quotas (the 5h one not hidden by the settings), one
  card holds the two periods: the provider's name once, the 5h body, a line,
  the 7d body. The bodies drop their provider (`QuotaTooltipContent`
  `showProvider`, on by default: the tooltips do not change). Each period
  keeps its "View graph" button, which opens the graph on that period; the
  provider's usage page shows once, with the 7d period. With one period, the
  card holds the tooltip's body as is.
- "View graph" opens `UsageGraphDialog` for that provider.
- Only the card around the content is the home's (block-card colours, panel
  border and radius). The content is the sidebar's and the tooltips': the
  sidebar footer and its tooltips do not change by one pixel.

### Adding a module

1. Write the component in `frontend/src/components/home/modules/`.
2. Add an entry to `HOME_MODULE_TYPES` (type, icon, spans, default span,
   `placeholderHeight`, lazy `load`). A module that loads its own data calls
   `holdHomeModuleUntil()` (see "Loading").
3. Add `home.modules.<type>.label` to every catalog.
4. Add it to the `complete` official home, with its column.

`homeConfig.test.js` checks the catalog keys and the official homes.

### Timeline module

- On several columns: the list scrolls in a 30rem box under the header. At its top or bottom end, the scroll goes on with the home (no `overscroll-behavior: contain`).
- On one column (a phone), the box takes most of the screen and an endless list would never let the scroll reach the home. There, the box holds the newest 30 events only (`TimelinePanel` `maxEvents`, within the feed's first page of 50: about 3 heights of the box), and the list ends with a "View the whole timeline" link to the Timeline tab of all projects (the panel's `end` slot, the last row of the list). The grid gives its column count to the modules (`HOME_GRID_COLUMNS`).
- The gap between the title and the list belongs to the header, outside the scroll box: the first day separator has no top margin.

### Composer module

The chat's composer (`MessageInput`, whole: snippets, agent settings,
attachments) with a project picker (`NewSessionProjectPicker`, the picker of
the rail's "+": projectless session, new project, worktrees and their
creation). A later change of the composer applies to both places.
The module has no title. One card, with the look of the home's cards
(block-card colours, panel border and radius), holds the target sentence,
the "Drafts" menu at its right, and the composer. The sentence is "New
session in <project>", or "New <projectless> session" for the projectless
project (`<i18n-t>`: each language places the link). The link reads as a
link, not a button, and opens the picker. The card is at most 50rem wide,
centered in the module.

- The sentence and the "Drafts" button are one line of text high. The button
  goes to a line of its own, still at the right, when both do not fit (a long
  project or worktree name). They line up with the inside of the text area's
  border.
- One padding on every side of the card (`--composer-module-padding`, measured
  to the top of the capitals above the sentence): `s`, `m` from a 32rem wide
  module, never more (`l` was too much). The gap between the sentence and the
  input grows by as much.
- No collapse button: `MessageInput` `collapsible` is false (no conversation to
  free room for).
- The agent-settings button (home and chat) is a neutral pill, the same in
  light and dark: a gradient of the raised surface, 70% behind the model to 20%
  towards the settings, with the quiet neutral border. On hover, both stops
  rise to 100%, animated (`--wa-transition-normal`). Flat: none of the raised
  buttons' depth shadow and top light. Only as high as its content, centred in
  the row. It shows the
  model, the effort bars, the permission glyph, fast when on, and the chevron
  (`AgentSettingsSummary`, its own renderer). A value that differs from the
  default gets a dashed underline, but not in a draft: before the session
  starts, every setting is free. The settings icons (provider, effort,
  permission, fast) show the same ink height, centred on one line, in `em`,
  here only. Every icon, the chevron too, gets the same `1.1em` box: the
  browser paints each SVG snapped to a whole CSS pixel from its box's top, so
  boxes of different heights land up to half a pixel apart. Measured on the
  rendered pixels: the effort, provider and permission glyphs fill their box;
  the bolt overflows it and is scaled down (`GLYPH_INK`, `scale`, paint only).
  The chevron is scaled to about the `xs` size and only centred. The gaps
  follow the composer's width: `2xs` at 20rem up to `s` at 36rem, never more. When room runs out:
  the provider icon goes first, whole; then the model name shrinks with an
  ellipsis down to its first two letters and the ellipsis (Blink keeps one
  character before an ellipsis and clips the ellipsis below that), then to its
  first letter alone; only then the settings icons and the
  chevron go, whole, the last one first, and the name stays at its first
  letter. An item that goes is removed: the pill always has the width of what
  it shows. The composer measures the room left to the pill (a slot that takes
  the free width of the actions row); the summary reads the natural width of
  each item on an invisible copy and picks what to show. Below 21.5rem the
  paddings tighten.
- The settings popover fits the room around the pill, which can sit anywhere
  in the scrolling home. It opens above when it fits there whole, else on the
  side with the most room. Its height is then capped to the room on that side
  (8px from the viewport edge), and its content scrolls. It keeps its
  horizontal position while the pill's width changes, but follows a page
  scroll. A scroll that reaches the end of its content does not scroll the
  page.

The module shows one draft, its slot:

- Empty slot: a virtual draft (`createDraftSession(…, { virtual: true })`). It
  lives in the store only: never stored in IndexedDB, out of the session lists
  (`virtual` is skipped like `hidden`). It starts in the most active project,
  read when the slot empties. Choosing another project replaces it.
- From its first character or attachment, `materializeDraft` makes it a real
  draft: stored and listed like any draft. Choosing another project moves it
  (`moveDraftToProject`): text, title and attachments stay (staged uploads do
  not depend on the project); provider, agent settings, hybrid flag and layout
  are resolved again.
- Send opens the session (`projects-session`). Cancel deletes the draft without
  leaving the home (`stay-on-cancel`). "Keep as draft" (`keep-draft-action`)
  leaves it among the drafts. Each empties the slot, as a draft sent or deleted
  elsewhere.
- The "Drafts" menu lists every draft, most recent first. A picked draft shows
  in the slot; the previous one stays a draft. The count reads the root-session
  index; the entries are built only while the menu is open.
- The slot's draft id survives a reload (`localStorage`, per browser like the
  drafts).
- A draft sent without a title: `handleDraftNeedsTitle`
  (`composables/draftTitleRequest.js`, shared with the session page). Manual
  titles: the session page opens the rename dialog once shown
  (`requestRenameDialog`).
- Files and text dropped anywhere on the home go to this composer, with the
  chat's handling (`useComposerDrop`, `ComposerDropOverlay`). Not in edit mode.
  The home has no sidebar, so a session dragged as a link cannot reach it.

## Grid

- Columns: `clamp(floor((width + gap) / (minWidth + gap)), 1, maxColumns)` (the home's column limit, at most 6). Gap: `--wa-space-xl` (2rem); minimum column width: 18.75rem (300px at 16px). Both follow the font size: the grid measures them in CSS pixels on two hidden sizer elements, which its `ResizeObserver` watches.
- A span is clamped to the column count. `"full"` covers every column.
- Users keep a spatial memory of the home ("that info is on the right"). So a module never changes column on its own: not when a module grows, shrinks, empties or fills, not when another module moves. Only the modules below it, in its columns, move up or down.
- User columns: the user chooses each module's column (edit mode). It is stored as a position across the width, `{ index, of }`, once for every device. On a grid of N columns the module starts at column `floor(index × N / of)`, moved left when its span does not fit (a module on columns 2 and 3 of 3 goes to columns 1 and 2 of 2). On a narrower grid, neighbouring columns merge: the left stays left, the right stays right. Columns 1..6 of 6 on 4 columns: 1, 1, 2, 3, 3, 4; on 3: 1, 1, 2, 2, 3, 3; on 2: 1, 1, 1, 2, 2, 2.
  - The weak case: a home arranged on fewer columns than the screen has leaves columns empty (3 columns shown on 6: columns 1, 3, 5). A module dragged there on that screen fills them, and still falls back into its column on the narrower screen. Spans growing in proportion would avoid the gaps, but a span is absolute (two columns stay two columns), and between 4 and 6 columns the modules would overlap.
- In a column, the modules follow the home's list order. In one column (phone), the list order is the vertical order.
- Automatic placement, a fallback for a module without a column (data written before the columns, a column dropped as invalid): in list order, the module goes to the lowest run of `span` adjacent columns, the leftmost on a tie. "Lowest" counts each module's nominal height, its type's `placeholderHeight` (registry), never its content of the moment: the column depends only on the order, the spans and the column count.
- The first change to a home placed automatically (move, size, add, remove) saves the column every module shows in right now (`shownColumns()` of the grid): nothing moves when it is saved.
- The vertical position follows the measured heights: each module starts below the real end of the modules above it, in its columns.
- In one column (phone), the list order is the vertical order.
- A module that renders nothing (height 0) takes no room, but keeps its column (and its weight in the automatic placement). Example: projectless without a projectless session.
- The grid measures its width and each module with `ResizeObserver`. Modules are absolutely positioned and move with transforms. Transitions are off with reduced motion.
- A module moves with a transition only once it has been placed with a height (`is-placed`, two frames after): its first place is set at once. Before this, a module not loaded yet measured 0px, every such module sat at (0, 0), and each one glided from the grid's top-left corner when it arrived.

### Loading

The home is laid out at once, with a placeholder in each module's place, then
each module replaces its placeholder when it is ready. On a home already shown
(the module code and data are here), nothing shows but the modules.

- Each module renders through `HomeModuleHost`. Its component comes from a
  cache shared by every grid (`homes/moduleComponents.js`): a module whose
  code is loaded mounts at once.
- Until the module is ready, a placeholder gives its height: a title bar and
  the home cards' box, quiet, with a slow light sweep (none with reduced
  motion or reduced effects). The module renders under it, hidden and out of
  the flow, so it mounts and loads its data.
- Placeholder height, in rem: the module's last measured height on this device
  (`homes/moduleHeightCache.js`: `localStorage`, never synced; one entry per
  home, module, effective span and column count; written one second after the
  last change, not while editing; 300 entries at most, oldest first out), else
  its type's `placeholderHeight` (registry). It is only the placeholder's
  height: the ready module takes its real height, and the grid follows it.
- Ready: the component has mounted and nothing inside holds it, or after 4 s
  at most. `holdHomeModuleUntil(isLoaded)` (`composables/useHomeModuleReady.js`)
  holds the module until its data is here: Recent sessions and Projectless
  sessions (their first page), the timeline (its first page, in
  `TimelinePanel`), the statistics (the first daily activity read, in
  `ContributionGraphs`). Outside a home module, the call does nothing.
- The placeholder fades in after 150 ms: a module ready sooner shows at once,
  with no placeholder and no entrance. A module ready later enters with the
  home cards' fade and rise (`home-card-in`), 50 ms after the module ready
  just before it (`homes/moduleEnter.js`: 6 steps at most; the count starts
  over after 400 ms without an entrance); its placeholder fades out.
- A module that renders nothing is ready with a height of 0: its placeholder
  closes, and its remembered height is 0 for the next time.
- A grid that fits in the room under the header is centred vertically in it (`justify-content: safe center`): a composer-only home sits in the middle of the screen. The page's bottom padding equals the header's bottom margin (`xl`), so the centre is exact. A taller grid starts under the header, as before. A centred module that grows (the composer, on a long message) grows upward and downward.

## Edit mode

- Official home: "Customize a copy" opens the copy dialog. The copy opens in edit mode.
- Custom home: the pen button or "Edit this home" in the home menu.
- In edit mode each module shows a toolbar: drag handle, name, size menu, remove button. Each module keeps its real height, so the layout is the one seen out of edit mode: a gap seen before entering edit mode is still there to fill. The dashed frame is drawn over the module and the toolbar lies over its top, so neither takes room. The content is inert. Only a module that renders nothing grows, to the toolbar's height, so it can be grabbed.
- The edit bar (sticky): "Add a module", "Max columns" (1..6), "Done".
- Every change is saved at once (`update_homes`).

### Drag and drop

One Pointer Events gesture (`dragGesture.js`):

| Pointer | Start |
| --- | --- |
| Mouse | After a 4px move. |
| Touch, pen | After a 400ms press that stays within 8px. A move before that scrolls the page and cancels the drag. |

- An active touch drag cancels `touchmove`, and it locks the page scroll (`utils/scrollLock.js`): hidden overflow, and any scroll that still lands is undone. Cancelling `touchmove` is not enough: Firefox for Android pans the page once its own long press fired (500 ms), whatever the page cancels. The long press does not open the context menu.
- The page auto-scrolls near the viewport edges, on both axes, through the lock. The edge zone is about a seventh of the viewport (40 to 100px), so the finger does not have to touch the edge. The speed grows with the depth in the zone. The top zone starts below the sticky edit bar. Auto-scroll waits for a first move: a module pressed near an edge does not scroll away at once.
- Escape cancels.
- During the drag the other modules move to the preview. A dashed placeholder marks the drop slot. Only the module's old and new columns move.
- Drop (`pickDrop`), computed on the other modules laid out without the dragged one, so it does not flicker:
  - Column on this screen: the one under the module's left edge, moved left when its span does not fit.
  - Place: below every module of those columns whose middle is above the dragged module's middle. In the list, right after the last of them (else right before the first module below it).
  - Stored column: the one of the module just above it that starts in the same column, else of the module just below it, else the column itself. Where columns merged (a home arranged on 4 columns, edited on a phone), "under that module" keeps the module with that neighbour on every screen: dropped between the end of one column and the start of the next, it joins the column above.
  - A full-width module keeps its column; only its place changes.
- A new module goes to the bottom of the lowest run of columns its span needs, on the screen where it is added.

### Keyboard

The drag handle is a button. Up and Down move the module one place in its
columns, Home and End to their top and bottom. Left and Right move it to the
next column, at the same height (the drop rules above). The handle's label and
an `aria-live` region give the column and the position in it.

## Settings → Home

- **Default home**: any home. A hidden home becomes visible when chosen.
- **Available homes**: every home in menu order.
  - Reorder handle (drag or keyboard).
  - Visible switch. The default home is always visible.
  - Copy (any home), rename and delete (custom homes). Delete asks for an inline confirmation.
- "New home" creates an empty custom home.

The home menu's "Manage homes" opens the settings on this section
(`twicc:open-settings-section`, `detail.section = 'home'`).

## Not in this version

- Module options (for example a timeline limited to one workspace) and several modules of one type.
- Per-device arrangements.
- A help page for homes.
- Other new-concept modules. They plug into the registry.

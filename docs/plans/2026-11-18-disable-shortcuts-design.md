# Per-shortcut disabling — design

Status: draft spec. Date: 2026-11-18.

## Intent

A user can switch off any keyboard shortcut one by one, from the **Shortcuts** section of the settings.
Typical reasons: a conflict with an OS, browser or extension shortcut, an accidental trigger, or a habit from another tool.

## Goals

- A checkbox in front of every row of the Shortcuts section.
- A disabled shortcut does nothing. The key combination behaves as if TwiCC did not know it.
- The choice is stored per device.
- A shortcut added in a later version is active by default for everybody.

## Non-goals

- No rebinding (no custom key combinations).
- No profiles, no export/import, no sync between devices.
- No "disable all" master switch.
- No change to the shortcuts that are not listed in the Shortcuts section (menu navigation, `Escape` to close a dialog, arrow keys in lists, etc.).

## Anti-goals

- A shortcut that looks disabled in the settings but still fires somewhere is a failure. Coverage of every detector is the main risk of this work.
- Disabling a shortcut must not disable the non-keyboard way to run the same action (command palette, buttons, tooltips' actions).
- A disabled shortcut must not swallow the key event (no `preventDefault` / `stopPropagation`). The browser, the OS or the focused widget must see it as usual.

## Scope: what can be disabled

**Every row** of the Shortcuts section, including:

- global combinations (palette, search, switchers, sidebar toggle);
- session and project tab navigation (jump, previous/next, last), layout maximize/minimize, composer focus/navigation, hybrid toggles;
- composer behaviour keys: send, agent settings, history (`!`, `PageUp`);
- composer trigger characters: `@` (file picker) and the command activation characters (`/`, `$`, … per provider);
- pending-request submit, session find / next / previous match, editor toggle-edit;
- triple Escape (emergency stop) and Shift + triple Escape (hard kill);
- terminal combinations `Ctrl+C` (copy instead of signal) and `Ctrl+Shift+C`.

**One row cannot be disabled:** terminal `Ctrl+D` (EOF). TwiCC has no detector for it: the key goes to the PTY unchanged.
That row stays in the list as information, **without a checkbox**.
The registry marks each row as toggleable or informational. Only toggleable rows need a detector (see "Guard against drift").

When a terminal shortcut is disabled, the key falls back to the plain terminal behaviour (the byte or sequence goes to the PTY as for any other key).
When a trigger character is disabled, the character is typed as ordinary text and opens no picker.

Some rows stand for a family of keys (jump to tab 1–9, previous/next, last).
A family is **one row, one checkbox, one id**. We do not split families.

## Storage

- A new **local-only** setting `disabledShortcuts`: a list of shortcut ids. Default: empty list.
- It lives in `SETTINGS_SCHEMA` (localStorage), like other per-device settings. It is not a synced setting and does not go through the backend.
- We store the **disabled** ids only. An id unknown to the current code (removed or renamed shortcut) is ignored and harmless.
- A shortcut with a dynamic id (the per-provider command activation characters) uses an id derived from the character, so the choice follows the character and not the provider.

## Design

### One registry as the single source of truth

A frontend module declares every shortcut once: stable id, group, keys to display, and the i18n key of its description.

- The Shortcuts section renders from this registry. It replaces the hard-coded `shortcutGroups` list.
- Every detector asks the registry's helper `isShortcutEnabled(id)` before it acts.
- A new shortcut must be added to the registry. That is the rule that keeps the settings panel and the behaviour in sync.

The registry holds identity and display data only. Matching logic (which key event means this shortcut) stays in each detector where it is today.

### Gating happens at the key detector

The check goes where the keyboard event is recognised, **not** where the action runs.

Reason: several actions are also triggered by non-keyboard paths through the same internal events. Examples: the command palette dispatches `twicc:terminal-tab-shortcut`, `twicc:workflow-tab-shortcut` and `twicc:toggle-session-search`; the session header and the session view dispatch `twicc:toggle-session-search`, `twicc:goto-*` and `twicc:toggle-hybrid`; the composer snippet buttons open the history, file and command pickers.
Gating at the event listener or at the action would break these paths. Gating at the detector keeps them working.

A disabled shortcut makes its detector behave as if the combination did not match: the detector does not run its action, does not call `preventDefault`, and does not stop propagation.
Other branches that handle the same keys keep working (for example, `Alt+Shift+←/→` is two rows on two route families).

### Detector inventory (must be complete)

Every place that recognises a listed shortcut must be gated.
The known places today are listed below. The implementation starts by **re-checking this list against the code** and extends it if needed.

| Area | Detector location |
|---|---|
| Global keys: palette, search overlay, session switcher, sidebar toggle, tab navigation (session, project, terminal, workflow), agent settings, composer focus / go input / go pending, hybrid toggles, toggle-edit, layout maximize/minimize, triple Escape | `handleGlobalKeydown` in `frontend/src/App.vue` (and its keyup counterpart for the switcher) |
| Session find (`Ctrl/Cmd+F`) | the `App.vue` branch (it first tries the active CodeMirror search, then the session find bar) |
| Next / previous match (`F3`, `Shift+F3`) | the F3 handlers in `SessionItemsList.vue` and `SessionSearchBar.vue` |
| Composer send (`Ctrl/Cmd+Enter`) | `MessageInput.vue`: the main keydown handler **and** the async-question keydown handler |
| Composer history keys | `MessageInput.vue` keydown (`PageUp` row) and the text-change detection of `!` |
| Composer trigger characters `@`, `!`, and the command activation characters | text-change detection in `MessageInput.vue` (these are **not** keydown detectors) |
| Pending-request submit (`Ctrl/Cmd+Enter` in a pending request) | `usePendingRequestSubmitShortcut.js` (used by most pending-request bodies) **and** the two bodies that do their own detection: `claude_code/PendingRequestBody.vue`, `codex/PendingRequestBody.vue` |
| Terminal combinations | `frontend/src/composables/useTerminal.js` |

The check for a given row lives in **one shared place** (the registry helper). Detectors that duplicate the same logic (pending-request bodies) all call it.

### Semantics of shared and special detectors

A detector can serve several rows, or several detectors can serve one row. The rules:

- **Rule 1: gate by row, per key event.** Each row gates exactly the key events it describes. A disabled row never disables a sibling row that shares code or keys.
- **Rule 2: no leak.** When a row is disabled, its key event must not trigger a *different* TwiCC shortcut as a side effect. Example: `Alt+Shift+PageUp/PageDown` is today swallowed so that it never reaches the composer's plain `PageUp` history shortcut. If the chord row is disabled, the chord must still not open the history. We close this leak at the **receiving side**: the composer's `PageUp` history detector ignores a key event that carries **`Alt` and `Shift` without `Ctrl` or `Meta`** (the exact chord, as the global detector matches it). `Alt+PageUp` alone keeps opening the history, as today. With an empty `disabledShortcuts`, the chord is still swallowed by its own detector before it reaches the composer. The rare case where a blocking overlay lets the chord through today is accepted as a difference. The anti-goal "no swallow when disabled" then holds without exception. The chord row and the `PageUp` history row are independent.
- **Triple Escape** (`App.vue`): plain and `Shift` variants are two rows on one counter. The variant is read **per press**, from that press's own `Shift` state. A press of a disabled variant is ignored: it does not count, and it does not reset the counter. A disabled variant never falls back to the other one. Both disabled: nothing counts. The new check goes before the existing Escape logic. The existing early exits of that last block stay as they are.
- **Session switcher:** ``Ctrl+` `` (recent) and ``Ctrl+Shift+` `` (displayed) are two rows on one engage branch. The row is checked **at engage time only**. Once open, the in-panel keys (arrows, `Escape`, `Shift`) and the keyup commit are not gated, with one exception: the `Shift` flip (it works in both directions) is ignored when the row of the **target** list is disabled. An ignored flip leaves the panel in its current list.
- **`Ctrl+C` and `Ctrl+Shift+C`** (terminal) share one branch. Each row is independent: disabling one leaves the other working. A disabled combination goes to the PTY like any other key. The mobile/touch key handling in the same file is not a listed shortcut and does not change.
- **`Ctrl/Cmd+Enter`** appears in two rows (composer send, pending-request submit), plus unlisted handlers. Only the detectors of the first two rows are gated. Other `Ctrl/Cmd+Enter` handlers (goal block, selection comment, code comment) are not listed rows: they stay active, and their behaviour is unchanged.
- **Find:** disabling the `Ctrl/Cmd+F` row removes TwiCC's own detector: the session find bar **and** TwiCC's open/close toggle of the editor search. The CodeMirror editor's built-in search keymap is not a TwiCC row and stays active inside editors. `Enter` / `Shift+Enter` in the find bar are not rows and are not gated; only `F3`/`Shift+F3` are.
- **History rows:** `!` and `PageUp` are two rows with two ids (`!` is detected in the text-change handler, `PageUp` in the keydown handler). The `ArrowUp`-at-first-line path and the snippet-bar buttons are not listed rows and stay active.
- **One row, several descriptions:** a row whose description changes with the context (for example the `Alt+Shift+PageUp` row, with pending-only and hybrid variants) keeps **one id and one checkbox**.
- **Keys of a family outside the row's range:** on project routes the tab chord also swallows digits the project row does not list (`6`–`9`, `0`). These keys belong to no row. Their behaviour does not change.
- **Route-dependent rows:** the same chord can be two rows on two route families (session tabs vs project tabs; terminal vs workflow tabs). The check uses the row of the current route family.
- **Conditional rows:** rows shown only in some conditions (hybrid toggles, per-provider command characters) keep their stored state while hidden.

### Settings UI

- Each row gets a checkbox in front, checked when the shortcut is active.
- Unchecking adds the id to `disabledShortcuts`. Checking removes it. The change applies at once.
- A disabled row stays visible, in a muted style, so it can be re-enabled.
- Labels and any new text use i18n (catalogs under `frontend/src/i18n/locales/`).
- The command-activation rows stay generated from the enabled providers, as today.

### Other places that show key hints

If another part of the UI displays a shortcut hint (tooltip, palette entry, help text), it must not advertise a disabled shortcut.
The implementation checks for such places and hides or adapts the hint. Static help prose that describes the default shortcuts may stay as is.

## Constraints

- No new dependency.
- No backend change. No migration.
- HMR traps in `CLAUDE.md` apply (no static import of `router.js` from utils/composables/stores; avoid store↔composable cycles).
- The check must be cheap: detectors run on every keydown.
- Behaviour with an empty `disabledShortcuts` must be identical to today's behaviour.

## Guard against drift

Two automated guards are part of the work:

1. Every **toggleable** id in the registry is referenced by at least one detector, and every detector uses an id from the registry. Informational rows (terminal `Ctrl+D`) are exempt. Rows with dynamic ids (command activation characters) are covered by a different check: the detector and the registry derive the id with the same helper.
2. A test per detector family shows that a disabled id makes the key do nothing (no action, no `preventDefault`).

The exact form of these guards is left to the builder.

## Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. Registry of ids + guard in each existing detector** | Small change per handler, same behaviour when nothing is disabled. Needs a complete detector inventory. | **Chosen** |
| B. One central key dispatcher driven by the registry | Single place for matching, but rewrites fragile handlers (switcher, overlays, triple Escape, terminal). High regression risk. | Rejected |
| Gating at the action/event listener | Breaks the command palette, which reuses the same events. | Rejected |
| Synced setting (shared across devices) | Shortcut conflicts depend on OS, browser and keyboard. A phone has no keyboard. | Rejected: local per device |

## Left to the builder

- Registry file name and location, id naming scheme, helper API.
- How the settings store exposes the list (getter, toggle action).
- Exact visual style of the checkbox and of a disabled row.
- Form of the drift guards and of the tests.
- The id scheme for the dynamic command-activation rows.

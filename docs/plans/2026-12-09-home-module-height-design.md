# Home module height — design

A user can choose the maximum height of a home module, from a short list of named levels. Today every module is capped at 30rem, hard-coded in its CSS, and the user cannot change it.

Builds on [Home modules](2026-12-06-home-modules-design.md). Terms (home, module, span, edit mode) are those of that document.

## Goals

- Per module, in edit mode, the user picks a height level, next to the column span.
- A home without the setting keeps today's look: the default level is 30rem.
- The levels are named, not free numbers.

## Non-goals

- No free rem or pixel input.
- No "no limit" level. It may come later.
- No official home changes: they keep the default level.
- No min height, no fixed height: a module is never taller than its content.

## Levels

| Level | Max height | ≈ px at 16px/rem |
|---|---|---|
| Compact | 15rem | 240 |
| Small | 22rem | 350 |
| **Normal (default)** | **30rem** | **480** |
| Large | 45rem | 720 |
| Extra large | 60rem | 960 |

The level is a cap, not a size. A module with little content stays short, whatever its level.

The cap applies to the module's body, below its title and header. Where a module draws its list in a card, the card's padding and borders count inside the cap, as they do today at 30rem.

## Which modules

| Concerned | Not concerned |
|---|---|
| Workspaces, Projects, Projectless, Attention, Drafts, Recent, Active, Pinned, Bookmarks, Peer inbox, Shares, Timeline | Composer, Quotas, Quota details, Statistics |

- A module type declares in the registry whether it takes a height level. The edit-mode control shows only for these.
- **Timeline** changes from a fixed 30rem box to a cap. A new user with few events sees a short module.
- **Workspaces** gets what Projects has: its tiles scroll in a box under the header, up to the cap. The header (switch, manage, create buttons) stays in view. Below the cap, the module keeps its natural height.
- Every other concerned module already scrolls its list at 30rem: it now scrolls at the chosen cap.
- **Timeline** keeps the cap in its one-column short mode too. While it loads or has no event, it shows its content's own height (the loading or empty state), not an empty box of the cap's size. The cap is a maximum: once the events exceed it, the list scrolls.

## Data

- A module entry gets an optional `height`: the level name (`compact`, `small`, `large`, `xlarge`).
- A level name matches exactly: case-sensitive, no trimming.
- `normal` is never stored: a missing, unknown, non-string or literal `normal` value means normal, and both sanitizers drop it, so the stored module has no `height` key. A home saved before this change behaves as before.
- The frontend normalizer and the backend sanitizer of `homes.json` apply the same rules. They stay mirrors, as for `span`. Both stay blind to module types: they check the level name only. A `height` on a type that takes no height is kept and ignored, as an unknown type is kept today.
- An older TwiCC drops `height` when it rewrites `homes.json`. This loss is accepted.
- The level names and their rem values live in one frontend place.

## Behaviour

- **Layout.** The grid places modules in columns from each type's nominal height. A module's nominal height is the smaller of its type's value and the cap plus 1.5rem (the title's allowance, the gap between Timeline's nominal 31.5rem and its 30rem box today). Normal and larger levels leave it unchanged. A Compact module so weighs less than a Normal one. The weight only decides the column of a module with no stored column. A module with a stored column keeps it. Changing a level freezes the current columns of the home's modules, exactly as changing a span does. A larger cap does not raise the nominal height: the real height depends on content.
- **Placeholder.** The loading placeholder uses the same capped nominal height. The remembered measured height of a module keeps its role. A remembered height belongs to the level it was measured at. A module whose level changed, here or on another device through sync, shows its nominal height until it is measured again. A remembered height saved before this change counts as Normal.
- **Edit mode.** A height dropdown sits beside the span dropdown, with the same look and keyboard behaviour. It shows for every concerned type, whatever the module's content. It shows the current level's name. Choosing a level saves at once, like the span.
- **Sync.** The level is part of the synced `homes.json`, like the span and the column.
- **Small screens.** The level applies at every screen size. No special case for one column.

## i18n and docs

- Level names, the dropdown label and its accessible name use i18n, in every catalog.

## Tests

- Normalization (frontend and backend): valid, missing and unknown levels, and a type that takes no height.
- Grid: a level change updates the weight and the cap of the module.
- Workspaces: the box scrolls above the cap and keeps its natural height below it.

# Expandable user messages implementation plan

> **For agentic workers:** Follow the tasks in order using the native execution workflow.

**Goal:** Add reversible collapse to long user messages in the experimental chat mode.

**Architecture:** Each chat list owns the viewport budget and the set of expanded message keys. The row owns content measurement and renders the same message body in both states. The list preserves the reader's scroll offset when the visible content permits it.

**Tech stack:** Vue, Pinia, VirtualScroller, Node test runner.

**Spec:** [Expandable user messages](2026-12-04-expandable-user-messages-design.md)

## Global constraints

- Keep the current half-viewport limit and full first-line minimum.
- Keep failed-send actions accessible and keep shared read-only transcripts outside the experimental chat setting.
- Use the existing footer and localized labels.

## Tasks

- [x] Test and implement the viewport budget, per-message expansion state, optimistic key handoff, and search expansion in `SessionItemsList.vue`. Remove the anchor-only clamp storage and keep the send-anchor placement logic.
- [x] Test and implement the two footer states in `SessionItem.vue`. Keep the rendered message and toggle button mounted across both actions. Add translations in all five catalogs.
- [x] Test and implement scroll preservation. Opening or closing keeps the current reading offset when available. If closure hides the reading position, keep the visible following row in place or show the nearest retained line. A new scroll gesture cancels pending correction.
- [x] Run the targeted frontend tests and exercise both actions on historical messages with the real virtual scroller in a browser.

## Review focus

- Two long messages keep independent expansion state across virtualization.
- Composer resize updates the limit for previous messages.
- Search reveals the match in an otherwise collapsed message.
- Opening near the end of the list and closing from inside a long message preserve available reading positions.
- The setting, renderer and row changes never move the reader back to the original send anchor.

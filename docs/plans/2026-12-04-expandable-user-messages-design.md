# Expandable user messages

## Behavior

- The experimental send-anchor setting also enables collapsible user messages in chat lists, including message history.
- Reuse the current height limit: half the visible message list, including the bubble footer. Keep the first full line and any attachments above it visible, even when they exceed that limit.
- A long message starts collapsed. Its footer offers **Show more** when collapsed and **Show less** when expanded. Keep the expanded state by message so scrolling a row out of view does not collapse it.
- Search results inside a collapsed message open it before navigation so the match is visible.

## Scroll position

- On expand, keep the visible text at its current screen position, even after the reader scrolls away from the original anchor.
- On collapse, keep the current position when the text there stays visible. If it disappears and the following row was already visible, keep that row in place. Otherwise show the closest retained line.
- Preserve the existing message renderer through both actions. This avoids a temporary height change from rebuilding Markdown or attachments.
- Apply any scroll correction only for the current toggle. Stop correcting if the reader starts scrolling.

## Approaches

- Reuse the current clamp and store the toggle state by message. Use the existing scroller geometry to keep the reader's offset where the remaining content permits it. This approach supports visible text at either end of the viewport.
- Always align the message to the top on toggle. This is simpler, but it moves visible text after the reader scrolls. It does not meet the scroll-position requirement.

# Reveal the last text block at turn end

## Behavior

- In experimental anchor mode, watch the Timeline's logical turn endings for the active chat after a local send.
- Identify the ending by its references to that send. Select the last assistant text block in that turn with the same grouping as the single chevrons.
- Leave the view in place once it has reached the start of that block. Cancel when the sent message begins below the viewport.
- After a manual scroll, wait until 30 seconds after the last viewport movement or navigation action. Recheck the viewport, ownership and turn before moving.
- Align the text start with the top of the message list. If the remaining transcript fits, stop at the actual bottom. A new send, a hidden chat or a new scroll gesture cancels an in-flight reveal.

## Implementation

- [x] Resolve the Timeline boundary and transcript text target using provider source references.
- [x] Add a session-scoped reveal controller with tests for idle timing, visibility and cancellation.
- [x] Connect the controller to the anchored chat and the existing virtual scroller.
- [x] Verify the new behavior in frontend tests and a narrow browser viewport.

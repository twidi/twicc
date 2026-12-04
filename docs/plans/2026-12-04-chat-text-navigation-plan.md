# Chat text navigation

## Design

- Conversation mode has four buttons. The existing block jumps use single chevrons.
- Other display modes have six buttons. The existing block jumps keep their double chevrons. The inner single chevrons jump between user and assistant text blocks.
- Adjacent text rows from the same side form one target. Timeline events and status rows neither become targets nor split blocks. Visible or collapsed tool groups split assistant text.
- Both directions use the same text block starts. A jump to the preceding start still works when the margin of a user bubble overlaps the assistant block's landing position.
- Disable a button when its destination is unavailable. Use the same behavior in the live transcript and shared transcript.

## Implementation

- [x] Test the text block boundaries and scroll targets in `frontend/src/utils/chatBlocks.test.js`.
- [x] Reuse the current navigation queue in `frontend/src/composables/useChatNavigation.js` for both block sizes.
- [x] Wire the display mode and the additional buttons in both transcript lists. Localize the two controls.
- [x] Run the navigation, projection and share-viewer tests.

# Move a session to another project

## User action

From a session's sidebar menu, choose **Move to another project…**, directly below **Edit project**. A dialog identifies the session and its current project. It offers the usual project selector, **Cancel**, and **Move**. This release adds one entry point. The CLI, internal and external MCP tools, and RPC API are outside its scope.

The action moves a saved Claude Code or Codex session through its provider. The session keeps its identity and history. The existing [session re-home design](2026-12-04-session-rehome-design.md) governs sidebar placement, the open session, subagents, and the single move event. A spawned TwiCC session with its own provider session can move independently. Provider subagents, drafts and ephemeral sessions have no independent move action. TwiCC's existing session availability rules apply. Hybrid sessions show a disabled action with the reason, including when stopped.

The timeline attributes a matching change to the user who submitted the move in the UI. It appears under “You”.
An independent change detected by TwiCC keeps the automatic author. The event keeps the observation time even if the provider replies later.

## Choosing the destination

The [destination creation design](2026-12-05-session-move-destination-picker-design.md) extends the rules below. A usable source repository can also appear to create its first worktree, and an empty destination list still offers project creation.

Keep the usual project and worktree hierarchy, project badges and workspace ordering. A target must be an eligible project from the usual picker and have an existing directory. Moving to that directory through the session's provider must resolve to the selected TwiCC project. The providers can identify the same directory differently for some long paths and Unicode names. Apply these rules to individual worktrees too.

- **From a main repository:** keep the source visible as a non-selectable parent when it has eligible worktrees. Each eligible worktree remains selectable. Omit the source when it has no eligible worktrees.
- **From a worktree:** keep its eligible main repository and sibling worktrees selectable. Exclude only the current worktree from the destinations in that family.
- Preserve a parent row when it is needed to reach an eligible worktree, even if the parent's directory is unavailable. The row itself cannot be selected.
- Start with no destination selected. If none are available, explain this in the dialog and leave **Cancel** available. Enable submission only for a valid choice.

## Project trust

Compare the **effective** TwiCC trust of the source and selected destination, including inheritance. An unresolved decision gives no trust. Use the existing **Edit project** trust fields and their meanings: inherit, trusted, untrusted, inherited status, and propagation. Show these fields inside the move dialog when the table calls for them. Load the destination's current values on each selection. Save only choices the user confirms for that destination.

| Destination and source | Claude Code | Codex |
|---|---|---|
| Destination trusted, source trusted | Move directly. | Move directly. |
| Destination trusted, source untrusted or unresolved | Warn that the session will enter a trusted project. Allow the move. | Same warning and action. |
| Destination untrusted or unresolved, source trusted | Explain that Claude Code requires a trusted destination. Show the trust fields. Enable **Move** once the choice gives effective trust. | Explain the difference. Offer the trust fields. Allow **Move** with the existing trust decision. |
| Neither project has effective trust | Same requirement and fields. | Move with the destination's existing decision. |

Claude Code can return `needs_trust` without moving the session. A parent directory can also satisfy Claude Code's own trust check. TwiCC still respects the destination's effective TwiCC decision. If Claude requests trust for an already trusted destination, show the directory and offer to reapply its effective trust there and retry. Preserve the project's inheritance and propagation settings. If Claude still requires trust for a wider Git root, name that root and explain that the current choice cannot complete the move. The user can choose another destination or manage that root's trust separately, then retry.

At the destination, the next turn follows its effective permission rules, including when the same agent stays connected. Moving into a trusted project does not itself raise the session's configured permission mode.

## Moving the session

| State when the move takes effect | User-visible behavior |
|---|---|
| Stopped | Resume the saved provider session just long enough to change its working directory. Return it to the stopped state. |
| Connected and waiting for the next user message | Move immediately. Keep the agent connected. |
| A turn is in progress | Offer **Move after this turn**. Let the turn finish in the source. Apply the move before the next turn starts, including an already queued turn. |

TwiCC automatically pauses an active Codex goal while the current turn finishes in the source. It resumes the same unchanged goal at the confirmed location after success, cancellation or failure, with token accounting suspended during the pause.

The move sends no chat message and requires no model turn. The dialog shows progress. Until the move starts, closing the dialog or choosing **Cancel** cancels the request and discards unsaved trust edits. If the turn asks the user a question or requests tool approval, show that it needs a response. The user can cancel the wait, respond in the session, then reopen the move dialog.

Recheck the session, destination and trust before acting. A change that requires a different human decision returns the user to the dialog. Apply any confirmed trust edit when the move starts. Once it starts, prevent duplicate submissions. Closing the interface after the provider move starts cannot undo that move.

Success means TwiCC has observed the session in the selected destination through the existing re-home flow. Close the dialog and show a success toast naming the destination, with the application's usual duration. The session remains open if the user was viewing it. This action identifies its live agent as the mover so the external-move handling preserves that connection.

On failure, keep the dialog open. Show a localized error and retain the selection when it is still eligible. If a trust edit succeeded before the move failed, show the saved trust state. If the provider already moved the session and TwiCC has yet to observe it, show that confirmation is pending. The user can dismiss that status. A retry checks the actual location before requesting another move.

If a later turn was queued, a successful move releases it in the destination. Canceling while the move is still waiting restores normal queue behavior in the source. Tell the user this when there is queued work. If the move fails, keep queued messages unsent and available. The user can retry the move or explicitly send them from the session's current project.

## Provider behavior behind the design

Worktree probes used Claude Code 2.1.332 with Claude Agent SDK 0.2.189, and Codex 0.174.0. They exercised stopped sessions, connected idle sessions, and a turn in progress.

- Claude Code accepts `set_cwd` when idle and returns `busy` during a turn. A freshly resumed session can move without a prompt.
- Codex accepts `thread/settings/update` on a loaded thread, including during a turn. A shell command still ran in the source during that turn. A command in the next turn ran in the destination. A cold resume with the new directory also persisted the move to an untrusted destination.

The design uses the turn boundary for both providers. This keeps the displayed project and the directory used for work together. Stopping every live agent would interrupt work or discard a usable connection.

## Localization

Localize all menu items, dialog text, trust warnings, progress, errors and toasts in all five supported locales. Use the [TwiCC glossary](../i18n-glossary.md) and each locale's existing project editor, session menu and process labels. Reuse catalog messages where their meaning fits. Keep project trust and approval of a tool request distinct in context. The project editor's `project.trust.options.*` and `project.trust.resolved.*` entries are the reference for trust choices and states. Follow the [internationalization guide](../internationalization.md) for new messages.

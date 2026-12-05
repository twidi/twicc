# Create a destination while moving a session

A user moving a saved session can create its destination without leaving the move dialog. Creating the destination and moving the session are two separate decisions. The first takes effect when the creation dialog succeeds. The second requires **Move** or **Move after this turn**.

## Choice of picker

Use the project dropdown from **New session** in both flows. Each flow keeps its own trigger and handles the chosen project in its own context. In the move dialog, the trigger starts with a destination prompt and then shows the selected project or worktree. Selecting a destination keeps the current session open.

We also considered keeping the select and adding a **New worktree** option for each repository. That adds a row per repository, including repositories with no worktrees. The shared dropdown keeps this action on the repository row and gives users the same control in both places.

## Menu

- **New project** occupies the first row, with a plus icon. A divider separates it from the project list.
- Keep project badges, workspace ordering, the directory hierarchy and expandable worktree groups. In the move picker, each worktree count reflects the destinations offered in that group.
- On a usable Git repository, show the branch and plus icons together at the end of its row. Activating that control opens the worktree dialog for that repository. Activating the row selects the repository if it is an eligible destination. Each action is independently accessible by touch and keyboard.
- The source repository can host its first worktree. Show its row and worktree control even when it has no eligible worktrees. The source itself cannot be selected. When moving from a worktree, offer its eligible parent and siblings and exclude the current worktree. A worktree row has no creation control of its own.
- Apply the existing move eligibility rules to existing and newly created destinations. A parent with an unavailable directory can still group eligible worktrees. Only offer creation actions while the session is eligible and the user is choosing a destination. An eligible session with zero existing destinations can still use **New project**.

## Create, then return

Choosing a creation action closes the dropdown and opens the usual project or worktree dialog above the move dialog. Keep the worktree dialog's choices to create a worktree or choose an existing one on disk. In the move flow, its tooltip, instructions and action labels describe choosing a destination. Use existing terminology in every supported language.

In the existing-worktree tab for a move, exclude the current worktree and any worktree already known to be ineligible. A usable worktree on disk can be offered before TwiCC has registered it. Check its eligibility as a move destination once registered.

On success, close the creation dialog and refresh the eligible destinations for this session. Preselect the exact project returned by creation or by the existing-worktree choice. Run the normal move preview for that destination, including its effective trust. The user sees the destination and its directory before confirming. This flow creates no draft session and does not navigate away.

Canceling the child dialog, including with Escape, returns focus to the destination trigger and preserves the previous valid selection and its unsaved choices. A creation error stays in the child dialog for correction. After success, return focus to the move dialog. If the user then cancels the move, the created project or worktree remains available.

If creation succeeds but the destination cannot be validated, keep the move dialog open, explain the problem and allow another choice or a retry. Keep submission disabled until there is a valid preview. A retry of destination validation must reuse the created project.

A late creation result belongs only to the move dialog that opened it. If the session has changed source in the meantime, show the new source and require a fresh destination choice. A result arriving after the move dialog was dismissed cannot reopen it or select a destination for another session.

Dismissal of the child or a newer destination choice also supersedes any pending selection from that child. A late creation or validation result leaves the current selection, trust choices and focus intact. A successful creation still exists in the project list.

## Acceptance

1. With no existing destination, create a project, see it selected, then cancel the move. The session stays in its source and the project exists.
2. From a Git source with no worktrees, create its first worktree using the control on the source row. Confirm the move after reviewing the selected worktree.
3. Choose an existing worktree on disk. Its project becomes the selected destination, including when TwiCC registers it during this action.
4. With a destination already selected, open creation and press Escape. Only the child closes. The next keyboard action acts in the move dialog.
5. If the session changes source or the created destination becomes ineligible during creation, the original choice cannot submit a move.
6. From **New session**, selecting or creating a project or worktree still follows the usual new-session flow.
7. Create A, then choose B while A's validation is pending. When A's result arrives, B keeps its selection and trust choices.

The [session move design](2026-12-04-session-move-dialog-design.md) governs trust, provider controls, queued sends, confirmation and timeline attribution. This spec extends its destination picker and its empty-list behavior.

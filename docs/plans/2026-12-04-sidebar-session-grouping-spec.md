# Manual session grouping in the sidebar

## Goal

Group related sessions in the sidebar, including sessions started independently or in different projects. A manual parent has the same effect on the sidebar tree as an orchestration parent. The relationship organizes existing sessions.

## Drag and drop

- Start from the session row with the existing mouse or touch gesture for dragging a session link. One drag can end on a chat or on a session row.
- A drop on a chat inserts the session link as it does today. A drop on an eligible session row sets that session as the visual parent. Grouping also works when there is no eligible chat.
- The sidebar accepts grouping drops while it displays the tree. Flat mode and search results still support the existing chat drop. On narrow layouts, users can complete either kind of drop from the open sidebar in one gesture.
- Indicate an eligible destination during the drag. Canceling the drag or dropping outside an eligible destination leaves the placement as it was.
- The source and destination can be any visible regular session rows in the sidebar list, including in the out-of-filter sections. Drafts, ephemeral sessions, subagents, and hidden sessions are ineligible. A session cannot become its own parent or move under a descendant.
- Dropping on the current direct parent has no effect, except when the drop restores the orchestration parent. If a filter hides the direct parent, a visible ancestor can become the new direct parent.

## Parent and undo

Each session can have one manual parent. The manual parent takes precedence over the existing sidebar placement. Moving a session carries its visual descendants with it.

- Dropping a session on the session that spawned it restores the default attached placement. This clears both the manual parent and any existing detachment.
- The session menu provides an action to remove a manual parent. This restores the placement the session would have without the manual parent. An independent or previously detached session returns to the top level.
- For sessions without a manual parent, the current detach and reattach behavior applies. Existing explicit detach and reattach operations place the session at the top level or under its spawner, respectively. They clear any manual parent when they apply.
- A placement change that would create a cycle is rejected, including when a user restores the orchestration parent. Concurrent updates must preserve this rule. A rejected change leaves the previous placement in effect and gives the user feedback when initiated from the sidebar.
- A saved placement survives reload and appears in other open clients. A parent excluded by a filter or temporarily unavailable does not erase the grouping. If the parent is deleted, use the normal placement when valid. If that placement would create a cycle, show the session at the top level.

## Tree display and activity

Manual and orchestration links follow the same sidebar rules. The rules cover the full session list and the collapsed sidebar rail where each already displays a tree.

- Project, workspace, and archive filters keep their current behavior. A link can cross projects. If the parent does not appear in the tree, use the existing ancestor and parent-hint rules. Out-of-filter active and pinned rows keep the current rules for their sections. Confirm a successful drop if the current filter prevents the child from appearing directly under the destination.
- Indentation, expand and collapse behavior, project marks, and branch ordering follow the existing tree behavior. Turning tree mode off hides the grouping. Turning it back on restores the grouping.
- Activity from a moved session contributes to every visual ancestor under the same conditions as activity from an orchestration child. This includes the cumulative indicator on collapsed rows and the position of active branches. A move removes that contribution from ancestors that no longer contain the session and adds it to its new ancestors.
- The session stays in its own project and retains its own process state. The original spawn relationship still drives Orchestration, topology, and orchestration selectors. Setting, changing, or removing a manual parent leaves archive-cascade membership unchanged. Explicit detach and reattach operations retain their current archive behavior. Dropping on the spawner counts as reattaching when it ends a prior detachment.

## Acceptance scenarios

| Action | Expected result |
| --- | --- |
| Drag an independent session onto a session row with no chat open. | It becomes a child in the sidebar and keeps that placement after reload. |
| Drag the same row onto a chat with the existing gesture. | The chat receives the link. The sidebar placement stays as it was. |
| Group a session from another project, then change the project or workspace filter. | The grouping, project marks, and any parent hint match an equivalent orchestration branch in each view. |
| Drop a session on the nearest visible ancestor while a filter hides its direct parent. | The visible ancestor becomes the direct parent. The placement persists when the original parent becomes visible again. |
| Move an active branch from under one parent to another. | Every affected visible ancestor reflects its new subtree. Orchestration indicators still reflect the original spawn relationship. |
| Drop a detached session onto its spawner, or remove a manual parent from an independent session. | The detached session reattaches to its spawner. The independent session returns to the top level. |
| Try to drop a session on itself or under any of its descendants. | The placement does not change. |
| Archive a session with a manually grouped independent session beneath it. | The manual link does not include that child in the archive cascade. |
| Move an attached orchestration child under a different sidebar parent and open the archive dialog for its spawner. | The child remains eligible under the same archive rules as before the move. |

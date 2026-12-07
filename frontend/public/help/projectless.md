---
title: "Projectless sessions"
---

A projectless session starts **without choosing a project**. Use it for a quick
question, a test or a one-off task. TwiCC groups all these sessions under
**Projectless sessions**, in the project selector at the top of the sidebar and on the home
page.

### Starting one

Open the **New session** menu and choose **Projectless session**. Each pick starts a
new, separate session. In the command palette, **New Projectless Session** does the same.

### Its files

Each projectless session has its own working folder, empty at the start. Two
projectless sessions do not share this folder: one cannot see the files of the
other. One exception: a session that an agent creates from a projectless session
works in the same folder as that session.

An ephemeral projectless session also works in a new folder. TwiCC deletes this
folder and its files when the run ends, unless another session uses it. Put the
result you need in the final answer.

### Trust

When you trust a session, Claude Code and Codex load the configuration found in its
files (settings, hooks, MCP servers…) and every permission mode is allowed. If not, this
configuration is ignored and the modes without guardrails (**Bypass permissions**, **YOLO**)
are blocked.

- **Settings → Projectless sessions → Trust new projectless sessions** gives the
  trust of each new projectless session.
  A change applies to new sessions, and also to a running ephemeral projectless session that works in a new folder.
- For an existing session, open its menu and choose **Trust…**.
- A session that an agent creates from a projectless session shares the trust
  of that session.

### Moving a session into a project

When the work deserves a project, open the session menu and choose **Move to
another project…** (you can also create a new project there). If the session created
files (code, notes, results…), check **Copy the files into the project** to bring them
along. You choose the files to copy, where they go in the project, and which existing
files to overwrite.

### The "All projects" filter

By default, the sidebar list of the **All projects** filter includes the
projectless sessions. To keep them out of it, turn off **Include projectless
sessions in "All projects"** in **Settings → Projectless sessions**. This option
is set per device. Search, the timeline and the **Projectless sessions** entry
always show them.

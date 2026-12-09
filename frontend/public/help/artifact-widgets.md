---
title: "Artifact widgets"
---

A widget is a small page that shows one part of a bookmarked HTML artifact:
one indicator of a dashboard, a summary, a control. You and the agent decide
what it shows. You keep it in view without opening the full artifact.

**Ask an agent for one.** For example: "make a widget for this artifact that
shows …, refreshing every 5 minutes". The agent writes the widget as a file
next to the artifact. An artifact can have several widgets.

TwiCC never refreshes a widget on its own: the widget refreshes itself, so say how often
in your request. A widget runs only while its page is shown.

**Place it.** Widgets belong to bookmarked artifacts: bookmark the artifact
first. Then:

- In the **Artifacts view**, the page shown when no artifact is selected is
  your **widget board**. Use **Add a widget** to place one, and **Edit
  widgets** to add more, move, resize or remove them. The board shows the
  widgets of the artifacts that the sidebar lists for the current project or
  workspace. Click the open artifact again in the sidebar to come back to the
  board.
- On a custom home, choose **Edit this home**, then **Add a module** →
  **Widget**. A home shows its widgets whatever the scope of their artifact.

Each widget has a header with its name and two buttons: reload the widget,
and open its artifact. If the widget's file is gone, the widget says so, and
the agent can create it again.

**Same access as its artifact.** A widget shares the artifact's files, its
saved data (the `data/` folder) and its network permissions. A host you allow
or deny for the artifact is allowed or denied for all its widgets, and the
reverse. When a widget asks to connect to a new host, the dialog names the
artifact and the widget. A widget never gets more access than its artifact.

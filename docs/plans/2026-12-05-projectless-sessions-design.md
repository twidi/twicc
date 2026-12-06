# Projectless sessions — design

Date: 2026-12-05. Status: design, not implemented.

## 1. Goal

A user can start a session without choosing a project. Later, the user can
move the session into a project, for example when a discussion becomes a real
piece of work.

The provider SDKs always start a session in a directory. TwiCC gives each new
projectless session its own private directory, inside the TwiCC data
directory. In the interface, all these sessions belong to one special project:
**Projectless**.

## 2. Vocabulary

- **Projectless root**: the directory `<data_dir>/projectless/`. Its name is
  never translated.
- **Session folder**: a direct child of the projectless root. Example:
  `<data_dir>/projectless/k3x9q2/`. A session folder hosts one or more
  sessions: the session that created it, its child sessions (§4.4), provider
  subagents, and any session started there by another tool.
- **Projectless project**: the single TwiCC project that holds every
  projectless session.
- **Projectless session**: a session whose working directory is inside a
  session folder.

## 3. Facts this design depends on

- TwiCC derives the project of a session from the provider files only. A
  database rebuilt from these files gives the same project for every session
  ([session re-home design](2026-12-04-session-rehome-design.md), §5.2).
- The project id of a normal project derives from its directory
  (`path_to_project_id`, `src/twicc/paths.py`).
- An existing session is launched in the directory of its project
  (re-home design §5.8).
- Moving a session to another project changes its working directory at the
  provider level. The session then works in the destination directory
  ([session move design](2026-12-04-session-move-dialog-design.md)).
- A Codex session id exists only after the thread starts. The thread needs its
  working directory before it starts. A session folder therefore cannot be
  named after the session id.
- TwiCC stores project trust in its database. The provider configuration files
  receive a copy that TwiCC writes (`src/twicc/core/services/trust.py`).
  Claude Code applies a trusted parent directory to its subdirectories. Codex
  keys trust by git root, else by the directory itself. Both providers record
  trust per directory, never per session.
- The CLI resolves a project argument as an existing directory first, else as a
  project id with a leading `-` added when absent
  (`src/twicc/cli/_drop_request/project.py`). Over RPC and MCP, a project is
  always explicit.

## 4. Design

### 4.1 The projectless project

- One project row with the fixed id `projectless`. A normal project id stored
  in the database always starts with `-`, so no collision is possible. The id
  stays the same if the data directory moves.
- **Membership rule.** A session belongs to the projectless project when its
  working directory is inside a session folder of the projectless root of the
  running instance. This rule applies everywhere TwiCC derives a project from
  provider files: ingestion, boot sync, re-home detection. It applies to both
  providers.
- **Signals per provider.** The project still follows the provider files, as
  in re-home §5.2.
  - Codex: the current thread cwd.
  - Claude Code: the transcript folder decides the project, as today. A
    transcript folder whose name matches the projectless root is projectless
    only when the cwd stated by the session (its first cwd, or a `relocated`
    line) is inside a session folder. The stated cwd also identifies the
    session folder.
  - **Declared exception to re-home §5.2**, which says that a Claude Code line
    `cwd` is never a signal. The exception is limited to a transcript folder
    whose name matches the projectless root. A line `cwd` still never triggers
    a re-home.
  - A path that only looks similar (for example `<data_dir>/projectless-old/`)
    is never projectless.
- The projectless project is outside the directory hierarchy of projects:
  - it is never the child or the parent of another project;
  - it inherits nothing by path (trust, agent defaults);
  - it has no git root, no worktree link, no project icon;
  - workspace auto-add patterns never match it;
  - no session cwd ever sets its directory.
- Its display name comes from the localization catalogs, not from the
  `Project.name` column.
- Counters, costs, activity, timeline and search work as for any project. All
  projectless sessions count under the projectless project.

### 4.2 Session folders

- **Name**: 6 random characters, lowercase letters and digits. The name must
  not exist in the projectless root, nor as a Claude Code project folder for
  that path. Lowercase only, because some file systems ignore case.
- **Creation**: when the first message of a session that needs a new folder is
  sent. A draft never creates a folder.
- **Launch directory**: a projectless session is always launched in its
  session folder. This replaces, for this project only, the rule "launch in the
  directory of the project".
- **Source of truth**: the session folder of a session derives from the
  provider files (§4.1), like the project.
- **Missing folder**: TwiCC creates it again before a launch, only when the
  provider files give its exact path.
- **Lifetime**: TwiCC never deletes a session folder or the projectless root.
  The periodic cleanup of session directories never touches them.
- **Foreign names**: any direct child of the root is a session folder, whatever
  its name. TwiCC creates only 6-character names.
- **Before the first message**: a draft of a projectless session has no
  folder. Its Files tab and terminal show an empty state that says the folder
  comes with the first message. Its `@` file picker is empty. **Folder
  trust…** (§4.6) is unavailable.
- **The root itself**: a session whose working directory is the projectless
  root itself is not projectless. It has no session folder, and TwiCC never
  creates such a session. Only another tool can. TwiCC then shows it under an
  ordinary project, which is read-only: no message can be sent to its
  sessions, and it is never a **New session** target or a move destination.
  TwiCC never writes a trust entry for the root.

### 4.3 Trust

- **Global setting**: "Trust new projectless folders". Default: **not
  trusted**.
- **Per-folder decision**: each session folder has one trust decision, trusted
  or not trusted, stored in the database. There is no "inherit" choice. Every
  session of the folder, provider subagents included, uses this decision.
- A new folder takes the value of the global setting when TwiCC creates it, or
  when TwiCC first sees a folder created by another tool. A later change of the
  setting has no effect on existing folders.
- The user can change the decision of a folder from any of its sessions
  (§4.6). The change applies to every session of the folder.
- TwiCC writes the decision to the provider configuration files for the
  session folder only. It never writes a trust entry for the projectless root:
  Claude Code would apply it to every session folder.
- TwiCC never imports a trust decision for a session folder from the provider
  files. The global setting is the only initial value.
- An untrusted projectless session follows the existing rules for an untrusted
  project, including the permission-mode limit.
- Trust stays a human action. No agent, CLI command or MCP tool can change the
  global setting or a folder decision.

### 4.4 Creating a projectless session

**Interface**

- The project menu of **New session** has a **Projectless** row, the first
  project row, after **New project**. It always creates a new folder.

**CLI, RPC and MCP**

- `create-session --projectless`: a new session in a new folder. It cannot be
  combined with `--project`.
- **Reserved id.** Every project argument of the CLI, RPC and MCP recognizes
  `projectless` before any path or id normalization. A path at or inside the
  projectless root also designates the projectless project, for every project
  argument (`project`, `sessions`, `search`, `timeline`, `artifacts`, …).
  `update-project`, `create-workspace` and `update-workspace` refuse it.
- **Which folder `create-session` uses**:

  | Project given | Caller is a projectless session | Any other caller |
  |---|---|---|
  | `--projectless` | New folder | New folder |
  | `projectless`, or the projectless root | The caller's folder | New folder |
  | A path inside an existing session folder | That folder | That folder |
  | Nothing (CLI only) | See below | See below |

- **No project given.** For every caller, the CLI uses the caller's current
  directory, treated as a given path. The rows above then apply when that
  directory is at or inside the projectless root. Elsewhere, nothing changes.
  An agent of a projectless session normally runs in its folder, so its child
  joins that folder.

- A session that joins a folder uses its trust decision (§4.3). A path inside
  a session folder that does not exist is refused.
- **Child sessions.** The table gives the fixed rule: an agent in a projectless
  session that names neither another project nor another session folder
  creates its child in its own folder. A current directory outside the
  projectless root names another project, as today. Only `--projectless` gives
  the child a new folder.
- **Implement in a new session.** This action of a Codex plan follows the same
  rule in the interface: the new session joins the folder of the session that
  holds the plan. The plan names files of that folder.
- **Ephemeral sessions.** A projectless session cannot be ephemeral. The
  interface does not offer the option for it, and the server refuses it.
- **Project creation** at or inside the projectless root is refused on every
  surface: `create-project`, and **New project** in the interface.

**Agent settings**

- A new projectless session uses the defaults of the projectless project, then
  the global defaults. The user edits these defaults in Settings (§4.6).

### 4.5 Moving sessions

**Projectless → project: allowed.**

- The existing move flow applies: destination choice, destination trust,
  "Move after this turn", confirmation, re-home.
- The source trust is the decision of the session folder (§4.3).
- After the move, the session works in the destination directory.
- The move concerns one session. Other sessions of the same folder stay in it.

**Optional copy of files**

- When the session folder is not empty, the move dialog offers "Copy the files
  into the project". The session folder stays unchanged in every case.
- **Target folder.** By default, the files go to the root of the destination
  directory, with the same tree. The user can choose another folder inside the
  destination directory, by browsing its tree, and can create a new subfolder
  there. A target must resolve inside the destination directory. Each change
  of target folder recomputes the conflicts.
- **Preview.** The dialog shows the content of the session folder as an
  expandable tree, with the same look as the tree of the Files tab. Files that
  already exist at the target are marked as conflicts. The preview always
  lists every conflict and every excluded entry. For a very large folder, it
  can shorten the list of new files; it then gives their total number.
- **Conflicts.** Each conflicting file has its own "Overwrite" checkbox,
  unchecked by default. The dialog also offers "Select all" and "Deselect all"
  for the conflicts. A checked file replaces the existing file. An unchecked
  file is not copied.
- **Never copied**, and shown as excluded in the preview:
  - symbolic links;
  - version-control directories (`.git` and the like);
  - an entry whose path is a file on one side and a directory on the other.
- **When the copy runs.** It runs when the move takes effect, so files written
  during a running turn are included. A file that becomes a conflict after the
  preview is never overwritten: it is skipped and reported.
- **Failures.** There is no rollback. A copy failure stops the move before the
  provider is asked to move. A provider failure after the copy leaves the
  copied files in place. In both cases, the result lists the files already
  copied and overwritten. In the interface, a long list is shortened and its
  exact count is given. A retry recomputes the conflicts.
- **The copy is human-only.** A TwiCC tool is not a way for an agent to write
  project files. The copy exists in the dialog, and in the CLI for a human
  outside any session. The copy options below are refused for every other
  caller: a session, or an external MCP connection. An agent that needs the
  files copies them with its own tools, under its own permissions.
- `session move` in the CLI has the same rules as the dialog:
  - `--copy-files` requests the copy;
  - `--copy-to <path>` sets a target folder relative to the destination
    directory, created when absent (default: the root); a path that resolves
    outside the destination directory is refused;
  - `--overwrite` overwrites every conflicting file; without it, conflicts are
    skipped;
  - the result lists the copied, overwritten, skipped and excluded files.

**Project → projectless: refused** in every TwiCC action (dialog, CLI, MCP).
The projectless project never appears as a move destination.

**Moves made outside TwiCC** (a `/cd` in Claude Code, a Codex resume in
another directory) cannot be prevented. TwiCC follows them with the re-home
flow. A session that arrives in a session folder becomes a projectless session
and uses the decision of that folder (§4.3). This includes a move between two
session folders.

### 4.6 Interface

**Selectors**

| Place | Projectless entry |
|---|---|
| Project selector at the top of the sidebar | Yes, before the workspaces. Label: "Projectless sessions". |
| Project menu of **New session** | Yes (§4.4). |
| Android share dialog (new session from a share) | Yes. |
| Search filter | Yes. |
| Artifact bookmark scope | Yes. |
| Peer inbox project filter and project assignment | Yes. |
| Move destination | No. |
| Workspace membership | No. Projectless never belongs to a workspace. |

**Display**

- A dedicated icon identifies projectless everywhere a project color dot or
  project badge appears. It must not look like a project marker. It must not
  reuse the `comment` icon, which TwiCC already uses for message counts and code
  comments. The icon is a custom SVG, chosen by the owner from proposals.
- The session header (compact and expanded) shows **Projectless** with this
  icon instead of a project name.
- **Paths.** Wherever TwiCC shows an absolute path inside the projectless root,
  it shows `projectless/<folder>/…` instead. This covers the session header,
  the Files tab roots, the move dialog, and the paths of tool calls in the
  conversation. One formatting rule serves every place. Where the path stands
  alone (header, Files roots, move dialog), `projectless` has a distinct
  style. Inside a tool-call summary, it is plain text.
- The home page and project views show a Projectless entry with its sessions,
  costs and activity. It has no project actions.
- The page of the projectless project has the Timeline and Stats tabs only. It
  has no Files, Git or Terminal tab: the project has no directory of its own.

**Session menu**

- For a projectless session, **Edit project** is replaced by **Folder
  trust…**. It shows and changes the decision of the session folder (§4.3),
  with the existing trust labels. It says how many sessions share the folder
  and that the change applies to all of them.

**Hidden for the projectless project**

- Edit project (name, color, directory), archive, worktrees, git panel,
  project icon, saved browser URLs.

**Per-session tools**

- The Files tab, the terminal and the `@` file picker use the session folder,
  not the projectless root.
- Slash commands: a projectless session has the global commands only. TwiCC
  does not scan a session folder for commands.
- The Git tab of a session follows the existing rule for the session's own
  git data. It appears, for example, when the agent created a repository in
  its folder. The projectless project never provides a git root.

**Settings**

- A **Projectless** section holds the global trust setting (§4.3) and the agent
  defaults of the projectless project.

### 4.7 CLI, MCP and skills

| Command | Behavior |
|---|---|
| `create-session` | `--projectless`, reserved id, paths inside the root (§4.4). |
| `create-project` | Refuses a directory at or inside the projectless root. |
| Any project argument | Accepts `projectless`, or a path at or inside the root (§4.4). |
| `projects`, `project` | Return the projectless project with the id `projectless` and a marker that identifies it. |
| `sessions --project projectless` | Lists projectless sessions. |
| `update-project`, `create-workspace`, `update-workspace` | Refuse `projectless`. |
| `session move` | Refuses projectless as destination. Accepts a projectless source. The copy options are human-only (§4.5). |
| Trust | No command or tool (§4.3). |

- The skills that document these commands are updated, with a version bump of
  the TwiCC plugin. `SKILLS-AND-CLI.md` is synchronized.

### 4.8 Agent context

- The context block given to the agent shows the projectless project and the
  session folder as the working directory.

### 4.9 Localization

- Display name of the project and of the entries:

  | Locale | Text |
  |---|---|
  | en | Projectless |
  | fr | Hors projet |
  | de | Ohne Projekt |
  | es | Sin proyecto |
  | pt-BR | Sem projeto |

- Every entry uses this name, except the entry of the sidebar project
  selector. That entry reads "Projectless sessions" ("Sessions hors projet"),
  built from the same term in each locale.
- The directory name `projectless` and the path prefix `projectless/` are
  never translated.
- All new interface text follows the
  [internationalization guide](../internationalization.md) and the
  [glossary](../i18n-glossary.md).

## 5. Out of scope

- Forks of projectless sessions. TwiCC does not manage forks.
- Moving a session from a project into projectless.
- Recognizing session folders of another TwiCC data directory.

## 6. Accepted limitations

1. **Data directory moved.** Sessions created under the old projectless root
   no longer match the membership rule. Each folder becomes an ordinary
   project.
2. **Development worktrees** have their own data directory but can share the
   provider homes of the main instance. Each instance then shows the session
   folders of the other one as ordinary projects, one per folder.
3. **Agent next to TwiCC data.** A session folder sits inside the data
   directory, next to the database and `.env`. A careless command on the
   parent directory can damage them.
4. **Provider configuration growth.** Each session folder adds one
   working-directory entry to the Claude Code and Codex configuration files.
5. **Claude Code memory.** Claude Code keeps its automatic memory per project
   folder. Sessions of different folders do not share memory.
6. **Trusted ancestor in Claude Code.** If a parent directory of the
   projectless root is trusted in the Claude Code configuration, Claude Code
   trusts every session folder. TwiCC still applies the folder's own decision
   to its permission-mode limit.
7. **Data directory inside a git repository.** This is always the case for a
   development worktree, whose data directory is the checkout. Every session
   folder is then inside that repository: git sees it, ancestor `CLAUDE.md` and
   `AGENTS.md` files load, and Codex keys trust by the repository root, so a
   per-folder Codex decision cannot be written. The repository ignores the
   projectless root of a development worktree.
8. **Database rebuilt.** Folder trust decisions live in the database only.
   After a rebuild, each session folder takes the global setting again.
9. **Files written after the preview.** With "Move after this turn", the agent
   can add files to its folder after the user reviewed the preview. The copy
   includes them without a new review. They never overwrite an existing file.

## 7. Acceptance scenarios

| # | Scenario | Expected |
|---|---|---|
| 1 | Create a projectless session from **New session**, send a message | A new 6-character folder exists. The agent runs in it. The session appears under Projectless. |
| 2 | Create three projectless sessions from **New session** | Three folders. One Projectless entry in the sidebar lists the three sessions. |
| 3 | Global trust setting at its default | A new folder is untrusted. Its sessions follow the untrusted permission rules. |
| 4 | Change the trust of one folder to trusted | Every session of that folder changes. Other folders keep their decision. No trust entry is written for the projectless root. |
| 5 | Change the global setting to trusted | New folders are trusted. Existing folders keep their decision. |
| 6 | Open the session header and the Files tab | They show `projectless/<folder>` and the Projectless icon, never the absolute path. |
| 7 | Move a projectless session with files into a project, with copy to the root | The tree shows every file, conflicts marked and unchecked, links and `.git` excluded. Unchecked conflicts keep the existing files; checked ones are replaced. The session runs in the destination. The session folder is unchanged. |
| 8 | Same move, target changed to a new subfolder | The subfolder is created. Conflicts are recomputed for it. The files land in it. |
| 9 | Same move, without copy | The session runs in the destination. The files stay in the session folder. |
| 10 | Try to move a project session to projectless (dialog, CLI, MCP) | Projectless is not offered, or the command is refused. |
| 11 | An agent in a projectless session creates a child session: by CLI without a project, by MCP with its own cwd, by MCP with the id `projectless` | The three children join the parent's folder and its trust decision. |
| 12 | The same agent uses `--projectless`. A user outside any session uses `--project projectless` | Each creates a session in a new folder. |
| 13 | Delete a session folder by hand, then send a message | TwiCC creates the folder again and the agent runs in it. |
| 14 | Rebuild the database from the provider files | Every projectless session is in the projectless project with the same folder. |
| 15 | `create-project` on a path inside the projectless root | Refused. |
| 16 | Search with the Projectless filter | Only projectless sessions match. |
| 17 | Open a draft of a projectless session, before the first message | No folder exists. Files and terminal show the empty state. |
| 18 | An agent calls `session move` on another, idle projectless session, with `--copy-files` | Refused. The same command without copy options moves that session. |

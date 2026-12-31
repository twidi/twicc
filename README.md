# ![](https://raw.githubusercontent.com/twidi/twicc/main/docs/media/twicc-logo-animated-readme.svg) TwiCC

> **T**he **W**eb **I**nterface for **C**laude and **C**odex

One self-hosted web interface for both [Claude Code](https://docs.anthropic.com/en/docs/claude-code) (Anthropic) and [Codex](https://openai.com/codex/) (OpenAI): browse your projects and sessions, run agents and follow them live, track costs and quotas, and stay in control of your AI coding work — from your desktop or your phone.

## Demo

> A 90-second tour: Claude Code and Codex side by side, live tool calls, approvals and questions, comments on any line, your own layout, your phone, orchestration, interactive artifacts in the chat, sharing, light or dark, and more.
>
> This video is a bit old: TwiCC has improved since.

https://github.com/user-attachments/assets/ef29d6b0-2f5b-41b5-84e5-7db9042bf529

▶ No player above? [Watch the demo video on YouTube](https://youtu.be/3WJ5ZF5MHtI).

[![Crafted with love](https://img.shields.io/badge/crafted_with-love-red?style=social&logo=githubsponsors&logoColor=red)](https://github.com/sponsors/twidi)
[![PyPI version](https://img.shields.io/pypi/v/twicc?logo=pypi&logoColor=blue&style=social)](https://pypi.org/project/twicc/)
[![Python versions](https://img.shields.io/pypi/pyversions/twicc?logo=pypi&logoColor=blue&style=social)](https://pypi.org/project/twicc/)
[![GitHub license](https://img.shields.io/github/license/twidi/twicc?logo=github&style=social)](https://github.com/twidi/twicc/blob/main/LICENSE)
[![GitHub release](https://img.shields.io/github/v/release/twidi/twicc?logo=github&style=social)](https://github.com/twidi/twicc/releases)
[![Twitter](https://img.shields.io/badge/Twitter-Twidi-blue?style=social&logo=x&logoColor=blue)](https://x.com/twidi)

## Disclaimer

TwiCC started as a personal project Twidi built for his own needs — but it's shared in the genuine hope that others find it useful too. It's freely available; use it however you see fit.

That said, **no support is guaranteed**. Suggestions, issues, and pull requests are welcome, but there's no commitment to address them.

Note: TwiCC is almost entirely vibe-coded. The author keeps a general eye on it, but reviews far less now than in the early days — so expect the occasional rough edge.

## Quick start

```bash
uvx twicc@latest
```

Then open <http://localhost:3500>.

> **Don't have `uvx`?** It comes with [uv](https://docs.astral.sh/uv/), a fast Python package manager:
> ```bash
> curl -LsSf https://astral.sh/uv/install.sh | sh
> ```
> A plain `pip install twicc` in your own virtualenv also works.

### Permanent install

If you use TwiCC regularly, install it as a persistent tool:

```bash
uv tool install twicc
twicc
```

Update with:

```bash
uv tool upgrade twicc
```

See the [`CHANGELOG.md`](CHANGELOG.md) for the full release history.

## Features

### Claude Code and Codex

- **Both providers in one UI**, with your existing credentials. TwiCC walks you through the login if needed
- **Per-session control**: model, reasoning effort, permissions, fast mode and provider options, with presets and per-project defaults
- **Approvals and questions** answered from the browser
- **Plan mode, goals, scheduled tasks**: Codex `/plan`, a standing `/goal` on both providers, and Claude Code cron jobs that survive restarts
- **Provider status** (Anthropic and OpenAI) with outage notifications

### The conversation

- **Live view**: streaming text and thinking, full tool details, Markdown, code, Mermaid, images
- **Any attachment**, slash commands (`/` for Claude Code, `$` for Codex), file references (`@`), snippets, message history and saved drafts
- **Comments for the agent**: annotate a line of code, or select text in Chat, Files, Git or Terminal
- **Artifacts**: images, reports and interactive HTML pages made by the agent, shown inline or in their own tab, and bookmarkable
- **Text to speech and summaries**: have messages read aloud, or shorten a long one

### Your workspace

- **Session tabs**: Chat and subagents, Files (editor and many previews), Git, Terminal, Browser (preview your dev server and point the agent at an element), Tasks, Plan, Artifacts, Orchestration, Workflows
- **Dockable layout**: split tabs into panes and save named layouts
- **Workspaces and projects**: group projects, with their own Files, Git, Terminal and stats
- **Git worktrees**: create them in a few clicks; their sessions and costs roll up to the main repo
- **Projectless sessions** for a quick question or a one-off task
- **Per-project trust**, which gates what sessions can do

### Stay on top of your sessions

- **Configurable home page**: start a session, see which ones need you, your projects and quotas
- **Timeline**: what happens in your sessions, live, and read aloud if you want
- **Notifications**: sound, browser, and push through [Apprise](https://appriseit.com) (ntfy, Pushover, Telegram, …)
- **Organization**: unread tracking, pins, session tree, batch actions, archiving, automatic titles
- **Search and navigation**: command palette (Ctrl+K / Cmd+K), full-text search (Ctrl+Shift+F), session switcher, bookmarkable URLs
- **Costs and quotas**: cost per session and project, quota graphs and burn rate, extra usage alerts, quota wake-up, activity stats

### Desktop and phone

- **Responsive UI** built for touch, installable on your phone's home screen
- **Access from another device**, on your network or from anywhere: set a password first, see [Remote access](#remote-access)
- **Real mobile terminal**: touch selection, extra keys bar, custom key combos and snippets, tmux
- **Synced settings** across your devices
- **Android app** (experimental, [build it yourself](android/README.md)): listen to your sessions with the screen off
- **Languages**: English, Deutsch, Español, Français, Português (Brasil), 한국어, in **Settings → Display → Language** ([contribute one](docs/internationalization.md))

## Automation and collaboration

### CLI, MCP and HTTP API

The `twicc` command line lets you, or an agent, inspect, search, create and drive sessions. Agents get it automatically, as skills and as native MCP tools. It is also exposed over HTTP under `/rpc/`.

See [`SKILLS-AND-CLI.md`](SKILLS-AND-CLI.md) and [`RPC-API.md`](RPC-API.md).

### Orchestration

A session can spawn other sessions, which can spawn their own. Leader, manager and worker skills split a task across them and aggregate the results. See [`ORCHESTRATION.md`](ORCHESTRATION.md).

### Sharing

Publish a **read-only** link to a session transcript or a bookmarked artifact, with optional password and expiry, live or frozen, revocable at any time.

It needs a **dedicated share host**: a hostname that points at the same TwiCC, distinct from the one you use to [access TwiCC](#remote-access) (a different port is not enough). Set it in **Settings → Sharing**.

### External MCP access

An MCP client outside TwiCC (desktop assistant, hosted or external agent like ChatGPT Dots) can use the same tools. You approve each connection with a verification code, and revoke it in **Settings → MCP**. It also needs a dedicated hostname, distinct from the one you use to access TwiCC.

### Peer messaging

Pair your TwiCC with another person's, so your agents can exchange messages and files. A human reviews every incoming message. Pairing never shares your projects, sessions or settings.

## How it works

TwiCC reads the JSONL data files written by each provider and indexes them into a local SQLite database (`~/.twicc/db/data.sqlite`). By default, Claude Code sessions are read from `~/.claude/projects/` and Codex sessions from `~/.codex/sessions/` (see [Configuration](#configuration) to point TwiCC at other provider homes). **Provider data files remain the source of truth** — TwiCC never modifies them. Whether you use Claude Code or Codex directly from the terminal or through TwiCC, everything shows up in the same place. On each startup it re-syncs any changes, and while running it keeps watching for new and updated sessions.

When you start a session or send messages through TwiCC, it uses the provider SDK under the hood: the [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) for Claude Code and OpenAI's [Codex SDK](https://github.com/openai/codex/tree/main/sdk/python) (vendored) for Codex. This means it uses your existing provider credentials and configuration — there is nothing extra to set up. The conversation data written by the provider is then picked up by TwiCC's file watcher and broadcast to the UI in real time over WebSocket.

## Remote access

The interface is fully usable from a mobile browser. Combined with a tunnel service like [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/), [ngrok](https://ngrok.com/), or [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel), you can access TwiCC from anywhere and interact with Claude Code or Codex from your phone. The tunnel gives TwiCC a **hostname**: the address you open from outside.

> **Important:** By default, passwordless access requires a direct loopback connection. Use `localhost`, a name ending in `.localhost`, or a literal IP address such as `127.0.0.1` or `[::1]`. Other names, including `.local` names and custom aliases in `/etc/hosts`, require a [password](#password-protection).
>
> Set a password before exposing TwiCC through a tunnel or over your LAN. Some tunnels can make remote connections look local. Prefer a tunnel service with its own access control.

> **Tip:** on Android, the author uses [Unexpected Keyboard](https://play.google.com/store/apps/details?id=juloo.keyboard2) for an even better terminal experience — it natively exposes Ctrl, Esc, Tab, and other keys that complement TwiCC's built-in keys bar.

## Requirements

- Claude Code and/or Codex already configured locally
- For existing history: a `~/.claude/projects/` directory created by Claude Code and/or a `~/.codex/sessions/` directory created by Codex (by default — see [Configuration](#configuration) for relocated provider homes)

TwiCC needs Python 3.13+. If you install through `uvx` or `uv tool install` (recommended, see [Quick start](#quick-start)), `uv` will download and manage the right Python version for you — nothing to install by hand. If you go the `pip install` route, install Python 3.13 yourself first.

## Configuration

All configuration goes through environment variables, set in `~/.twicc/.env`:

| Variable              | Default     | Description                                |
|-----------------------|-------------|--------------------------------------------|
| `TWICC_PORT`          | `3500`      | Server port                                |
| `TWICC_PASSWORD_HASH` | *(empty)*   | Password hash to enable password protection (managed by `twicc password set`) |
| `CLAUDE_CONFIG_DIR`   | `~/.claude` | Claude Code home (sessions, settings, plugins…) — the CLI's own variable, absolute path |
| `CLAUDE_SECURESTORAGE_CONFIG_DIR` | *(follows `CLAUDE_CONFIG_DIR`)* | Where Claude Code keeps its credentials; leave it **empty** (`CLAUDE_SECURESTORAGE_CONFIG_DIR=`) to keep the default credentials next to a relocated home |
| `CODEX_HOME`          | `~/.codex`  | Codex home (sessions, `auth.json`, `config.toml`…) — the CLI's own variable, absolute path |
| `TWICC_CODEX_MAX_AGENT_THREADS` | `9` | Codex: maximum number of agent threads open at once in one session, **root included** (`9` = the main agent + 8 subagents). Codex's own default is 4, which only allows 3 subagents. Applies to new and resumed sessions, and overrides `[features.multi_agent_v2]` in `~/.codex/config.toml` |
| `TWICC_OPENROUTER_API_KEY` | *(empty)* | OpenRouter API key for everything that goes through OpenRouter: Text to Speech (configured in Settings → Text to Speech), and the OpenRouter choice for titles and for the speech adaptation. Restart TwiCC after a change |

A key defined in the `.env` wins over the process environment. The three provider home keys are read **only** from the `.env`: an inherited `CLAUDE_CONFIG_DIR` / `CODEX_HOME` exported in your shell is ignored (with a warning at startup) — write it in the `.env` as a plain `KEY=VALUE` line. `TWICC_OPENROUTER_API_KEY` follows the same rule, and TwiCC never exports it to the processes it launches. `TWICC_DATA_DIR` is the one variable read **only** from the environment, because it locates the `.env`: `TWICC_DATA_DIR=<dir>` (default `~/.twicc/`) moves the data directory (database, logs, settings).

With a relocated provider home, TwiCC and everything it launches use it. A new home starts empty: log in once from a terminal of that instance (`twicc codex login`, or a Claude session).

### Password protection

Set, clear, or check the password interactively. Use the same invocation prefix as for launching TwiCC — `twicc` if you installed it permanently, `uvx twicc` for a one-off run, or `uv run twicc` from a source checkout:

```bash
twicc password set      # prompt for a password (with confirmation) and write it to .env
twicc password clear    # disable password protection
twicc password status   # show whether password protection is enabled
```

Restart TwiCC after setting or clearing the password for the change to take effect.

## Platform support

TwiCC runs on **Linux** and **macOS**. There is no native Windows support — the codebase relies on Unix-specific APIs (PTY, process signals, process groups) that would require significant work to adapt, and the author does not have access to a Windows machine for development and testing.

**WSL (Windows Subsystem for Linux)** is the recommended path for Windows users. TwiCC has been reported to work correctly under WSL2. If you hit issues, please open an issue or a pull request.

## Anonymous telemetry

TwiCC sends anonymous usage statistics by default: counters, booleans, enums, and buckets, never content, titles, or paths. You can inspect the exact payload, disable telemetry, or reset its anonymous instance identifier in **Settings → Other → Anonymous telemetry**. See the [telemetry transparency page](https://twicc-telemetry.twidi.com/) for the complete schema.

## FAQ

### Can I use TwiCC while Claude Code or Codex is running?

Yes. TwiCC only reads provider data files and never modifies them.

### Where is my data stored?

By default in `~/.twicc/`. This includes the SQLite database, logs, and user settings. Previous versions of the settings files (settings, workspaces, layouts, presets…) are kept in the `backups/` folder of the data directory, one folder per file. Set `TWICC_DATA_DIR` to change the location.

### Where are the logs?

In `~/.twicc/logs/backend.log` for the backend. This is the first file to check when troubleshooting.

### How do I reset the database?

Delete `~/.twicc/db/data.sqlite*` and restart TwiCC. It will rebuild from the provider source files.

### Is this allowed by Anthropic?

For Claude Code sessions, TwiCC uses the official [Claude Agent SDK](https://github.com/anthropics/claude-agent-sdk-python) with the Claude Code system prompt. This is permitted by Anthropic's terms of service.

SDK usage draws from the same plan quota as the Claude Code CLI.

### Is this allowed by OpenAI?

For Codex sessions, TwiCC uses OpenAI's [Codex SDK](https://github.com/openai/codex/tree/main/sdk/python) (vendored — see [`docs/codex-vendoring.md`](docs/codex-vendoring.md)) and the Codex CLI. OpenAI does not document any limitation on this kind of usage, and TwiCC sessions draw from the same plan quota as the regular Codex CLI.

### How can I support this project?

If you find TwiCC useful, consider [sponsoring me on GitHub](https://github.com/sponsors/twidi) — it means a lot and helps keep the project going.

## Limit agent memory on Linux

You can give each agent session its own memory limit. See [the setup guide](docs/agent-memory-limit.md).

## Development

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for development setup, `devctl.py` usage, building, and the release process. Conventions, architecture notes, and patterns live in [`AGENTS.md`](AGENTS.md) and [`CLAUDE.md`](CLAUDE.md). The Codex SDK vendoring is documented in [`docs/codex-vendoring.md`](docs/codex-vendoring.md).

## License

MIT

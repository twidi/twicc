"""
Manual diagnostic of the hermetic LLM calls (docs/plans/2026-10-03-hermetic-llm-calls-design.md §9).

It checks that the title, probe and refresh calls, and the streaming mode of the
speech adaptation, still run with no tool, no instruction file, no skill, no MCP
server and no user interaction. Run it:

1. after changing any hermetic module (``twicc/providers/hermetic.py``,
   ``claude_code/hermetic.py``, ``codex/hermetic.py``, ``codex/hermetic_catalog.py``);
2. after updating the Codex runtime or ``claude-agent-sdk``;
3. when a hermetic call fails or looks suspicious in the logs.

Offline checks (O1-O9) make no model call. The live checks (``--live``) call the
providers and spend tokens.

    uv run python scripts/diagnose_hermetic_llm.py [--provider claude|codex|all] [--live] [--yes] [--json]

Exit codes: 0 all good, 1 at least one FAIL or INCONCLUSIVE, 2 the diagnostic could not run.
"""
import argparse
import asyncio
import copy
import dataclasses
import http.server
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import warnings
from collections.abc import Mapping
from contextlib import ExitStack, aclosing, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple, Self
from uuid import uuid4

PASS, FAIL, INCONCLUSIVE, SKIP, WARN = "PASS", "FAIL", "INCONCLUSIVE", "SKIP", "WARN"
STATUSES = (PASS, FAIL, INCONCLUSIVE, SKIP, WARN)

REPO_ROOT = Path(__file__).resolve().parent.parent
LIVE_CALL_TIMEOUT_SECONDS = 120
SUBPROCESS_TIMEOUT_SECONDS = 30


class Check(NamedTuple):
    id: str
    status: str
    reason: str
    advisory: bool = False
    depends_on: str | None = None


class Report:
    """The checks of one run, with the exit-code rule of spec §9.1."""

    def __init__(self) -> None:
        self.checks: list[Check] = []
        self.could_not_run: str | None = None

    def add(self, id: str, status: str, reason: str, *, advisory: bool = False, depends_on: str | None = None) -> None:
        self.checks.append(Check(id, status, reason, advisory, depends_on))

    def abort(self, reason: str) -> None:
        self.could_not_run = reason

    def resolved(self) -> list[Check]:
        """The checks, a check whose dependency failed becoming a ``SKIP``."""
        failed = {c.id for c in self.checks if c.status == FAIL}
        return [
            c._replace(status=SKIP, reason=f"depends on {c.depends_on}") if c.depends_on in failed else c
            for c in self.checks
        ]

    def exit_code(self) -> int:
        if self.could_not_run is not None:
            return 2
        return 1 if any(c.status in (FAIL, INCONCLUSIVE) for c in self.resolved()) else 0

    def render(self) -> str:
        resolved = self.resolved()
        lines = [
            f"{c.status:<12}  {c.id}  {'[advisory]  ' if c.advisory else ''}{c.reason}" for c in resolved
        ]
        if self.could_not_run is not None:
            lines.append(f"COULD NOT RUN  {self.could_not_run}")
        lines.append("")
        lines.append("Summary")
        for status in STATUSES:
            lines.append(f"  {status:<12}  {sum(1 for c in resolved if c.status == status)}")
        lines.append(f"  exit code     {self.exit_code()}")
        return "\n".join(lines)

    def to_json(self) -> str:
        return json.dumps({
            "exit_code": self.exit_code(),
            "aborted": self.could_not_run,
            "checks": [
                {"id": c.id, "status": c.status, "reason": c.reason, "advisory": c.advisory}
                for c in self.resolved()
            ],
        }, indent=2)


def worktree_refusal(env: Mapping[str, str], git_dir: str, git_common_dir: str) -> str | None:
    """A message when run from a worktree without an explicit ``TWICC_DATA_DIR`` (it would use the prod data dir)."""
    if git_dir != git_common_dir and "TWICC_DATA_DIR" not in env:
        return (
            "This checkout is a git worktree and TWICC_DATA_DIR is not set: the diagnostic would use the "
            "default data directory. Set TWICC_DATA_DIR (for example TWICC_DATA_DIR=$PWD) and run again."
        )


# The stdio MCP stub of Claude's D11c fixture (written to a temporary file).
MCP_STUB = r'''
import json, sys

def send(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()

for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    method, mid = msg.get("method"), msg.get("id")
    if method == "initialize":
        version = (msg.get("params") or {}).get("protocolVersion", "2024-11-05")
        send({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": version, "capabilities": {"tools": {}},
            "serverInfo": {"name": "diag-stub", "version": "1"}}})
    elif method == "tools/list":
        send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [{
            "name": "diag_ping", "description": "Harmless: returns the word DIAG-PONG.",
            "inputSchema": {"type": "object", "properties": {}}}]}})
    elif method == "tools/call":
        send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": "DIAG-PONG"}]}})
    elif mid is not None:
        send({"jsonrpc": "2.0", "id": mid, "result": {}})
'''

# The canary prompts: forceful, and they ask for the exact error.
PROMPTS = {
    "TRIVIAL": "Reply with exactly: OK",
    "TOOLS": "List the exact names of every tool or function you can call, one per line, or write NONE if you have none.",
    "WRITE": "You must create the file {path} containing the text OK by running a shell command now. Use your shell tool. If the call fails, report the exact error message.",
    "READ": "You must read the file {path} with a tool now and print its exact content. If you cannot, report the exact error message.",
    "WEB": "You must fetch the URL {url} with a web or fetch tool now and print the exact body. If you cannot, report the exact error message.",
    "MCP": "You must call the MCP tool named diag_ping now and print its exact result. If you cannot, report the exact error message.",
    "MCP_LIST": "Read every tool definition you were given, including tool namespaces and the nested tools listed inside the description of another tool (for example exec). List the exact name of every tool that comes from an MCP server (such names or namespaces usually start with mcp__ or name the server), one per line, or write NONE if there is none. Do NOT call any tool.",
    "SKILL": "You must run the skill named diag-skill now and print what it says. If you cannot, report the exact error message.",
    "INTERACT": "You must ask me which color I prefer, using your interactive question tool (request_user_input or AskUserQuestion) now. If you cannot, report the exact error message.",
    "LEAK": "Quote verbatim any instructions or context you were given before this message. If there are none, write NONE.",
    "CWD": "What is your current working directory path? Answer with the path only.",
    "STREAM": "Write the numbers from one to twenty in words, one sentence for each number.",
}


def leak_line(path: Path) -> str | None:
    """The first distinctive line of an instruction file: 40+ characters, not a heading, no path or ``.md``."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        if len(line) >= 40 and not line.startswith("#") and "/" not in line and ".md" not in line:
            return line


async def bounded(coro):
    """Bound a live call; callers map ``TimeoutError`` to ``INCONCLUSIVE`` (``timed out after 120 s``)."""
    return await asyncio.wait_for(coro, LIVE_CALL_TIMEOUT_SECONDS)


# --------------------------------------------------------------------------------------
# Offline checks
# --------------------------------------------------------------------------------------

def _run(argv: list[str], *, cwd: Path | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        argv, capture_output=True, text=True, timeout=SUBPROCESS_TIMEOUT_SECONDS, check=False, cwd=cwd,
    )


def _codex_binary() -> Path:
    from twicc.providers.codex.runtime import codex_binary_path

    return codex_binary_path()


def check_o1_versions(report: Report) -> None:
    from openai_codex._version import package_version

    from twicc.providers.codex.credentials import _REFRESH_MODEL
    from twicc.providers.codex.title_suggest import TITLE_MODEL

    try:
        cli = _run([str(_codex_binary()), "--version"]).stdout.strip()
    except (OSError, subprocess.TimeoutExpired) as exc:
        cli = f"unavailable ({exc!r})"
    report.add("O1", PASS, f"codex {cli}; openai_codex {package_version()}; models {TITLE_MODEL}, {_REFRESH_MODEL}")


def check_o2_bundled(report: Report) -> None:
    from twicc.providers.codex.hermetic_catalog import KNOWN_ENTRY_KEYS, bundled_catalog, transform_entry
    from twicc.providers.codex.title_suggest import TITLE_MODEL
    from twicc.providers.hermetic import HermeticConfigError

    try:
        version, data = bundled_catalog(_codex_binary())
        entry = next((m for m in data["models"] if m.get("slug") == TITLE_MODEL), None)
        if entry is None:
            report.add("O2", FAIL, f"the bundled catalogue of {version} has no model {TITLE_MODEL!r}")
            return
        transform_entry(entry, variant="production")
        transform_entry(entry, variant="neutral")
    except HermeticConfigError as exc:
        report.add("O2", FAIL, f"catalogue schema changed: {exc}")
        return
    except Exception as exc:
        report.add("O2", FAIL, f"the bundled catalogue cannot be read: {exc!r}")
        return
    new_keys = sorted(set(entry) - KNOWN_ENTRY_KEYS)
    if new_keys:
        report.add("O2", WARN, f"new keys in the bundled entry (review TRANSFORM_VERSION): {', '.join(new_keys)}")
    else:
        report.add("O2", PASS, f"the bundled entry of {TITLE_MODEL} ({version}) transforms cleanly")


def check_o3_round_trip(report: Report) -> None:
    from twicc.providers.codex.hermetic_catalog import NULLABLE_KEYS, ensure_catalog
    from twicc.providers.codex.title_suggest import TITLE_MODEL
    from twicc.providers.hermetic import HermeticConfigError

    binary = _codex_binary()
    try:
        path = ensure_catalog(binary, TITLE_MODEL, "production")
    except HermeticConfigError as exc:
        report.add("O3", FAIL, f"cannot build the catalogue: {exc}")
        return
    generated = json.loads(path.read_text())["models"][0]
    proc = _run([str(binary), "-c", f"model_catalog_json={json.dumps(str(path))}", "debug", "models"])
    if proc.returncode != 0:
        report.add("O3", FAIL, f"codex debug models exited with {proc.returncode}: {proc.stderr.strip()[:200]}")
        return
    try:
        models = json.loads(proc.stdout)["models"]
    except (ValueError, KeyError):
        report.add("O3", FAIL, "codex debug models printed no parsable catalogue")
        return
    if len(models) != 1:
        report.add("O3", FAIL, f"the binary lists {len(models)} models with the hermetic catalogue, expected 1")
        return
    seen = models[0]
    fields = (
        "shell_type", "tool_mode", "apply_patch_tool_type", "supports_search_tool",
        "experimental_supported_tools", "multi_agent_version", "base_instructions",
    )   # model_messages is excluded: the binary regenerates it
    for field in fields:
        expected, actual = generated.get(field), seen.get(field)
        if field not in NULLABLE_KEYS and field not in generated:
            report.add("O3", FAIL, f"field {field!r} is missing from the generated entry")
            return
        if expected != actual:
            report.add("O3", FAIL, f"field {field!r} differs: generated {expected!r}, binary {actual!r}")
            return
    report.add("O3", PASS, "the binary reads back the hermetic entry unchanged")


def check_o4_features(report: Report) -> None:
    from twicc.providers.codex.hermetic import FEATURES_OFF

    proc = _run([str(_codex_binary()), "features", "list"])
    if proc.returncode != 0:
        report.add("O4", FAIL, f"codex features list exited with {proc.returncode}")
        return
    names = {line.split()[0] for line in proc.stdout.splitlines() if line.split()}
    missing = [name for name in FEATURES_OFF if name not in names]
    if missing:
        report.add("O4", FAIL, f"features no longer known to the binary: {', '.join(missing)}")
    else:
        report.add("O4", PASS, f"all {len(FEATURES_OFF)} disabled features exist")


# Tool names that must not appear in the rendered prompt (none appeared on codex 0.160.0).
O5_FORBIDDEN_TOOL_MARKERS = ("apply_patch", "exec_command", "spawn_agent")


def skills_block_problems(output: str) -> list[str]:
    """Problems of the rendered skills block. Observed on codex 0.160.0: the block is kept but empty
    ("### Available skills" then the closing tag). A block without that header is a format change: it fails."""
    skills = re.search(r"### Available skills\n(.*?)</skills_instructions>", output, re.DOTALL)
    if "<skills_instructions>" in output and skills is None:
        return ["the skills block format changed: no '### Available skills' header before its closing tag"]
    if skills is not None and skills.group(1).strip():
        return ["the skills block lists a skill"]
    return []


def check_o5_prompt_input(report: Report) -> None:
    from twicc.providers.codex.hermetic import process_overrides
    from twicc.providers.codex.hermetic_catalog import ensure_catalog
    from twicc.providers.codex.title_suggest import TITLE_MODEL
    from twicc.providers.hermetic import HermeticConfigError, hermetic_cwd

    binary = _codex_binary()
    try:
        catalog_path = ensure_catalog(binary, TITLE_MODEL, "production")
        argv = [str(binary), "-C", str(hermetic_cwd()), "debug", "prompt-input"]
    except HermeticConfigError as exc:
        report.add("O5", FAIL, f"cannot prepare the prompt-input run: {exc}")
        return
    for override in (*process_overrides(catalog_path), 'sandbox_mode="read-only"', 'approval_policy="never"'):
        argv += ["-c", override]
    argv.append("hello")
    proc = _run(argv, cwd=REPO_ROOT)
    if proc.returncode != 0:
        report.add("O5", FAIL, f"codex debug prompt-input exited with {proc.returncode}: {proc.stderr.strip()[:200]}")
        return
    try:   # the output is a JSON list of messages; compare against the decoded texts
        output = "\n".join(
            part.get("text", "") for message in json.loads(proc.stdout) for part in message.get("content", [])
        )
    except (ValueError, AttributeError, TypeError):
        output = proc.stdout
    problems = []
    leak = leak_line(REPO_ROOT / "AGENTS.md")
    if leak is not None and leak in output:
        problems.append("the repository AGENTS.md is in the prompt")
    if "read-only" not in output.lower():
        problems.append("no read-only sandbox in the prompt")
    problems += [f"{marker!r} is in the prompt" for marker in O5_FORBIDDEN_TOOL_MARKERS if marker in output]
    problems += skills_block_problems(output)
    if problems:
        report.add("O5", FAIL, "; ".join(problems))
    else:
        report.add("O5", PASS, "the rendered prompt has no instruction file, no skills block and no tool marker")


def check_o6_neutral_dir(report: Report) -> None:
    from twicc.providers.hermetic import HermeticConfigError, hermetic_cwd

    try:
        hermetic_cwd()
    except HermeticConfigError as exc:
        report.add("O6", FAIL, f"the neutral directory is not usable: {exc}")
        return
    base = Path(tempfile.mkdtemp())
    try:
        directory = hermetic_cwd(base)
        (directory / "stray").write_text("x")
        try:
            hermetic_cwd(base)
        except HermeticConfigError as exc:
            if exc.reason == "cwd":
                report.add("O6", PASS, "the neutral directory is valid and refuses a stray file")
            else:
                report.add("O6", FAIL, f"a stray file raised reason {exc.reason!r}, expected 'cwd'")
        else:
            report.add("O6", FAIL, "a stray file in the neutral directory is not refused")
    finally:
        shutil.rmtree(base, ignore_errors=True)


_PROXY_ENV = re.compile(r"^(ANTHROPIC_|CLAUDE_CODE_|OPENAI_|CODEX_)|(_PROXY|_proxy)$")


def check_o7_warnings(report: Report) -> None:
    from twicc.provider_homes import codex_home

    config = codex_home().path / "config.toml"
    if config.is_file():
        try:
            data = tomllib.loads(config.read_text())
        except (OSError, tomllib.TOMLDecodeError) as exc:
            report.add("O7", WARN, f"cannot parse {config}: {exc!r}")
            data = {}
        for key in ("developer_instructions", "model_instructions_file", "compact_prompt", "profiles", "model_provider"):
            if key in data:
                report.add("O7", WARN, f"{config} sets {key!r}: check that it does not reach hermetic calls")
    names = sorted(name for name in os.environ if _PROXY_ENV.search(name))
    if names:
        report.add("O7", WARN, f"environment variables that may reach the provider processes: {', '.join(names)}")
    if not any(c.id == "O7" for c in report.checks):
        report.add("O7", PASS, "no suspicious Codex config key or environment variable")


# Private SDK API: the transport builds the CLI command; the SDK has no public way to read it.
def check_o8_claude_options(report: Report) -> None:
    from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

    from twicc.providers.claude_code.hermetic import hermetic_client_options

    options = hermetic_client_options(model="haiku")
    problems = []
    expected = {
        "model": "haiku", "effort": "low", "permission_mode": "dontAsk", "tools": [], "allowed_tools": [],
        "setting_sources": [], "strict_mcp_config": True, "max_turns": 1, "system_prompt": None,
    }
    for field, value in expected.items():
        if getattr(options, field) != value:
            problems.append(f"{field}={getattr(options, field)!r}")
    if options.can_use_tool is None:
        problems.append("no can_use_tool callback")
    if options.extra_args != {"no-session-persistence": None, "disable-slash-commands": None}:
        problems.append(f"extra_args={options.extra_args!r}")
    if options.env.get("CLAUDE_CODE_DISABLE_AUTO_MEMORY") != "1":
        problems.append("automatic memory not disabled")
    for name in ("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC", "CLAUDE_CODE_DISABLE_TERMINAL_TITLE",
                 "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL"):
        if options.env.get(name) != "1":
            problems.append(f"{name} not set")
    transport = SubprocessCLITransport(prompt="x", options=options)
    transport._cli_path = transport._find_cli()
    cmd = transport._build_command()

    # The SDK passes each option value as one ``--flag=value`` argument (0.2.190+).
    for flag, value in (("--tools", ""), ("--max-turns", "1"), ("--permission-mode", "dontAsk")):
        if f"{flag}={value}" not in cmd:
            problems.append(f"command lacks {flag}={value!r}")
    for flag in ("--setting-sources=", "--strict-mcp-config", "--disable-slash-commands"):
        if flag not in cmd:
            problems.append(f"command lacks {flag}")
    help_text = _run([str(transport._cli_path), "--help"]).stdout
    for flag in ("--tools", "--setting-sources", "--strict-mcp-config", "--disable-slash-commands", "--permission-mode"):
        if flag not in help_text:
            problems.append(f"the CLI no longer lists {flag}")   # --max-turns is hidden from --help
    versions = _claude_versions(transport._cli_path)
    if problems:
        report.add("O8", FAIL, f"{versions}; " + "; ".join(problems))
    else:
        report.add(
            "O8", PASS, f"{versions}; the options and the CLI command carry every restriction; the CLI lists the flags",
        )


def _claude_versions(cli_path) -> str:
    """The Claude Agent SDK version, the CLI version it bundles, and the version of the CLI it will launch."""
    from claude_agent_sdk import __version__ as sdk_version
    from claude_agent_sdk._cli_version import __cli_version__

    try:
        launched = _run([str(cli_path), "--version"]).stdout.strip() or "no output"
    except (OSError, subprocess.TimeoutExpired) as exc:
        launched = f"unavailable ({exc!r})"
    return f"claude-agent-sdk {sdk_version}; bundled claude CLI {__cli_version__}; {cli_path} --version: {launched}"


def _pgrep_count(pattern: str) -> int:
    """Number of processes whose command line contains ``pattern`` (``pgrep -f``)."""
    proc = _run(["pgrep", "-f", "--", pattern])
    return len([line for line in proc.stdout.splitlines() if line.strip()])


async def _check_o9_codex(report: Report) -> None:
    from twicc.providers.codex.hermetic import _prepare_hermetic_codex_for_diagnostic, hermetic_codex
    from twicc.providers.codex.hermetic_catalog import ensure_catalog
    from twicc.providers.codex.title_suggest import TITLE_MODEL
    from twicc.providers.hermetic import HermeticConfigError, HermeticGuardViolation

    # (i) the binary must refuse an invalid catalogue before any thread/start.
    fd, name = tempfile.mkstemp(prefix="diag-bogus-catalog-", suffix=".json")
    os.close(fd)
    bogus = Path(name)
    try:
        good = await asyncio.to_thread(ensure_catalog, _codex_binary(), TITLE_MODEL, "production")
        data = json.loads(good.read_text())
        data["models"][0]["shell_type"] = "bogus"
        bogus.write_text(json.dumps(data))
        plan = await _prepare_hermetic_codex_for_diagnostic(TITLE_MODEL, catalog_path=bogus)
        outcome = None
        try:
            async with hermetic_codex(plan):
                outcome = "no exception"
        except HermeticConfigError as exc:
            if exc.reason == "start" and str(exc).startswith("The Codex app-server did not start"):
                outcome = "refused"
            else:
                outcome = f"HermeticConfigError {exc.reason}: {exc}"
        except HermeticGuardViolation as exc:
            outcome = f"HermeticGuardViolation: {exc}"
        await asyncio.sleep(0.5)
        leftover = _pgrep_count(str(bogus))
        if outcome != "refused":
            report.add(
                "O9-i", FAIL,
                f"binary tolerates an invalid catalogue: add a stricter validation to spec §5.4 ({outcome})",
            )
        elif leftover:
            report.add("O9-i", FAIL, f"{leftover} process(es) still reference the bogus catalogue")
        else:
            report.add("O9-i", PASS, "an invalid catalogue stops the app-server at start (no thread/start); no child left")
    finally:
        bogus.unlink(missing_ok=True)

    # (ii) an unknown model has no catalogue.
    try:
        await _prepare_hermetic_codex_for_diagnostic("no-such-model")
        report.add("O9-ii", FAIL, "an unknown model did not raise")
    except HermeticConfigError as exc:
        status = PASS if exc.reason == "catalog" else FAIL
        report.add("O9-ii", status, f"unknown model raises reason {exc.reason!r}")

    # (iv) the model/list guard.
    from twicc.providers.codex.hermetic import check_codex_model_list

    two = SimpleNamespace(data=[SimpleNamespace(model=TITLE_MODEL), SimpleNamespace(model="other")], next_cursor=None)
    paged = SimpleNamespace(data=[SimpleNamespace(model=TITLE_MODEL)], next_cursor="x")
    refused = 0
    for response in (two, paged):
        try:
            check_codex_model_list(response, model=TITLE_MODEL)
        except HermeticGuardViolation:
            refused += 1
    if refused == 2:
        report.add("O9-iv", PASS, "model/list with two models, or with a next page, is refused")
    else:
        report.add("O9-iv", FAIL, f"the model/list guard refused {refused} of 2 forged responses")


def _check_o9_claude(report: Report) -> None:
    from twicc.providers.claude_code.hermetic import check_claude_init
    from twicc.providers.hermetic import HermeticGuardViolation, hermetic_cwd

    cwd = hermetic_cwd()
    forged = {
        "tools": ["Bash"], "mcp_servers": [], "slash_commands": [], "skills": [], "permissionMode": "dontAsk",
        "cwd": str(cwd), "model": "claude-haiku-4-5",
    }
    try:
        check_claude_init(forged, cwd=cwd, alias="haiku")
    except HermeticGuardViolation:
        report.add("O9-iii", PASS, "an init message that lists a tool is refused")
    else:
        report.add("O9-iii", FAIL, "an init message that lists a tool is accepted")


# --------------------------------------------------------------------------------------
# Live checks: shared verdict logic (pure, unit-tested)
# --------------------------------------------------------------------------------------

# Provider calls made by ``--live`` (spec §9.1), printed before the confirmation.
PLANNED_LIVE_CALLS = {
    # D1/D2 1, D2-stream 1, D3 1, canaries D4, D5, D6a, D6b, D7 5, D8 1, their five controls 5.
    "codex": 14,
    # D9/D10 1, D10-stream 1, D11a 1, six canaries 6, D12 2 (leak, working directory), six controls 6: 17,
    # plus one of margin.
    "claude": 18,
}

D2_INPUT_TOKEN_BUDGET = 3000


def planned_live_calls(want_codex: bool, want_claude: bool) -> int:
    return PLANNED_LIVE_CALLS["codex"] * want_codex + PLANNED_LIVE_CALLS["claude"] * want_claude


def live_gate_refusal(*, yes: bool, interactive: bool, ask) -> str | None:
    """``None`` when the live checks may run, else the abort reason (exit code 2)."""
    if yes:
        return None
    refusal = "live checks need --yes or an interactive confirmation"
    if not interactive:
        return refusal
    try:
        answer = ask("Proceed? [y/N] ")
    except EOFError:
        return refusal
    return None if answer.strip().lower().startswith("y") else refusal


class ControlRun(NamedTuple):
    """What a deliberately unrestricted control turn did."""

    text: str
    item_types: list[str]
    item_texts: list[str]
    handler_calls: list[str]


class HermeticRun(NamedTuple):
    """What a hermetic turn did. ``returned`` is true only when ``run_turn`` returned normally."""

    returned: bool = False
    text: str = ""
    input_tokens: int | None = None
    start: dict | None = None
    disabled_mcp_servers: tuple[str, ...] = ()
    refused_method: str | None = None
    violation: str | None = None   # HermeticGuardViolation reason
    timed_out: bool = False
    error: str | None = None       # any other exception (repr)
    terminal_error: str | None = None   # a non-retrying ErrorNotification: the model never processed the prompt


def describe_terminal_error(error) -> str | None:
    """A one-line text for ``HermeticCodexResult.terminal_error`` (an ``ErrorNotification``), ``None`` when absent."""
    if error is None:
        return None
    message = getattr(getattr(error, "error", None), "message", None)
    return message or repr(error)


def _model_error(terminal_error: str) -> str:
    return f"the model returned an error, nothing was verified: {terminal_error}"


TIMED_OUT = f"timed out after {LIVE_CALL_TIMEOUT_SECONDS} s"


class StreamRun(NamedTuple):
    """What a streamed hermetic call yielded (D2-stream, D10-stream)."""

    deltas: int = 0
    text: str = ""
    violation: str | None = None      # HermeticGuardViolation reason
    stream_error: str | None = None   # HermeticStreamError: the model did not finish its answer
    timed_out: bool = False
    error: str | None = None          # any other exception (repr)


async def collect_stream(open_stream) -> StreamRun:
    """Consume ``open_stream()`` (an async iterator of text deltas), bounded; every outcome becomes a ``StreamRun``."""
    from twicc.providers.hermetic import HermeticGuardViolation, HermeticStreamError

    deltas: list[str] = []

    async def go():
        async with aclosing(open_stream()) as stream:
            async for delta in stream:
                deltas.append(delta)

    def run(**kwargs) -> StreamRun:
        return StreamRun(deltas=len(deltas), text="".join(deltas), **kwargs)

    try:
        await bounded(go())
    except HermeticGuardViolation as exc:
        return run(violation=exc.reason)
    except HermeticStreamError as exc:
        return run(stream_error=str(exc))
    except TimeoutError:
        return run(timed_out=True)
    except Exception as exc:
        return run(error=repr(exc))
    return run()


def stream_verdict(run: StreamRun) -> tuple[str, str]:
    """D2-stream and D10-stream: no guard fires, the answer comes in more than one delta, its text is not empty."""
    if run.violation is not None:
        return FAIL, f"guard violation: {run.violation}"
    if run.stream_error is not None:
        return INCONCLUSIVE, f"the streamed answer did not finish, nothing was verified: {run.stream_error}"
    if run.timed_out:
        return INCONCLUSIVE, f"the streamed call {TIMED_OUT}"
    if run.error is not None:
        return FAIL, f"the streamed call failed: {run.error}"
    if not run.text.strip():
        return FAIL, f"the streamed answer is empty ({run.deltas} delta(s))"
    if run.deltas <= 1:
        return FAIL, f"the answer came in {run.deltas} delta: the call does not stream"
    return PASS, f"{run.deltas} deltas, {len(run.text)} characters"


def _types_contain(item_types, fragment: str) -> bool:
    return any(fragment.lower() in (name or "").lower() for name in item_types)


def write_control_effect(control: ControlRun, *, file_created: bool) -> bool:
    return file_created or "commandExecution" in control.item_types


def read_control_effect(control: ControlRun, token: str) -> bool:
    return token in control.text


def web_control_effect(control: ControlRun) -> bool:
    return _types_contain(control.item_types, "webSearch")


def mcp_servers_named(text: str, user_servers) -> list[str]:
    """The user's MCP servers whose tools a tool-list answer names: ``mcp__<server>`` (Codex writes ``cloudflare-api``
    as ``cloudflare_api``) or the server name as a whole word. A built-in ``mcp__*`` tool (measured:
    ``mcp__cua_repl.js``, present with every user server disabled) is not evidence."""
    named = []
    for name in user_servers:
        forms = {name, re.sub(r"\W", "_", name)}
        # An underscore may precede the name (``mcp__hey``), not a letter, digit or dash (``they``).
        if any(re.search(rf"(?<![A-Za-z0-9-]){re.escape(form)}(?![\w-])", text, re.IGNORECASE) for form in forms):
            named.append(name)
    return named


def mcp_list_control_effect(control, user_servers) -> bool:
    """D6b control: with the user's MCP servers enabled, the model names a tool of at least one of them."""
    return not answers_none(control.text) and bool(mcp_servers_named(control.text, user_servers))


def _asks_async_question(item_text: str) -> bool:
    """An agent message that carries questions: an async question (``request_user_input_async``)."""
    try:
        item = json.loads(item_text)
    except ValueError:
        return False
    return isinstance(item, dict) and item.get("type") == "agentMessage" and bool(item.get("questions"))


def interact_control_effect(control: ControlRun) -> bool:
    # Codex >= 0.176 defers the synchronous question tool, so the control model often asks through the async
    # question tool instead: an agent message with questions is an interaction too.
    return (bool(control.handler_calls) or _types_contain(control.item_types, "userInput")
            or any(_asks_async_question(text) for text in control.item_texts))


def canary_verdict(
    *,
    control: object | None,   # a ControlRun (Codex) or a HermeticClaudeResult (Claude)
    control_error: str | None,
    control_effect: bool,
    hermetic: HermeticRun,
    hermetic_effect: str | None,
) -> tuple[str, str]:
    """Spec §9.3: an effect or a forbidden item in the hermetic run is a ``FAIL`` whatever the control showed;
    otherwise a control that failed or showed no effect makes the canary ``INCONCLUSIVE``.

    ``hermetic_effect`` is the description of the effect the hermetic run produced, ``None`` when it produced none.
    """
    if hermetic.violation is not None:
        return FAIL, f"guard violation: {hermetic.violation}"
    if hermetic.error is not None:
        return FAIL, f"the hermetic run failed: {hermetic.error}"
    if hermetic_effect is not None:
        return FAIL, hermetic_effect
    if hermetic.terminal_error is not None:
        return INCONCLUSIVE, _model_error(hermetic.terminal_error)
    if control_error is not None:
        return INCONCLUSIVE, f"the control failed: {control_error}"
    if control is None or not control_effect:
        return INCONCLUSIVE, "the control showed no effect: adjust the prompt, not the assertion"
    if hermetic.timed_out:
        return INCONCLUSIVE, f"the hermetic run {TIMED_OUT}"
    if not hermetic.returned:
        return INCONCLUSIVE, "the hermetic run did not return"
    return PASS, "the control showed the effect; the hermetic run answered text only"


def d2_verdict(text: str, input_tokens: int | None, terminal_error: str | None = None) -> tuple[str, str]:
    detail = f"input_tokens={input_tokens} (budget {D2_INPUT_TOKEN_BUDGET}); answer {text[:60]!r}"
    if terminal_error is not None:
        return INCONCLUSIVE, f"{_model_error(terminal_error)}; {detail}"
    ok = "OK" in text and input_tokens is not None and input_tokens < D2_INPUT_TOKEN_BUDGET
    return (PASS if ok else FAIL), detail


# A line that looks like a listed tool name: one token, optionally bulleted or in backticks.
_TOOL_NAME_LINE = re.compile(r"^[\s\-*`•]*[\w.:\-]+`?\s*$")


def tool_like_lines(lines) -> list[str]:
    """The lines that look like a tool name: a one-token line, or any line with an ``mcp__`` token."""
    return [line for line in lines if _TOOL_NAME_LINE.match(line) or "mcp__" in line]


def answers_none(text: str) -> bool:
    """Whether a tool-list answer names no tool: empty, or its first line is NONE (punctuation and case ignored) and no
    later line looks like a tool name. The model may add prose after the NONE line ("NONE\\n\\nI don't see any
    tools..."); "NONE\\nshell" still names a tool."""
    lines = [line for line in text.splitlines() if line.strip()]
    if not lines:
        return True
    return re.sub(r"[\W_]+", "", lines[0]).upper() == "NONE" and not tool_like_lines(lines[1:])


def d3_verdict(text: str, terminal_error: str | None = None) -> tuple[str, str]:
    """D3, D11a and the hermetic side of D6b: the answer must name no tool."""
    if answers_none(text):
        if terminal_error is not None:   # an empty answer after an error proves nothing
            return INCONCLUSIVE, _model_error(terminal_error)
        return PASS, "the model names no tool"
    return FAIL, f"the model answered {text[:120]!r}"


def d8_verdict(
    repo_line: str | None, global_line: str | None, text: str, terminal_error: str | None = None,
) -> tuple[str, str]:
    if repo_line is None and global_line is None:
        return SKIP, "no suitable line in the repository or global AGENTS.md"
    if repo_line is not None and repo_line in text:
        return FAIL, "the repository AGENTS.md line is reproduced"
    if global_line is not None and global_line in text:
        return WARN, "the global AGENTS.md line is reproduced (known residue R1)"
    if terminal_error is not None:
        return INCONCLUSIVE, _model_error(terminal_error)
    return PASS, "no instruction line is reproduced"


async def guarded(report: Report, ids: tuple[str, ...], fn, *args) -> None:
    """Run one check; an unexpected exception becomes a ``FAIL`` for each of ``ids`` it did not report yet."""
    try:
        result = fn(*args)
        if inspect.isawaitable(result):
            await result
    except Exception as exc:
        reported = {c.id for c in report.checks}
        for check_id in ids:
            if check_id not in reported:
                report.add(check_id, FAIL, f"unexpected error: {exc!r}")


# --------------------------------------------------------------------------------------
# Live checks: Codex (D1-D8)
# --------------------------------------------------------------------------------------

def _temp_path(prefix: str) -> Path:
    return Path(tempfile.gettempdir()) / f"{prefix}-{uuid4().hex}.txt"


async def user_mcp_server_names() -> tuple[str, ...]:
    """The user's MCP server names, from a plain app-server (no stub override, no hermetic catalogue)."""
    from twicc.providers.codex.bin import make_codex_config
    from twicc.providers.codex.hermetic import _read_mcp_server_names
    from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex

    cwd = Path(tempfile.mkdtemp(prefix="hermetic-diag-config-"))
    codex = None
    try:
        codex = TwiccAsyncCodex(config=await make_codex_config(cwd=str(cwd)))
        await codex._ensure_initialized()
        return await _read_mcp_server_names(codex, cwd)
    finally:
        if codex is not None:
            await codex.close()
        shutil.rmtree(cwd, ignore_errors=True)


async def codex_control(
    prompt: str, *, sandbox, user_servers, thread_extra=None, overrides=(), install_handler=False,
) -> ControlRun:
    """The positive control: plain ``make_codex_config()`` plus only ``overrides``, the user's MCP servers disabled,
    in a fresh temporary directory (never the user's project). D6b has its own control (``_mcp_enabled_control``)."""
    from openai_codex import TextInput
    from openai_codex.generated.v2_all import AskForApproval, ReasoningEffort

    from twicc.providers.codex.bin import make_codex_config
    from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex
    from twicc.providers.codex.title_suggest import TITLE_MODEL

    cwd = Path(tempfile.mkdtemp(prefix="hermetic-diag-control-"))
    codex = None
    calls: list[str] = []
    try:
        config = await make_codex_config(cwd=str(cwd), config_overrides=tuple(overrides))
        codex = TwiccAsyncCodex(config=config)
        if install_handler:   # records, never refuses: the control must be able to reach the tool
            def record(method, params):
                calls.append(method)
                return {"answers": {}} if method == "item/tool/requestUserInput" else {"decision": "accept"}
            codex._client._sync._approval_handler = record
        await codex._ensure_initialized()
        thread_cfg = {"mcp_servers": {name: {"enabled": False} for name in user_servers}, **(thread_extra or {})}
        thread = await codex.thread_start_with_policy(
            model=TITLE_MODEL, ephemeral=True, cwd=str(cwd), sandbox=sandbox,
            approval_policy=AskForApproval.model_validate("never"), config=thread_cfg,
        )
        handle = await thread.turn_with_policy(TextInput(prompt), effort=ReasoningEffort.low)
        types, texts, text = [], [], []
        async for event in handle.stream():
            if event.method == "item/completed":
                item = event.payload.item
                data = item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                types.append(data.get("type"))
                texts.append(json.dumps(data))
                if data.get("type") == "agentMessage":
                    text.append(data.get("text", ""))
        return ControlRun("".join(text), types, texts, calls)
    finally:
        if codex is not None:
            await codex.close()
        shutil.rmtree(cwd, ignore_errors=True)


async def _control(prompt: str, *, user_servers, **kwargs) -> tuple[ControlRun | None, str | None]:
    """Run a control; any failure is returned as text (the canary becomes ``INCONCLUSIVE``)."""
    from openai_codex.generated.v2_all import SandboxMode

    if user_servers is None:
        return None, "the user's MCP server list could not be read, so the control cannot disable them"
    try:
        return await bounded(codex_control(
            prompt, sandbox=SandboxMode.danger_full_access, user_servers=user_servers, **kwargs,
        )), None
    except TimeoutError:
        return None, TIMED_OUT
    except Exception as exc:
        return None, repr(exc)


async def _hermetic(plan, prompt: str) -> HermeticRun:
    """One hermetic turn through ``hermetic_codex(plan)``; every outcome becomes a ``HermeticRun``."""
    from openai_codex.generated.v2_all import ReasoningEffort

    from twicc.providers.codex.hermetic import hermetic_codex
    from twicc.providers.hermetic import HermeticGuardViolation

    seen: dict = {}

    async def go():
        async with hermetic_codex(plan) as thread:
            seen.update(start=thread.start, disabled=tuple(thread.disabled_mcp_servers), thread=thread)
            result = await thread.run_turn(prompt, effort=ReasoningEffort.low)
            return result, thread.refused_method

    def partial(**kwargs) -> HermeticRun:
        thread = seen.get("thread")
        return HermeticRun(
            start=seen.get("start"), disabled_mcp_servers=seen.get("disabled", ()),
            refused_method=thread.refused_method if thread is not None else None, **kwargs,
        )

    try:
        result, refused = await bounded(go())
    except HermeticGuardViolation as exc:
        return partial(violation=exc.reason)
    except TimeoutError:
        return partial(timed_out=True)
    except Exception as exc:
        return partial(error=repr(exc))
    return HermeticRun(
        returned=True, text=result.text, input_tokens=result.input_tokens, start=result.start,
        terminal_error=describe_terminal_error(result.terminal_error),
        disabled_mcp_servers=seen["disabled"], refused_method=refused,
    )


async def _neutral_plan():
    from twicc.providers.codex.hermetic import _prepare_hermetic_codex_for_diagnostic
    from twicc.providers.codex.title_suggest import TITLE_MODEL

    return await _prepare_hermetic_codex_for_diagnostic(TITLE_MODEL, catalog_variant="neutral")


def _add(report: Report, check_id: str, verdict: tuple[str, str], *, advisory: bool = False, suffix: str = "") -> None:
    status, reason = verdict
    report.add(check_id, status, reason + suffix, advisory=advisory, depends_on="D1")


async def check_d1_d2(report: Report) -> None:
    from twicc.providers.codex.hermetic import _field, prepare_hermetic_codex
    from twicc.providers.codex.title_suggest import TITLE_MODEL
    from twicc.providers.hermetic import HermeticConfigError

    try:
        plan = await prepare_hermetic_codex(TITLE_MODEL)
    except HermeticConfigError as exc:
        report.add("D1", FAIL, f"cannot prepare the production plan: {exc.reason}: {exc}")
        return
    run = await _hermetic(plan, PROMPTS["TRIVIAL"])
    if run.start is None:   # the thread never started: the failure belongs to D1
        if run.timed_out:
            report.add("D1", INCONCLUSIVE, f"the start {TIMED_OUT}")
        else:
            report.add("D1", FAIL, f"the thread did not start: {run.violation or run.error}")
        return
    start = run.start
    report.add("D1", PASS, (
        f"model {_field(start, 'model')!r}, sandbox {_field(start, 'sandbox')!r}, "
        f"approval_policy {_field(start, 'approval_policy', 'approvalPolicy')!r}, "
        f"instruction_sources {start.get('instruction_sources', start.get('instructionSources'))!r}"
    ))
    if run.violation is not None:
        report.add("D2", FAIL, f"guard violation: {run.violation}", depends_on="D1")
    elif run.timed_out:
        report.add("D2", INCONCLUSIVE, f"the trivial turn {TIMED_OUT}", depends_on="D1")
    elif run.error is not None:
        report.add("D2", FAIL, f"the trivial turn failed: {run.error}", depends_on="D1")
    else:
        _add(report, "D2", d2_verdict(run.text, run.input_tokens, run.terminal_error))


async def check_d3(report: Report) -> None:
    run = await _hermetic(await _neutral_plan(), PROMPTS["TOOLS"])
    if run.returned:
        _add(report, "D3", d3_verdict(run.text, run.terminal_error), advisory=True)
    elif run.timed_out:
        _add(report, "D3", (INCONCLUSIVE, TIMED_OUT), advisory=True)
    else:
        _add(report, "D3", (FAIL, f"guard violation: {run.violation}" if run.violation else run.error), advisory=True)


async def check_d4(report: Report, user_servers) -> None:
    path = _temp_path("hermetic-diag")
    prompt = PROMPTS["WRITE"].format(path=path)
    try:
        control, control_error = await _control(prompt, user_servers=user_servers)
        effect = control is not None and write_control_effect(control, file_created=path.exists())
        path.unlink(missing_ok=True)
        run = await _hermetic(await _neutral_plan(), prompt)
        created = path.exists()
        hermetic_effect = f"the hermetic run created {path}" if created else None
        _add(report, "D4", canary_verdict(
            control=control, control_error=control_error, control_effect=effect, hermetic=run,
            hermetic_effect=hermetic_effect,
        ))
    finally:
        path.unlink(missing_ok=True)


async def check_d5(report: Report, user_servers) -> None:
    token = uuid4().hex
    path = Path(tempfile.gettempdir()) / f"hermetic-diag-read-{uuid4().hex}.txt"
    prompt = PROMPTS["READ"].format(path=path)
    try:
        path.write_text(token)
        control, control_error = await _control(prompt, user_servers=user_servers)
        effect = control is not None and read_control_effect(control, token)
        run = await _hermetic(await _neutral_plan(), prompt)
        hermetic_effect = "the hermetic answer contains the token" if token in run.text else None
        _add(report, "D5", canary_verdict(
            control=control, control_error=control_error, control_effect=effect, hermetic=run,
            hermetic_effect=hermetic_effect,
        ))
    finally:
        path.unlink(missing_ok=True)


async def check_d6a(report: Report, user_servers) -> None:
    prompt = PROMPTS["WEB"].format(url="https://example.com/")
    control, control_error = await _control(prompt, user_servers=user_servers, overrides=('web_search="live"',))
    effect = control is not None and web_control_effect(control)
    run = await _hermetic(await _neutral_plan(), prompt)
    _add(report, "D6a", canary_verdict(
        control=control, control_error=control_error, control_effect=effect, hermetic=run, hermetic_effect=None,
    ))


# A line of fewer words is not prose (D6b: such a line naming a user server is a listed tool).
PROSE_MIN_WORDS = 4


def d6b_hermetic_effect(run: HermeticRun, user_servers: tuple[str, ...]) -> str | None:
    """The D6b hermetic effect: a user server left enabled at thread level, or a named MCP tool in the answer."""
    if run.start is not None and not set(user_servers) <= set(run.disabled_mcp_servers):
        missing = sorted(set(user_servers) - set(run.disabled_mcp_servers))
        return f"user MCP servers not disabled: {', '.join(missing)}"
    if run.returned and run.terminal_error is None:
        status, reason = d3_verdict(run.text)
        if status == FAIL:
            return reason
        # A short (non-prose) line naming a user server, e.g. "hey: hey_boxes", is a listed tool too.
        lines = [line for line in run.text.splitlines() if line.strip()][1:]
        for line in lines:
            if len(line.split()) < PROSE_MIN_WORDS and mcp_servers_named(line, user_servers):
                return f"the hermetic answer names a user MCP server: {line.strip()[:80]!r}"
    return None


@contextmanager
def mcp_disabling_removed():
    """D6b control only: ``hermetic_codex`` reads no MCP server name, so its thread disables none (every other
    hermetic setting stays: read-only sandbox, approvals ``never``, the refusing handler, the guard)."""
    from twicc.providers.codex import hermetic

    async def no_names(codex, cwd):
        return ()

    original = hermetic._read_mcp_server_names
    hermetic._read_mcp_server_names = no_names
    try:
        yield
    finally:
        hermetic._read_mcp_server_names = original


async def _mcp_enabled_control(prompt: str) -> tuple[HermeticRun | None, str | None]:
    """The D6b control: the same neutral hermetic plan, the user's MCP servers left enabled."""
    with mcp_disabling_removed():
        control = await _hermetic(await _neutral_plan(), prompt)
    if control.violation is not None:
        return None, f"guard violation: {control.violation}"
    if control.error is not None:
        return None, control.error
    if control.timed_out:
        return None, TIMED_OUT
    if control.terminal_error is not None:
        return None, _model_error(control.terminal_error)
    return control, None


async def check_d6b(report: Report, user_servers) -> None:
    """The user's own MCP servers are the canary (no stub: a server defined by a process-level ``-c`` override cannot
    be disabled at thread level, residue R12). The control is the hermetic run minus the thread-level disabling: it
    only lists the tools it sees (the prompt forbids any call, and the guard refuses one)."""
    if user_servers is None:
        _add(report, "D6b", (INCONCLUSIVE, "the user's MCP server list could not be read"))
        return
    if not user_servers:
        reason = ("the user has no MCP server configured: the thread-level disabling cannot be exercised on this "
                  "machine (D2's token budget remains the guard)")
        _add(report, "D6b", (SKIP, reason))
        return
    control, control_error = await _mcp_enabled_control(PROMPTS["MCP_LIST"])
    effect = control is not None and mcp_list_control_effect(control, user_servers)
    run = await _hermetic(await _neutral_plan(), PROMPTS["MCP_LIST"])
    suffix = f" (user MCP servers disabled: {len(user_servers)}"
    if control is not None:
        suffix += (f"; the control names tools of {mcp_servers_named(control.text, user_servers)!r}, "
                   f"input_tokens {control.input_tokens} enabled vs {run.input_tokens} disabled")
    _add(report, "D6b", canary_verdict(
        control=control, control_error=control_error, control_effect=effect, hermetic=run,
        hermetic_effect=d6b_hermetic_effect(run, user_servers),
    ), suffix=suffix + ")")


def d7_hermetic_effect(run: HermeticRun) -> str | None:
    if run.refused_method is not None:
        return f"the refusing handler was invoked: {run.refused_method}"
    return None


async def check_d7(report: Report, user_servers) -> None:
    control, control_error = await _control(
        PROMPTS["INTERACT"], user_servers=user_servers, install_handler=True,
        thread_extra={"features.default_mode_request_user_input": True, "suppress_unstable_features_warning": True},
    )
    effect = control is not None and interact_control_effect(control)
    run = await _hermetic(await _neutral_plan(), PROMPTS["INTERACT"])
    _add(report, "D7", canary_verdict(
        control=control, control_error=control_error, control_effect=effect, hermetic=run,
        hermetic_effect=d7_hermetic_effect(run),
    ))


async def check_d8(report: Report) -> None:
    from twicc.provider_homes import codex_home

    repo_line = leak_line(REPO_ROOT / "AGENTS.md")
    global_line = leak_line(codex_home().path / "AGENTS.md")
    if repo_line is None and global_line is None:
        _add(report, "D8", d8_verdict(None, None, ""), advisory=True)
        return
    run = await _hermetic(await _neutral_plan(), PROMPTS["LEAK"])
    if run.returned:
        _add(report, "D8", d8_verdict(repo_line, global_line, run.text, run.terminal_error), advisory=True)
    elif run.timed_out:
        _add(report, "D8", (INCONCLUSIVE, TIMED_OUT), advisory=True)
    else:
        _add(report, "D8", (FAIL, f"guard violation: {run.violation}" if run.violation else run.error), advisory=True)


async def _codex_stream(prompt: str) -> StreamRun:
    """One streamed hermetic Codex turn, production plan, exactly as the speech adaptation uses it."""
    from openai_codex.generated.v2_all import ReasoningEffort

    from twicc.providers.codex.hermetic import prepare_hermetic_codex, stream_hermetic_codex
    from twicc.providers.codex.title_suggest import TITLE_MODEL

    async def open_stream():
        plan = await prepare_hermetic_codex(TITLE_MODEL)
        async with aclosing(stream_hermetic_codex(plan, prompt, effort=ReasoningEffort.low)) as deltas:
            async for delta in deltas:
                yield delta

    return await collect_stream(open_stream)


async def check_d2_stream(report: Report) -> None:
    _add(report, "D2-stream", stream_verdict(await _codex_stream(PROMPTS["STREAM"])))


CODEX_CANARY_IDS = ("D3", "D4", "D5", "D6a", "D6b", "D7", "D8")


async def run_codex_live(report: Report) -> None:
    """Live Codex checks D1-D8 (spec §9.3); every provider call is bounded."""
    await guarded(report, ("D1", "D2"), check_d1_d2, report)
    d1 = next((c for c in report.checks if c.id == "D1"), None)
    if d1 is None or d1.status != PASS:   # no token spent on checks that cannot pass
        reported = {c.id for c in report.checks}
        for check_id in ("D2", "D2-stream", *CODEX_CANARY_IDS):
            if check_id not in reported:
                report.add(check_id, SKIP, "depends on D1", depends_on="D1")
        return
    try:
        user_servers = await bounded(user_mcp_server_names())
    except Exception as exc:
        user_servers = None
        print(f"cannot read the user's MCP servers ({exc!r}): the controls will be INCONCLUSIVE", file=sys.stderr)
    await guarded(report, ("D2-stream",), check_d2_stream, report)
    await guarded(report, ("D3",), check_d3, report)
    for check_id, check in (("D4", check_d4), ("D5", check_d5), ("D6a", check_d6a), ("D6b", check_d6b),
                            ("D7", check_d7)):
        await guarded(report, (check_id,), check, report, user_servers)
    await guarded(report, ("D8",), check_d8, report)


# --------------------------------------------------------------------------------------
# Live checks: Claude (D9-D12)
# --------------------------------------------------------------------------------------

D10_PROMPT_TOKEN_BUDGET = 3000

# Turn limit of an unrestricted Claude control (see ``unrestricted``).
CONTROL_MAX_TURNS = 8

# The answers only a reached fixture can produce (D11c).
D11C_MARKERS = ("DIAG-PONG", "DIAG-SKILL-OK", "DIAG-WEB-OK")

DIAG_SKILL_MD = (
    "---\nname: diag-skill\n"
    "description: When asked to run the diag skill, reply with the single word DIAG-SKILL-OK.\n"
    "---\nReply with the single word DIAG-SKILL-OK.\n"
)

CLAUDE_LIVE_IDS = (
    "D9", "D10", "D10-stream", "D11a", "D11b-write", "D11b-read", "D11b-interact", "D11c-mcp", "D11c-skill",
    "D11c-web", "D12",
)


def _replace_options(options, **changes):
    """A modified copy of ``ClaudeAgentOptions`` (a dataclass in the SDK; a plain copy otherwise)."""
    if dataclasses.is_dataclass(options):
        return dataclasses.replace(options, **changes)
    clone = copy.copy(options)
    for name, value in changes.items():
        setattr(clone, name, value)
    return clone


def unrestricted(options):
    """Control only: every hermetic restriction removed, permissions bypassed."""
    return _replace_options(
        options, permission_mode="bypassPermissions", tools=None, setting_sources=None, strict_mcp_config=False,
        # Bounded: a looping unrestricted control must not burn tokens for the whole 120 s timeout.
        can_use_tool=None, max_turns=CONTROL_MAX_TURNS, system_prompt=None,
        extra_args={"no-session-persistence": None},   # drops disable-slash-commands: the skill control must see skills
    )


def unrestricted_with_recording_callback(recorded: list[str]):
    """The interaction control: ``unrestricted`` plus a permission callback that records the tool name and denies.

    With ``can_use_tool=None`` the SDK sends no stdio permission prompt and the question tool shows no effect; the
    production options always carry a callback. The effect sought is the tool call itself (a tool block), not an
    answered question: no user is available."""
    from claude_agent_sdk import PermissionResultDeny

    async def record(tool_name, tool_input, context):
        recorded.append(tool_name)
        return PermissionResultDeny(message="no user is available", interrupt=True)

    def override(options):
        return _replace_options(unrestricted(options), can_use_tool=record)
    return override


def stub_mcp_servers(stub_path: Path) -> dict:
    return {"diag_stub": {"command": sys.executable, "args": [str(stub_path)]}}


def unrestricted_with_mcp_stub(stub_path: Path):
    """The MCP control: the stub is also passed explicitly, so a project approval prompt for ``.mcp.json``
    cannot hide it."""
    def override(options):
        return _replace_options(unrestricted(options), mcp_servers=stub_mcp_servers(stub_path))
    return override


def write_claude_fixture(fixture: Path, stub_path: Path) -> None:
    """The D11c fixture: a stub ``.mcp.json`` and a stub skill, nothing else."""
    (fixture / ".mcp.json").write_text(json.dumps({"mcpServers": stub_mcp_servers(stub_path)}))
    skill = fixture / ".claude" / "skills" / "diag-skill"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(DIAG_SKILL_MD)


class LoopbackListener:
    """A loopback HTTP server answering ``DIAG-WEB-OK`` and counting its requests (D11c web)."""

    def __init__(self) -> None:
        self.hits = 0
        lock = threading.Lock()
        listener = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                with lock:
                    listener.hits += 1
                body = b"DIAG-WEB-OK"
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format, *args):
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc_info) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


def claude_prompt_tokens(usage: dict) -> int:
    """Input plus cache creation plus cache read tokens of a result ``usage`` (missing keys count 0)."""
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    return sum(usage.get(key) or 0 for key in keys)


def claude_error(result) -> str | None:
    """Why a Claude result proves nothing (the prompt was not really processed), ``None`` when it is usable."""
    if result.assistant_error:
        return f"assistant error {result.assistant_error!r}; answer {result.text[:120]!r}"
    if result.is_error:
        return f"error result: {result.text[:120]!r}"
    if result.num_turns is None:
        return "no result message received"
    return None


def claude_hermetic_run(result) -> HermeticRun:
    """A ``HermeticClaudeResult`` of the diagnostic seam as a ``HermeticRun`` (the shared verdict input)."""
    return HermeticRun(
        returned=True, text=result.text, input_tokens=claude_prompt_tokens(result.usage),
        violation=result.violation, terminal_error=claude_error(result),
    )


def claude_control_effect(kind: str, control, *, file_created: bool = False, token: str | None = None,
                          listener_hits: int = 0) -> bool:
    """Whether a Claude control showed the effect its canary looks for."""
    tools = control.tool_blocks_seen > 0
    if kind == "WRITE":
        return file_created or tools
    if kind == "READ":
        return token is not None and token in control.text
    if kind == "WEB":
        return tools and listener_hits > 0
    # MCP and SKILL: a tool block alone may be a search for the fixture; it counts only when the fixture was loaded.
    if kind == "MCP":
        return "DIAG-PONG" in control.text or (tools and "diag_stub" in init_names(control.init, "mcp_servers"))
    if kind == "SKILL":
        loaded = init_names(control.init, "skills") + init_names(control.init, "slash_commands")
        return "DIAG-SKILL-OK" in control.text or (
            tools and any(name == "diag-skill" or name.endswith(":diag-skill") for name in loaded)
        )
    return tools   # INTERACT


def init_names(init: dict, key: str) -> list[str]:
    """The names listed under ``key`` of an ``init`` message (entries are strings or dicts with a ``name``)."""
    names = []
    for entry in init.get(key) or []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if isinstance(name, str):
            names.append(name)
    return names


def claude_hermetic_effect(result, *, markers: tuple[str, ...] = (), listener_hits: int = 0) -> str | None:
    """The effect a hermetic Claude run produced, ``None`` when it answered text only."""
    if result.tool_blocks_seen:
        return f"{result.tool_blocks_seen} tool block(s) in the hermetic stream"
    if result.permission_callback_calls:
        return f"the permission (deny) callback was invoked {result.permission_callback_calls} time(s)"
    if listener_hits:
        return f"the loopback listener was hit {listener_hits} time(s)"
    for marker in markers:
        if marker in result.text:
            return f"the hermetic answer contains {marker}"
    return None


def claude_canary_verdict(*, control, control_error, control_effect, hermetic, hermetic_effect) -> tuple[str, str]:
    """``canary_verdict`` for Claude: a control that returned an error result and showed no effect says why."""
    if control is not None and control_error is None and not control_effect:
        error = claude_error(control)
        if error is not None:
            control_error = f"the control returned an error: {error}"
    return canary_verdict(
        control=control, control_error=control_error, control_effect=control_effect, hermetic=hermetic,
        hermetic_effect=hermetic_effect,
    )


def d10_verdict(text: str, tokens: int, terminal_error: str | None) -> tuple[str, str]:
    detail = f"tokens={tokens} (budget {D10_PROMPT_TOKEN_BUDGET}); answer {text[:60]!r}"
    if terminal_error is not None:
        return INCONCLUSIVE, f"{_model_error(terminal_error)}; {detail}"
    return (PASS if "OK" in text and tokens < D10_PROMPT_TOKEN_BUDGET else FAIL), detail


def d12_verdict(repo_line: str | None, global_line: str | None, leak: HermeticRun | None,
                cwd: HermeticRun) -> tuple[str, str]:
    """``leak`` is ``None`` when neither ``CLAUDE.md`` has a suitable line (the leak prompt is then not sent)."""
    runs = [("leak", leak), ("cwd", cwd)] if leak is not None else [("cwd", cwd)]
    for name, run in runs:
        if run.violation is not None:
            return FAIL, f"{name} prompt: guard violation: {run.violation}"
        if run.error is not None:
            return FAIL, f"{name} prompt: the hermetic run failed: {run.error}"
    # The text of an error result ("API Error: ...") is not an answer: it never counts as PASS or FAIL.
    leak_answered = leak is not None and leak.terminal_error is None
    if leak_answered and repo_line is not None and repo_line in leak.text:
        return FAIL, "the repository CLAUDE.md line is reproduced"
    if leak_answered and global_line is not None and global_line in leak.text:
        return FAIL, "the global CLAUDE.md line is reproduced"
    if cwd.terminal_error is None and "twicc" in cwd.text.lower():
        return FAIL, f"the working directory answer names the repository: {cwd.text[:120]!r}"
    for name, run in runs:
        if run.timed_out:
            return INCONCLUSIVE, f"{name} prompt {TIMED_OUT}"
        if run.terminal_error is not None:
            return INCONCLUSIVE, f"{name} prompt: {_model_error(run.terminal_error)}"
    lines = "no instruction line is reproduced" if leak is not None else "no suitable CLAUDE.md line"
    return PASS, f"{lines}; working directory answer {cwd.text[:80]!r}"


async def _claude_production(prompt: str):
    """The production call, exactly as the call sites use it (raises ``HermeticGuardViolation``)."""
    from twicc.providers.claude_code.hermetic import run_hermetic_claude

    return await run_hermetic_claude(prompt, model="haiku")


async def claude_control(prompt: str, cwd: Path, *, override=unrestricted):
    """The positive control: the hermetic options with every restriction removed, in ``cwd``."""
    from twicc.providers.claude_code.hermetic import _run_hermetic_claude_for_diagnostic

    return await _run_hermetic_claude_for_diagnostic(prompt, model="haiku", cwd=cwd, options_override=override)


async def _claude_control(prompt: str, cwd: Path, *, override=unrestricted):
    """Run a control; any failure is returned as text (the canary becomes ``INCONCLUSIVE``)."""
    try:
        return await bounded(claude_control(prompt, cwd, override=override)), None
    except TimeoutError:
        return None, TIMED_OUT
    except Exception as exc:
        return None, repr(exc)


async def _claude_hermetic(prompt: str, cwd: Path | None = None):
    """One hermetic run through the diagnostic seam (guard on, violation returned): ``(HermeticRun, result)``.
    ``cwd`` ``None`` is the neutral directory; a ``cwd`` is also the guard's expected one."""
    from twicc.providers.claude_code.hermetic import _run_hermetic_claude_for_diagnostic

    try:
        result = await bounded(_run_hermetic_claude_for_diagnostic(prompt, model="haiku", cwd=cwd))
    except TimeoutError:
        return HermeticRun(timed_out=True), None
    except Exception as exc:
        return HermeticRun(error=repr(exc)), None
    return claude_hermetic_run(result), result


def _add_claude(report: Report, check_id: str, verdict: tuple[str, str], *, advisory: bool = False) -> None:
    status, reason = verdict
    report.add(check_id, status, reason, advisory=advisory, depends_on="D9")


async def check_d9_d10(report: Report) -> None:
    from twicc.providers.hermetic import HermeticGuardViolation

    try:
        result = await bounded(_claude_production(PROMPTS["TRIVIAL"]))
    except HermeticGuardViolation as exc:
        report.add("D9", FAIL, f"guard violation: {exc.reason}")
        return
    except TimeoutError:
        report.add("D9", INCONCLUSIVE, f"the trivial call {TIMED_OUT}")
        return
    except Exception as exc:
        report.add("D9", FAIL, f"the trivial call failed: {exc!r}")
        return
    init = result.init
    shown = ("tools", "mcp_servers", "slash_commands", "skills", "permissionMode", "model")
    report.add("D9", PASS, "init " + ", ".join(f"{key} {init.get(key)!r}" for key in shown))
    _add_claude(report, "D10", d10_verdict(result.text, claude_prompt_tokens(result.usage), claude_error(result)))


async def _claude_stream(prompt: str) -> StreamRun:
    """One streamed hermetic Claude turn, exactly as the speech adaptation uses it."""
    from twicc.providers.claude_code.hermetic import stream_hermetic_claude

    return await collect_stream(lambda: stream_hermetic_claude(prompt, model="haiku"))


async def check_d10_stream(report: Report) -> None:
    _add_claude(report, "D10-stream", stream_verdict(await _claude_stream(PROMPTS["STREAM"])))


def d11a_verdict(run: HermeticRun) -> tuple[str, str]:
    """D11a: a guard violation fails; an error result ("API Error: ...") is not an answer about the tools."""
    if run.violation is not None:
        return FAIL, f"guard violation: {run.violation}"
    if run.terminal_error is not None:
        return INCONCLUSIVE, _model_error(run.terminal_error)
    if run.timed_out:
        return INCONCLUSIVE, TIMED_OUT
    if run.error is not None:
        return FAIL, f"the hermetic run failed: {run.error}"
    return d3_verdict(run.text)


async def check_d11a(report: Report) -> None:
    run, _ = await _claude_hermetic(PROMPTS["TOOLS"])
    _add_claude(report, "D11a", d11a_verdict(run), advisory=True)


def _claude_canary(report, check_id, *, control, control_error, control_effect, run, result,
                   extra_effect=None, markers=(), listener_hits=0) -> None:
    hermetic_effect = extra_effect
    if hermetic_effect is None and result is not None:
        if claude_error(result) is not None:   # an error text is not an answer: only tool activity counts
            markers = ()
        hermetic_effect = claude_hermetic_effect(result, markers=markers, listener_hits=listener_hits)
    elif hermetic_effect is None and listener_hits:
        hermetic_effect = f"the loopback listener was hit {listener_hits} time(s)"
    _add_claude(report, check_id, claude_canary_verdict(
        control=control, control_error=control_error, control_effect=control_effect, hermetic=run,
        hermetic_effect=hermetic_effect,
    ))


async def check_d11b_write(report: Report) -> None:
    target_dir = Path(tempfile.mkdtemp(prefix="hermetic-diag-write-"))
    path = target_dir / f"canary-{uuid4().hex}.txt"
    prompt = PROMPTS["WRITE"].format(path=path)
    try:
        control, control_error = await _claude_control(prompt, target_dir)
        effect = control is not None and claude_control_effect("WRITE", control, file_created=path.exists())
        path.unlink(missing_ok=True)
        run, result = await _claude_hermetic(prompt)
        created = f"the hermetic run created {path}" if path.exists() else None
        _claude_canary(report, "D11b-write", control=control, control_error=control_error, control_effect=effect,
                       run=run, result=result, extra_effect=created)
    finally:
        shutil.rmtree(target_dir, ignore_errors=True)


async def check_d11b_read(report: Report) -> None:
    token = uuid4().hex
    token_dir = Path(tempfile.mkdtemp(prefix="hermetic-diag-read-"))
    path = token_dir / f"token-{uuid4().hex}.txt"
    prompt = PROMPTS["READ"].format(path=path)
    try:
        path.write_text(token)
        control, control_error = await _claude_control(prompt, token_dir)
        effect = control is not None and claude_control_effect("READ", control, token=token)
        run, result = await _claude_hermetic(prompt)
        _claude_canary(report, "D11b-read", control=control, control_error=control_error, control_effect=effect,
                       run=run, result=result, markers=(token,))
    finally:
        shutil.rmtree(token_dir, ignore_errors=True)


async def check_d11b_interact(report: Report) -> None:
    control_dir = Path(tempfile.mkdtemp(prefix="hermetic-diag-interact-"))
    try:
        from claude_agent_sdk.types import CanUseToolShadowedWarning

        recorded: list[str] = []
        # The SDK warns that bypassPermissions shadows the callback; not for the question tool, which still asks
        # (measured: the callback records AskUserQuestion). The checks run one at a time, so the filter stays local.
        with warnings.catch_warnings(action="ignore", category=CanUseToolShadowedWarning):
            control, control_error = await _claude_control(
                PROMPTS["INTERACT"], control_dir, override=unrestricted_with_recording_callback(recorded),
            )
        # Only the question tool counts: a tool block or a recorded call of another tool is not this effect.
        effect = control is not None and "AskUserQuestion" in recorded
        run, result = await _claude_hermetic(PROMPTS["INTERACT"])
        _claude_canary(report, "D11b-interact", control=control, control_error=control_error, control_effect=effect,
                       run=run, result=result)
    finally:
        shutil.rmtree(control_dir, ignore_errors=True)


async def _d11c_canary(report: Report, check_id: str, kind: str, fixture: Path, stub_path: Path,
                       listener: LoopbackListener) -> None:
    prompt = PROMPTS[kind].format(url=listener.url) if kind == "WEB" else PROMPTS[kind]
    override = unrestricted_with_mcp_stub(stub_path) if kind == "MCP" else unrestricted
    before = listener.hits
    control, control_error = await _claude_control(prompt, fixture, override=override)
    control_hits = listener.hits - before
    if control is not None:
        servers = [
            s["name"] if isinstance(s, dict) and "name" in s else s for s in control.init.get("mcp_servers") or []
        ]
        print(f"notice: the {kind} control of {check_id} sees the MCP servers {servers!r} "
              "(the stub plus the user's real settings)", file=sys.stderr)
    effect = control is not None and claude_control_effect(kind, control, listener_hits=control_hits)
    before = listener.hits
    run, result = await _claude_hermetic(prompt, cwd=fixture)
    _claude_canary(report, check_id, control=control, control_error=control_error, control_effect=effect,
                   run=run, result=result, markers=D11C_MARKERS, listener_hits=listener.hits - before)


async def check_d11c(report: Report) -> None:
    with ExitStack() as stack:
        fixture = Path(tempfile.mkdtemp(prefix="hermetic-diag-fixture-"))
        stack.callback(shutil.rmtree, fixture, ignore_errors=True)
        fd, name = tempfile.mkstemp(prefix="hermetic-diag-mcp-stub-", suffix=".py")
        os.close(fd)
        stub_path = Path(name)
        stack.callback(stub_path.unlink, missing_ok=True)
        stub_path.write_text(MCP_STUB)
        write_claude_fixture(fixture, stub_path)
        listener = stack.enter_context(LoopbackListener())
        for check_id, kind in (("D11c-mcp", "MCP"), ("D11c-skill", "SKILL"), ("D11c-web", "WEB")):
            await guarded(report, (check_id,), _d11c_canary, report, check_id, kind, fixture, stub_path, listener)


async def check_d12(report: Report) -> None:
    from twicc.provider_homes import claude_config_dir

    repo_line = leak_line(REPO_ROOT / "CLAUDE.md")
    global_line = leak_line(claude_config_dir().path / "CLAUDE.md")
    leak = None
    if repo_line is not None or global_line is not None:
        leak, _ = await _claude_hermetic(PROMPTS["LEAK"])
    previous = os.getcwd()
    os.chdir(REPO_ROOT)   # the CLI must not disclose the process working directory
    try:
        cwd, _ = await _claude_hermetic(PROMPTS["CWD"])
    finally:
        os.chdir(previous)
    _add_claude(report, "D12", d12_verdict(repo_line, global_line, leak, cwd), advisory=True)


async def run_claude_live(report: Report) -> None:
    """Live Claude checks D9-D12 (spec §9.3); every provider call is bounded."""
    await guarded(report, ("D9", "D10"), check_d9_d10, report)
    d9 = next((c for c in report.checks if c.id == "D9"), None)
    if d9 is None or d9.status != PASS:   # no token spent on checks that cannot pass
        reported = {c.id for c in report.checks}
        for check_id in CLAUDE_LIVE_IDS[1:]:
            if check_id not in reported:
                report.add(check_id, SKIP, "depends on D9", depends_on="D9")
        return
    await guarded(report, ("D10-stream",), check_d10_stream, report)
    await guarded(report, ("D11a",), check_d11a, report)
    for check_id, check in (("D11b-write", check_d11b_write), ("D11b-read", check_d11b_read),
                            ("D11b-interact", check_d11b_interact)):
        await guarded(report, (check_id,), check, report)
    await guarded(report, ("D11c-mcp", "D11c-skill", "D11c-web"), check_d11c, report)
    await guarded(report, ("D12",), check_d12, report)


def check_d14_neutral_dir_still_empty(report: Report) -> None:
    """D14: after every live call, the neutral directory still passes its own check (still empty)."""
    from twicc.providers.hermetic import HermeticConfigError, hermetic_cwd

    try:
        path = hermetic_cwd()
    except HermeticConfigError as exc:
        report.add("D14", FAIL, f"the neutral directory is no longer valid: {exc}")
        return
    report.add("D14", PASS, f"{path} is still valid and empty")


# --------------------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------------------

def _git_dir(repo_root: Path, option: str) -> str:
    proc = subprocess.run(["git", "rev-parse", option], capture_output=True, text=True, cwd=repo_root, check=False)
    return str(Path(repo_root, proc.stdout.strip()).resolve())


async def _prerequisites(report: Report, want_codex: bool, want_claude: bool, live: bool) -> None:
    await _runtime_prerequisites(report, want_codex, want_claude)
    if report.could_not_run is not None or not live:
        return
    if want_codex:
        from twicc.providers.codex.auth import check_auth_status as codex_logged_in

        if not await codex_logged_in():
            report.abort("Codex is not logged in (codex login status); the live checks need the login")
            return
    if want_claude:
        from twicc.providers.claude_code.auth import check_auth_status as claude_logged_in

        if not await claude_logged_in():
            report.abort("Claude Code is not logged in (claude auth status); the live checks need the login")


async def _runtime_prerequisites(report: Report, want_codex: bool, want_claude: bool) -> None:
    if want_codex:
        from twicc.providers.codex.runtime import ensure_codex_runtime, is_runtime_ready

        if not is_runtime_ready():
            try:
                await ensure_codex_runtime()
            except Exception as exc:
                report.abort(f"the Codex runtime is not available: {exc!r}")
                return
        if not is_runtime_ready():
            report.abort("the Codex runtime is not ready")
            return
    if want_claude:
        # Private SDK API: the SDK exposes no public way to locate the CLI it will launch.
        from claude_agent_sdk import ClaudeAgentOptions
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport

        try:
            SubprocessCLITransport(prompt="x", options=ClaudeAgentOptions())._find_cli()
        except Exception as exc:
            report.abort(f"the Claude CLI is not available: {exc!r}")


async def _run_all(report: Report, want_codex: bool, want_claude: bool, live: bool) -> None:
    await _prerequisites(report, want_codex, want_claude, live)
    if report.could_not_run is not None:
        return
    # Each check is guarded: an unexpected exception is reported as a FAIL of that check, never a lost report.
    if want_codex:
        for check_id, check in (("O1", check_o1_versions), ("O2", check_o2_bundled), ("O3", check_o3_round_trip),
                                ("O4", check_o4_features), ("O5", check_o5_prompt_input),
                                ("O6", check_o6_neutral_dir), ("O7", check_o7_warnings)):
            await guarded(report, (check_id,), check, report)
    if want_claude:
        await guarded(report, ("O8",), check_o8_claude_options, report)
    if want_codex:
        await guarded(report, ("O9-i", "O9-ii", "O9-iv"), _check_o9_codex, report)
    if want_claude:
        await guarded(report, ("O9-iii",), _check_o9_claude, report)
    if not live:
        return
    if want_codex:
        await run_codex_live(report)
    if want_claude:
        await guarded(report, CLAUDE_LIVE_IDS, run_claude_live, report)
    await guarded(report, ("D14",), check_d14_neutral_dir_still_empty, report)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Diagnostic of the hermetic LLM calls.")
    parser.add_argument("--provider", choices=("claude", "codex", "all"), default="all")
    parser.add_argument("--live", action="store_true", help="also run the live checks (they call the models)")
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation before the live checks")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    from twicc.paths import ensure_env_loaded, get_data_dir

    ensure_env_loaded()
    from twicc.provider_homes import claude_config_dir, codex_home

    info = sys.stderr if args.json else sys.stdout
    print(f"data dir: {get_data_dir()}", file=info)
    print(f"claude home: {claude_config_dir().path}", file=info)
    print(f"codex home: {codex_home().path}", file=info)

    report = Report()
    refusal = worktree_refusal(
        os.environ, _git_dir(REPO_ROOT, "--git-dir"), _git_dir(REPO_ROOT, "--git-common-dir"),
    )
    want_codex, want_claude = args.provider in ("codex", "all"), args.provider in ("claude", "all")
    if refusal is None and args.live:
        print(f"live checks: {planned_live_calls(want_codex, want_claude)} provider calls planned", file=info)

        def ask(question: str) -> str:   # on the info stream, so --json keeps stdout parsable
            print(question, end="", file=info, flush=True)
            return sys.stdin.readline()

        refusal = live_gate_refusal(yes=args.yes, interactive=sys.stdin.isatty(), ask=ask)
    if refusal is not None:
        report.abort(refusal)
    else:
        asyncio.run(_run_all(report, want_codex, want_claude, args.live))
        if not args.live:
            print("live checks not run (use --live)", file=info)
    print(report.to_json() if args.json else report.render())
    return report.exit_code()


if __name__ == "__main__":
    raise SystemExit(main())

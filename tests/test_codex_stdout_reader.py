"""``TwiccCodexClient._read_message`` reads exactly what the SDK's reader reads.

TwiCC replaces the vendored ``CodexClient._read_message`` (text ``readline`` +
stdlib ``json.loads``) with a binary ``readline`` + ``orjson.loads``, and falls
back to the stdlib parser when orjson refuses a line. The vendored SDK stays
identical to upstream, so these tests pin the override to its parent:

- Parity: the parent and the override read the same bytes from a REAL
  ``codex app-server``-like child process, started by the SDK's own
  ``CodexClient.start`` (same ``Popen`` arguments), and must return the same
  messages and raise the same errors, with the same texts.
- Wiring: every TwiCC client reads through the override, and the approval
  handler slot that ``CodexAgent`` patches is the one the reader thread calls.
- Drift: a change upstream in the parent method, in the async client's
  constructor, or in who reads the process stdout fails a test here, so the
  session that updates the Codex SDK re-checks the override
  (``docs/codex-vendoring.md``, update step 5).
"""

from __future__ import annotations

import ast
import hashlib
import inspect
import io
import sys
import textwrap
import threading
from pathlib import Path
from types import SimpleNamespace

import orjson
import pytest
from openai_codex import CodexConfig
from openai_codex.async_client import AsyncCodexClient
from openai_codex.client import CodexClient
from openai_codex.errors import CodexError

from tests.kept_source_scans import KeptScans
from twicc.providers.codex.sdk_wrappers import TwiccAsyncCodex, TwiccAsyncCodexClient, TwiccCodexClient


STEP_TIMEOUT = 10.0

# The child plays ``codex app-server``: it writes its stderr text (then closes
# fd 2, so the SDK's drain thread ends before any stdout read), then the stdout
# bytes, then exits. With a reply file, it first waits for one stdin line (the
# answer to a server request) and saves it there.
CHILD = """
import os, sys
stdout_path, stderr_text, reply_path = sys.argv[1], sys.argv[2], sys.argv[3]
sys.stderr.write(stderr_text)
sys.stderr.flush()
os.close(2)
with open(stdout_path, "rb") as source:
    os.write(1, source.read())
if reply_path:
    with open(reply_path, "w", encoding="utf-8") as sink:
        sink.write(sys.stdin.readline())
"""


def _config(tmp_path: Path, stdout: bytes, stderr: str = "", reply_path: Path | None = None) -> CodexConfig:
    source = tmp_path / f"stdout-{len(list(tmp_path.iterdir()))}.bin"
    source.write_bytes(stdout)
    return CodexConfig(
        launch_args_override=(sys.executable, "-I", "-c", CHILD, str(source), stderr, str(reply_path or "")),
    )


def _outcome_of_one_read(client: CodexClient) -> tuple:
    """What one ``_read_message`` call gives: the message (as ``repr``) or the error and its cause."""
    try:
        return ("message", repr(client._read_message()))
    except CodexError as exc:   # TransportClosedError included
        cause = exc.__cause__
        return (type(exc).__name__, str(exc), type(cause).__name__ if cause is not None else None)
    except UnicodeDecodeError as exc:
        return ("UnicodeDecodeError", exc.encoding, exc.reason)


def read_all(client_class: type[CodexClient], tmp_path: Path, stdout: bytes, stderr: str = "") -> list[tuple]:
    """Every outcome of ``client_class._read_message`` on ``stdout``, up to the end of the stream."""
    client = client_class(config=_config(tmp_path, stdout, stderr))
    # The test reads by hand: no SDK reader thread may consume the stdout.
    client._start_reader_thread = lambda: None
    client.start()
    try:
        # The child exits before anything is read: keep each case under the pipe buffer (~64 KiB),
        # or read before waiting.
        client._proc.wait(timeout=STEP_TIMEOUT)
        client._stderr_thread.join(timeout=STEP_TIMEOUT)
        outcomes = []
        for _ in range(100):
            outcomes.append(_outcome_of_one_read(client))
            if outcomes[-1][0] in ("TransportClosedError", "UnicodeDecodeError"):
                break
        return outcomes
    finally:
        client.close()


def assert_same_as_parent(tmp_path: Path, stdout: bytes, stderr: str = "") -> list[tuple]:
    parent = read_all(CodexClient, tmp_path, stdout, stderr)
    override = read_all(TwiccCodexClient, tmp_path, stdout, stderr)
    assert override == parent
    return override


# ---------------------------------------------------------------------------
# Parity with the parent
# ---------------------------------------------------------------------------


def test_valid_lines_give_the_parent_messages(tmp_path: Path) -> None:
    lines = [
        {"method": "item/agentMessage/delta", "params": {"delta": "héllo ☃ 😀", "itemId": "i", "turnId": "t"}},
        {"id": 3, "result": {"turn": {"id": "t", "items": [], "status": "inProgress"}}},
        {"id": 4, "method": "item/commandExecution/requestApproval", "params": {"command": "ls"}},
        {"big": 18446744073709551615, "neg": -9223372036854775808, "float": 1.5e300, "zero": -0.0, "e": 1e2},
        {"escapes": "tab\t nl\n quote\" nul\u0000", "dup": 1},
    ]
    raw = b"".join(orjson.dumps(line) + b"\n" for line in lines)
    # Escaped non-ASCII, a valid surrogate pair, a duplicate key (last wins), CRLF and a line with
    # no final newline before end-of-file.
    raw += b'{"ascii": "\\u00e9\\ud83d\\ude00", "dup": 1, "dup": 2}\r\n{"last": true}'
    outcomes = assert_same_as_parent(tmp_path, raw, stderr="boot line\n")
    assert [kind for kind, *_ in outcomes] == ["message"] * 7 + ["TransportClosedError"]


def test_lines_orjson_refuses_fall_back_to_the_parent_result(tmp_path: Path) -> None:
    deep = b'{"deep": ' + b"[" * 1100 + b"]" * 1100 + b"}"
    raw = b"\n".join([
        b'{"nan": NaN, "inf": Infinity, "minus": -Infinity}',
        b'{"lone": "\\ud800", "other": "\\udc00"}',
        deep,
        b'{"after": "fallbacks"}',
    ]) + b"\n"
    for line in raw.splitlines():
        if line != b'{"after": "fallbacks"}':
            with pytest.raises(orjson.JSONDecodeError):
                orjson.loads(line)
    outcomes = assert_same_as_parent(tmp_path, raw)
    assert [kind for kind, *_ in outcomes] == ["message"] * 4 + ["TransportClosedError"]
    assert "nan" in outcomes[0][1] and "'\\ud800'" in outcomes[1][1]


def test_invalid_json_raises_the_parent_error(tmp_path: Path) -> None:
    raw = b'{"method": "a"\n\nnot json at all \xc3\xa9\n{"ok": 1}\n{"trailing": 1} x\n'
    outcomes = assert_same_as_parent(tmp_path, raw)
    assert outcomes == [
        ("CodexError", "Invalid JSON-RPC line: '{\"method\": \"a\"\\n'", "JSONDecodeError"),
        ("CodexError", "Invalid JSON-RPC line: '\\n'", "JSONDecodeError"),
        ("CodexError", "Invalid JSON-RPC line: 'not json at all é\\n'", "JSONDecodeError"),
        ("message", "{'ok': 1}"),
        ("CodexError", "Invalid JSON-RPC line: '{\"trailing\": 1} x\\n'", "JSONDecodeError"),
        ("TransportClosedError", "Codex process closed stdout. stderr_tail=", None),
    ]


def test_json_that_is_not_an_object_raises_the_parent_error(tmp_path: Path) -> None:
    raw = b'[1, 2]\nnull\n"text"\n42\n1.5\ntrue\n[{"a": NaN}]\n'
    outcomes = assert_same_as_parent(tmp_path, raw)
    assert [(kind, text) for kind, text, *_ in outcomes[:-1]] == [
        ("CodexError", "Invalid JSON-RPC payload: [1, 2]"),
        ("CodexError", "Invalid JSON-RPC payload: None"),
        ("CodexError", "Invalid JSON-RPC payload: 'text'"),
        ("CodexError", "Invalid JSON-RPC payload: 42"),
        ("CodexError", "Invalid JSON-RPC payload: 1.5"),
        ("CodexError", "Invalid JSON-RPC payload: True"),
        ("CodexError", "Invalid JSON-RPC payload: [{'a': nan}]"),
    ]


def test_end_of_stream_raises_the_parent_error_with_the_stderr_tail(tmp_path: Path) -> None:
    stderr = "".join(f"stderr line {index} é\n" for index in range(450))   # more than the SDK keeps
    outcomes = assert_same_as_parent(tmp_path, b"", stderr=stderr)
    assert len(outcomes) == 1
    kind, text, cause = outcomes[0]
    assert (kind, cause) == ("TransportClosedError", None)
    assert text.startswith("Codex process closed stdout. stderr_tail=stderr line 410 é\n")


def test_reading_without_a_process_raises_the_parent_error() -> None:
    assert _outcome_of_one_read(TwiccCodexClient()) == _outcome_of_one_read(CodexClient()) == (
        "TransportClosedError", "Codex process is not running", None)


class _TextWrapperThatMustNotBeRead:
    """A stdout whose text side fails the test if read: only its binary ``buffer`` may be."""

    def __init__(self, data: bytes) -> None:
        self.buffer = io.BytesIO(data)

    def readline(self, *args):
        raise AssertionError("the text wrapper of stdout was read")

    read = __iter__ = __next__ = readline


def test_override_reads_the_binary_buffer_and_parses_with_orjson(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed: list[object] = []
    real_loads = orjson.loads

    def spy_loads(data):
        parsed.append(data)
        return real_loads(data)

    monkeypatch.setattr(orjson, "loads", spy_loads)
    client = TwiccCodexClient()
    client._proc = SimpleNamespace(stdout=_TextWrapperThatMustNotBeRead(b'{"id": 1, "result": {}}\n'))
    assert client._read_message() == {"id": 1, "result": {}}
    assert parsed == [b'{"id": 1, "result": {}}\n']


def test_invalid_utf8_raises_the_parent_error_type(tmp_path: Path) -> None:
    # The app-server writes Rust strings: always valid UTF-8. Both readers raise the same error type;
    # the position in its message may differ (the parent decodes whole pipe chunks, not lines).
    parent = read_all(CodexClient, tmp_path, b'{"bad": "\xff"}\n')
    override = read_all(TwiccCodexClient, tmp_path, b'{"bad": "\xff"}\n')
    assert parent == override == [("UnicodeDecodeError", "utf-8", "invalid start byte")]


# ---------------------------------------------------------------------------
# Every TwiCC client reads through the override
# ---------------------------------------------------------------------------


def test_twicc_async_clients_wrap_the_override_with_the_caller_config() -> None:
    config = CodexConfig(codex_bin="/nonexistent/codex")
    client = TwiccAsyncCodexClient(config=config)
    assert type(client._sync) is TwiccCodexClient
    assert client._sync.config is config
    assert type(TwiccAsyncCodexClient()._sync) is TwiccCodexClient

    codex = TwiccAsyncCodex(config=config)
    assert type(codex._client._sync) is TwiccCodexClient
    assert codex._client._sync.config is config
    # The SDK default handler that ``CodexAgent`` saves before patching its own: bound to the client
    # that really reads the stream.
    assert codex._client._sync._approval_handler.__self__ is codex._client._sync


def test_reader_thread_reads_through_the_override_and_calls_the_patched_approval_handler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    reads: list[int] = []
    real_read = TwiccCodexClient._read_message

    def counting_read(self: TwiccCodexClient) -> dict:
        reads.append(1)
        return real_read(self)

    monkeypatch.setattr(TwiccCodexClient, "_read_message", counting_read)

    request = {"id": 7, "method": "item/commandExecution/requestApproval",
               "params": {"threadId": "t", "turnId": "u", "itemId": "i", "command": "ls"}}
    reply_path = tmp_path / "reply.json"
    codex = TwiccAsyncCodex(config=_config(tmp_path, orjson.dumps(request) + b"\n", reply_path=reply_path))
    calls: list[tuple[str, dict | None]] = []
    called = threading.Event()

    def handler(method: str, params: dict | None) -> dict:
        calls.append((method, params))
        called.set()
        return {"decision": "decline"}

    sync = codex._client._sync
    sync._approval_handler = handler   # what ``CodexAgent.__init__`` does
    sync.start()                       # the SDK's real start: process, drain and reader threads
    try:
        assert called.wait(STEP_TIMEOUT)
        sync._proc.wait(timeout=STEP_TIMEOUT)
        sync._reader_thread.join(timeout=STEP_TIMEOUT)
        assert not sync._reader_thread.is_alive()   # it met end-of-file
    finally:
        sync.close()
    assert calls == [(request["method"], request["params"])]
    assert orjson.loads(reply_path.read_bytes()) == {"id": 7, "result": {"decision": "decline"}}
    assert len(reads) == 2   # the request, then end-of-file


# ---------------------------------------------------------------------------
# Upstream drift
# ---------------------------------------------------------------------------

# sha256 of the dedented source of the SDK code the override relies on (vendored ``rust-v0.173.0``).
# A mismatch means upstream changed it. Port the change into ``TwiccCodexClient`` (or into
# ``TwiccAsyncCodexClient.__init__``), run this file, then update the pin.
PINNED_SDK_SOURCES = {
    # The override mirrors its body (closed-stdout error, invalid-JSON error, dict check).
    "CodexClient._read_message": "cd0c446b3a1e2f1080355defdbbaf73a3f024725fac51b56d91bdaf24049c546",
    # ``TwiccAsyncCodexClient.__init__`` replaces the ``_sync`` it builds and nothing else.
    "AsyncCodexClient.__init__": "7ee3373b6360c1f163dbc92be48b46195300dbe429502c56a4500c0153769947",
}


def _source_sha256(function) -> str:
    return hashlib.sha256(textwrap.dedent(inspect.getsource(function)).encode()).hexdigest()


def test_sdk_code_the_override_mirrors_is_unchanged() -> None:
    current = {
        "CodexClient._read_message": _source_sha256(CodexClient._read_message),
        "AsyncCodexClient.__init__": _source_sha256(AsyncCodexClient.__init__),
    }
    assert current == PINNED_SDK_SOURCES, (
        "The Codex SDK changed code that TwiccCodexClient / TwiccAsyncCodexClient mirror "
        "(src/twicc/providers/codex/sdk_wrappers.py). Port the change, then update PINNED_SDK_SOURCES. "
        "See docs/codex-vendoring.md, update step 5."
    )


def test_only_read_message_reads_the_process_stdout() -> None:
    """The binary ``readline`` is safe only if nothing ever reads the text wrapper of stdout.

    ``Popen(text=True)`` wraps stdout in a ``TextIOWrapper``. It pulls bytes from its
    ``.buffer`` only when something reads it. If any SDK code read it, decoded text could
    stay in the wrapper and the binary reader would skip it.
    """
    import openai_codex

    def stdout_readers(source):
        """The names of the functions that read a ``stdout`` attribute."""
        names = set()
        for function in ast.walk(ast.parse(source)):
            if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr == "stdout":
                    names.add(function.name)
        return sorted(names)

    # The generated protocol module is half a megabyte of source. The readers of a module change only
    # with its source or with this module.
    scans = KeptScans("codex-sdk-stdout-readers", Path(__file__))
    readers = set()
    for path in sorted(Path(openai_codex.__file__).parent.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        for name in scans.result(source, stdout_readers):
            readers.add(f"{path.relative_to(Path(openai_codex.__file__).parent)}:{name}")
    scans.keep()
    # ``_start_reader_thread`` only checks ``stdout is None``.
    assert readers == {"client.py:_start_reader_thread", "client.py:_read_message"}, (
        "A new reader of the Codex process stdout appeared in the vendored SDK: TwiccCodexClient reads "
        "the binary buffer under Popen's text wrapper, which is safe only while nothing reads the text side. "
        "Re-check TwiccCodexClient (src/twicc/providers/codex/sdk_wrappers.py), see docs/codex-vendoring.md step 5."
    )

"""One loopback model request per gate, with real provider tool calls."""

import asyncio
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from uuid import uuid4

import orjson
import pytest


from twicc.core.services.session_move_targets import MoveTarget
from twicc.paths import project_id_for_move


def target_for(root, provider, session_id="saved"):
    src, dst = str(root / "source"), str(root / "destination")
    return MoveTarget(session_id, provider, project_id_for_move(provider, src), src,
                      project_id_for_move(provider, dst), dst)


class ModelCall:
    def __init__(self, body):
        self.body = body
        self.id = uuid4().hex
        self.tool = False
        self.released = threading.Event()

    def reply(self, *, pwd=False):
        self.tool = pwd
        self.released.set()

    def claude_response(self):
        stop = "tool_use" if self.tool else "end_turn"
        if self.tool:
            block = {"type": "tool_use", "id": self.id, "name": "Bash", "input": {}}
            delta = {"type": "input_json_delta", "partial_json": '{"command":"/bin/pwd"}'}
        else:
            block = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": "OK"}
        message = {
            "id": "msg_" + self.id,
            "type": "message",
            "role": "assistant",
            "model": self.body["model"],
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 1},
        }
        events = [
            {"type": "message_start", "message": message},
            {"type": "content_block_start", "index": 0, "content_block": block},
            {"type": "content_block_delta", "index": 0, "delta": delta},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ]
        return b"".join(b"event: " + e["type"].encode() + b"\ndata: " + orjson.dumps(e) + b"\n\n" for e in events)

    def codex_response(self):
        if self.tool:
            item = {
                "type": "function_call",
                "name": "exec_command",
                "call_id": self.id,
                "id": "fc-" + self.id,
                "arguments": '{"cmd":"/bin/pwd"}',
            }
        else:
            item = {
                "type": "message",
                "role": "assistant",
                "id": "msg-" + self.id,
                "content": [{"type": "output_text", "text": "OK"}],
            }
        events = [
            {"type": "response.created", "response": {"id": self.id}},
            {"type": "response.output_item.done", "item": item},
            {
                "type": "response.completed",
                "response": {
                    "id": self.id,
                    "usage": {"input_tokens": 10, "output_tokens": 1, "total_tokens": 11},
                },
            },
        ]
        return b"".join(b"data: " + orjson.dumps(e) + b"\n\n" for e in events)


class ModelEndpoint:
    def __init__(self):
        self.calls = []
        self.pending = queue.Queue()

    async def next_call(self):
        return await asyncio.to_thread(self.pending.get, True, 15)


@pytest.fixture
def model_endpoint():
    model = ModelEndpoint()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = orjson.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if "count_tokens" in self.path:
                content_type = "application/json"
                payload = b'{"input_tokens":10}'
            else:
                call = ModelCall(body)
                model.calls.append(call)
                model.pending.put(call)
                if not call.released.wait(30):
                    return
                content_type = "text/event-stream"
                payload = call.claude_response() if "messages" in body else call.codex_response()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    model.url = f"http://127.0.0.1:{server.server_port}"
    try:
        yield model
    finally:
        for call in model.calls:
            call.released.set()
        server.shutdown()
        server.server_close()
        worker.join()


def transcript_rows(path):
    return [orjson.loads(line) for line in path.read_bytes().splitlines()]

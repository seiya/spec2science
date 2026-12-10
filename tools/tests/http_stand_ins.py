"""A loopback stand-in for the Anthropic Messages API, which the real claude CLI talks to in
`test_bwrap_simulation.py`.

It honours the body's `stream` (server-sent events when true, one JSON body when false), reports
cache usage, and lets a script item name any stop reason. A script item is answered to the i-th
request whose body offers tools; every other request (the claude CLI's own side calls) gets a
one-word text reply. An item is one of:

* `(blocks, stop)` — a reply;
* a dict `{"status": <code>, "body": <text>}` — an HTTP error;
* a callable `(body: dict) -> item` — decided from the request.

Request bodies are kept for the assertions. Unbilled: everything is loopback.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import BaseServer
from typing import Any, ClassVar


def start_serving(server: BaseServer) -> threading.Thread:
    """Serve ``server`` on a daemon thread and return the thread.

    `shutdown()` returns once the serving loop's current poll does, and every test shuts its
    server down: at `serve_forever`'s default of 0.5 s the 222 shutdowns of the suite's stand-ins
    waited about 90 s together (measured 2026-11-16 at f639aea2)."""
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01},
                              daemon=True)
    thread.start()
    return thread


def _chunks(text: str, size: int) -> list[str]:
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


class _ScriptedServer:
    """The shared loopback server: subclasses supply `answer(body, item) -> (status,
    content_type, bytes)` and `fallback(body)`."""

    #: Split a tool call's argument JSON into deltas of this many characters.
    delta_chars = 997

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.bodies: list[bytes] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                outer.bodies.append(body)
                self_main = [b for b in outer.bodies if b'"tools"' in b]
                try:
                    doc = json.loads(body)
                except json.JSONDecodeError:
                    doc = {}
                item: Any = None
                if b'"tools"' in body and len(self_main) <= len(outer.script):
                    item = outer.script[len(self_main) - 1]
                while callable(item):
                    item = item(doc)
                if isinstance(item, dict) and "status" in item:
                    data = str(item.get("body", "error")).encode()
                    self.send_response(int(item["status"]))
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if item is None:
                    status, ctype, data = outer.fallback(doc)
                else:
                    status, ctype, data = outer.answer(doc, item)
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST

            def log_message(self, *args) -> None:  # BaseHTTPRequestHandler's spelling
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        start_serving(self._server)
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def answer(self, body: dict, item: Any) -> tuple[int, str, bytes]:  # pragma: no cover
        raise NotImplementedError

    def fallback(self, body: dict) -> tuple[int, str, bytes]:  # pragma: no cover
        raise NotImplementedError

    def main_requests(self) -> list[dict]:
        return [json.loads(b) for b in self.bodies if b'"tools"' in b]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class ScriptedMessagesApi(_ScriptedServer):
    """An Anthropic Messages API stand-in answering with a SCRIPT (see the module docstring).
    `blocks` are `{"type": "text", "text"}` or `{"type": "tool_use", "id", "name", "input"}`
    dicts."""

    model = "claude-opus-5-5"
    usage: ClassVar[dict[str, Any]] = {
        "input_tokens": 1, "output_tokens": 1,
        "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}

    def _events(self, blocks: list[dict], stop: str) -> bytes:
        evs: list[dict] = [{"type": "message_start", "message": {
            "id": "msg_1", "type": "message", "role": "assistant",
            "model": self.model, "content": [], "stop_reason": None,
            "stop_sequence": None,
            "usage": dict(self.usage)}}]
        for i, block in enumerate(blocks):
            if block["type"] == "text":
                evs += [{"type": "content_block_start", "index": i,
                         "content_block": {"type": "text", "text": ""}},
                        {"type": "content_block_delta", "index": i,
                         "delta": {"type": "text_delta", "text": block["text"]}}]
            else:
                raw = json.dumps(block["input"])
                evs.append({"type": "content_block_start", "index": i, "content_block": {
                    "type": "tool_use", "id": block["id"], "name": block["name"],
                    "input": {}}})
                for piece in _chunks(raw, self.delta_chars):
                    evs.append({"type": "content_block_delta", "index": i, "delta": {
                        "type": "input_json_delta", "partial_json": piece}})
            evs.append({"type": "content_block_stop", "index": i})
        final = {"output_tokens": self.usage.get("output_tokens", 1)}
        evs.append({"type": "message_delta", "delta": {"stop_reason": stop,
                                                       "stop_sequence": None},
                    "usage": final})
        evs.append({"type": "message_stop"})
        return "".join(f"event: {e['type']}\ndata: {json.dumps(e, ensure_ascii=False)}\n\n"
                       for e in evs).encode()

    def _body(self, blocks: list[dict], stop: str) -> bytes:
        return json.dumps({"id": "msg_1", "type": "message", "role": "assistant",
                           "model": self.model, "content": blocks, "stop_reason": stop,
                           "usage": dict(self.usage)}, ensure_ascii=False).encode()

    def answer(self, body: dict, item: Any) -> tuple[int, str, bytes]:
        blocks, stop = item
        if body.get("stream") is True:
            return 200, "text/event-stream", self._events(blocks, stop)
        return 200, "application/json", self._body(blocks, stop)

    def fallback(self, body: dict) -> tuple[int, str, bytes]:
        return self.answer(body, ([{"type": "text", "text": "ok"}], "end_turn"))

    def tool_results(self) -> list[dict]:
        out = []
        for doc in self.main_requests():
            for message in doc.get("messages", []):
                if isinstance(message.get("content"), list):
                    out += [c for c in message["content"] if c.get("type") == "tool_result"]
        return out


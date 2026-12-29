"""A model server on localhost that plays back prepared answers and remembers what it was asked."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class FakeApi:
    def __init__(self) -> None:
        self.routes: dict[str, Any] = {}  # path -> one answer for every request
        self.queue: list[Any] = []  # answers for the POST requests without a route, in order
        self.asked: list[tuple[str, dict[str, str], Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self) -> None:
                size = int(self.headers.get("content-length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                path = self.path.split("?")[0]
                fake.asked.append((path, {k.lower(): v for k, v in self.headers.items()}, body))
                reply = fake.routes[path] if path in fake.routes else fake.queue.pop(0) if fake.queue else (404, {}, "нет")
                status, headers, text = reply(body) if callable(reply) else reply
                data = text.encode() if isinstance(text, str) else text
                self.send_response(status)
                for k, v in headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = answer

            def log_message(self, *_: Any) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def bodies(self, path: str) -> list[Any]:
        return [body for p, _, body in self.asked if p == path]

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def as_json(data: Any, status: int = 200, **headers: str) -> tuple[int, dict[str, str], str]:
    return status, {"Content-Type": "application/json", **{k.replace("_", "-"): v for k, v in headers.items()}}, json.dumps(data)


def sse(*chunks: Any, named: bool = False, done: bool = True) -> tuple[int, dict[str, str], str]:
    lines = [": OPENROUTER PROCESSING\n\n"]
    for c in chunks:
        lines.append((f"event: {c['type']}\n" if named else "") + f"data: {json.dumps(c, ensure_ascii=False)}\n\n")
    return 200, {"Content-Type": "text/event-stream"}, "".join(lines) + ("data: [DONE]\n\n" if done and not named else "")


def ndjson(*chunks: Any) -> tuple[int, dict[str, str], str]:
    return 200, {"Content-Type": "application/x-ndjson"}, "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in chunks)


def delta(finish: str | None = None, **fields: Any) -> dict[str, Any]:
    return {"model": "vendor/some-model", "choices": [{"delta": fields, "finish_reason": finish}]}


def usage(prompt: int, answer: int, cached: int = 0, cost: float | None = None) -> dict[str, Any]:
    raw = {"prompt_tokens": prompt, "completion_tokens": answer, "prompt_tokens_details": {"cached_tokens": cached}}
    return {"choices": [], "usage": raw if cost is None else {**raw, "cost": cost}}

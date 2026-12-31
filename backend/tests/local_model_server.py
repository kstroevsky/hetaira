"""A stand-in for a language model that runs on this computer."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from typing import Any


@dataclass(slots=True)
class ModelServer:
    url: str = ""
    requests: list[dict[str, Any]] = field(default_factory=list)


@contextmanager
def model_server(
    answer: Callable[[str], Any], *, knows_reasoning_effort: bool = True
) -> Iterator[ModelServer]:
    """An OpenAI-compatible server with one model, ``stand-in``, that replies ``answer(prompt)``."""
    running = ModelServer()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: dict[str, Any], status: int = 200) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._send({"data": [{"id": "stand-in"}]})

        def do_POST(self) -> None:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            running.requests.append(request)
            if "reasoning_effort" in request and not knows_reasoning_effort:
                self._send({"error": {"message": "unknown field reasoning_effort"}}, status=400)
                return
            content = answer(request["messages"][0]["content"])
            self._send({"choices": [{"message": {"content": json.dumps(content)}}]})

        def log_message(self, format: str, *args: Any) -> None:
            """Keep the test output clean."""

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    running.url = f"http://127.0.0.1:{server.server_port}/v1"
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield running
    finally:
        server.shutdown()
        server.server_close()
        thread.join()

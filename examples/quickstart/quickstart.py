"""See the proxy work in 30 seconds, with no GitHub login and no network.

A fake Copilot runs on 127.0.0.1 and the real proxy runs in front of it. One Anthropic request goes in, the
way Claude Code sends it; the script prints what Copilot receives and what the client gets back.

Run from the repository root:  python3 examples/quickstart/quickstart.py
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import copilot_proxy as cp  # noqa: E402

os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"  # the fake Copilot is local: never via a proxy
SEEN: list[tuple[str, dict[str, Any]]] = []
# The fake Copilot lists one model, and only with /chat/completions: the proxy must translate.
MODELS = {"data": [{"id": "claude-sonnet-5.5", "capabilities": {"type": "chat"},
                    "supported_endpoints": ["/chat/completions"]}]}
ANSWER = {"id": "c1", "choices": [{"message": {"content": "Hello from the fake Copilot."}, "finish_reason": "stop"}],
          "usage": {"prompt_tokens": 9, "completion_tokens": 6}}


class FakeCopilot(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: Any) -> None:
        pass

    def _send(self, body: dict[str, Any]) -> None:
        raw = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        self._send(MODELS)

    def do_POST(self) -> None:
        SEEN.append((self.path, json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        self._send(ANSWER)


class FakeLogin(cp.TokenManager):
    """Skips the GitHub login: every request goes to the fake Copilot."""

    def __init__(self, base: str):
        super().__init__("no-login")
        self.base = base

    def get_token(self, force_refresh: bool = False, refused: Optional[str] = None) -> tuple[str, str]:
        return "fake-copilot-token", self.base


def serve(server: ThreadingHTTPServer) -> int:
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]


def main() -> None:
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeCopilot)
    # The fake Copilot is a local test server: plain HTTP by design.
    login = FakeLogin(f"http://127.0.0.1:{serve(upstream)}")  # NOSONAR
    proxy = cp.ProxyServer(("127.0.0.1", 0), login, cp.ModelCatalog(login), cp.RequestGuard(None, False, False),
                           False)
    port = serve(proxy)

    request = {"model": "claude-sonnet-4-6", "max_tokens": 100, "messages": [{"role": "user", "content": "Say hello"}]}
    print(f"Client sends:     POST /v1/messages model={request['model']}")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/v1/messages", json.dumps(request), {"Content-Type": "application/json"})
    reply = conn.getresponse()
    answer = json.loads(reply.read())
    conn.close()

    path, sent = SEEN[0]
    print(f"Copilot receives: POST {path} model={sent['model']} messages={json.dumps(sent['messages'])}")
    print(f"Client gets:      {reply.status} {answer['type']} model={answer['model']} "
          f"stop_reason={answer['stop_reason']}")
    print(f"                  {json.dumps(answer['content'])}")
    proxy.shutdown()
    upstream.shutdown()


if __name__ == "__main__":
    main()

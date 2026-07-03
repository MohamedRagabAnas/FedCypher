"""HTTP server exposing a :class:`Peer` as a remote graph adapter."""

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
from typing import Optional

from .peer import Peer
from .solid import load_peer_from_config
from .wire import decode_rpc_arg


class PeerAdapterHandler(BaseHTTPRequestHandler):
    peer: Peer
    service_token: Optional[str] = None
    authenticated_requester: Optional[str] = None

    def log_message(self, format, *args):
        return

    def _json(self, status: int, value):
        raw = json.dumps(value, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"ok": True, "peer_id": self.peer.peer_id})
        else:
            self._json(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if self.path != "/rpc":
            self._json(404, {"ok": False, "error": "not found"})
            return
        if self.service_token:
            expected = f"Bearer {self.service_token}"
            if self.headers.get("Authorization") != expected:
                self._json(401, {"ok": False, "error": "invalid service token"})
                return
        try:
            size = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(size))
            method = payload["method"]
            if method not in {"match_start", "expand", "get_node"}:
                raise ValueError(f"RPC method {method!r} is not allowed")
            args = [decode_rpc_arg(value) for value in payload.get("args", [])]
            requester = payload.get("requester", "public")
            if self.authenticated_requester and requester != self.authenticated_requester:
                self._json(403, {
                    "ok": False,
                    "error": "query requester does not match adapter security context",
                })
                return
            result = getattr(self.peer, method)(*args, requester=requester)
            self._json(200, {"ok": True, "result": result})
        except Exception as exc:
            self._json(400, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def create_server(peer: Peer, host: str = "127.0.0.1", port: int = 0,
                  service_token: str | None = None,
                  authenticated_requester: str | None = None) -> ThreadingHTTPServer:
    handler = type(
        f"{peer.peer_id.title().replace('-', '')}Handler",
        (PeerAdapterHandler,),
        {
            "peer": peer,
            "service_token": service_token,
            "authenticated_requester": authenticated_requester,
        },
    )
    return ThreadingHTTPServer((host, port), handler)


def main():
    parser = argparse.ArgumentParser(description="Serve one FedCypher Pod graph adapter")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()

    config = json.loads(args.config.read_text())
    peer = load_peer_from_config(config)
    server = create_server(
        peer, args.host, args.port,
        config.get("service_token"), config.get("authenticated_requester"),
    )
    print(f"Serving {peer.peer_id} on http://{args.host}:{args.port}")
    server.serve_forever()


if __name__ == "__main__":
    main()

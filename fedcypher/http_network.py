"""Real HTTP transport implementing the coordinator's Network interface.

Unlike :mod:`fedcypher.network`, this class performs actual HTTP requests.
Peer discovery is an explicit registry of peer ids to adapter URLs; graph
links subsequently carry the owning peer id, so expansions remain directed.
"""

from dataclasses import dataclass, field
import json
import time
from typing import Any, Dict
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .wire import encode_rpc_arg


@dataclass
class HttpNetwork:
    endpoints: Dict[str, str]
    timeout: float = 10.0
    service_token: str | None = None
    messages_sent: int = 0
    bytes_sent: int = 0
    bytes_received: int = 0
    network_seconds: float = 0.0

    def reset_stats(self):
        self.messages_sent = 0
        self.bytes_sent = 0
        self.bytes_received = 0
        self.network_seconds = 0.0

    def _rpc(self, peer_id: str, method: str, args: tuple, requester: str) -> Any:
        if peer_id not in self.endpoints:
            raise ConnectionError(f"No endpoint registered for peer {peer_id!r}")
        body = json.dumps({
            "method": method,
            "args": [encode_rpc_arg(arg) for arg in args],
            "requester": requester,
        }, separators=(",", ":")).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.service_token:
            headers["Authorization"] = f"Bearer {self.service_token}"
        request = Request(
            self.endpoints[peer_id].rstrip("/") + "/rpc",
            data=body,
            headers=headers,
            method="POST",
        )
        started = time.monotonic()
        self.messages_sent += 1
        self.bytes_sent += len(body)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ConnectionError(
                f"Peer {peer_id} returned HTTP {exc.code}: {detail}"
            ) from exc
        except URLError as exc:
            raise ConnectionError(f"Peer {peer_id} is unreachable: {exc.reason}") from exc
        finally:
            self.network_seconds += time.monotonic() - started
        self.bytes_received += len(raw)
        payload = json.loads(raw)
        if not payload.get("ok"):
            raise RuntimeError(payload.get("error", "remote peer RPC failed"))
        return payload.get("result")

    def call(self, from_peer: str, to_peer: str, method: str, *args,
             requester: str = "public", ttl: int = 6) -> Any:
        del from_peer, ttl
        return self._rpc(to_peer, method, args, requester)

    def broadcast(self, from_peer: str, method: str, *args,
                  requester: str = "public", ttl: int = 4) -> Dict[str, Any]:
        del from_peer, ttl
        results = {}
        for peer_id in self.endpoints:
            results[peer_id] = self._rpc(peer_id, method, args, requester)
        return results

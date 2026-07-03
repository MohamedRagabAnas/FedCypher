"""
A minimal simulated peer-to-peer overlay.

No peer has a global directory of every other peer -- each Peer only
knows a handful of `neighbors` (its gossip view). To reach a peer that
isn't a direct neighbor, the Network performs a TTL-bounded flood
(comparable to early Gnutella-style routing, or a lookup step in a
Chord/Kademlia-style DHT) and remembers the route for subsequent calls.
This lets the demo show real query-routing overhead instead of pretending
every node can reach every other node in one hop.
"""

from collections import deque
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .peer import Peer


@dataclass
class Network:
    peers: Dict[str, Peer] = field(default_factory=dict)
    messages_sent: int = 0
    route_cache: Dict[tuple, List[str]] = field(default_factory=dict)

    def register(self, peer: Peer):
        self.peers[peer.peer_id] = peer

    def link(self, a: str, b: str):
        """Establish a bidirectional gossip/neighbor link (P2P overlay edge)."""
        if b not in self.peers[a].neighbors:
            self.peers[a].neighbors.append(b)
        if a not in self.peers[b].neighbors:
            self.peers[b].neighbors.append(a)

    def _find_route(self, src: str, dst: str, ttl: int) -> Optional[List[str]]:
        cache_key = (src, dst)
        if cache_key in self.route_cache:
            return self.route_cache[cache_key]
        if src == dst:
            return [src]
        visited = {src}
        queue = deque([[src]])
        while queue:
            path = queue.popleft()
            if len(path) - 1 >= ttl:
                continue
            for nb in self.peers[path[-1]].neighbors:
                self.messages_sent += 1  # each flood hop is a message
                if nb == dst:
                    route = path + [nb]
                    self.route_cache[cache_key] = route
                    return route
                if nb not in visited:
                    visited.add(nb)
                    queue.append(path + [nb])
        return None

    def call(self, from_peer: str, to_peer: str, method: str, *args,
             requester: str = "public", ttl: int = 6) -> Any:
        """Point-to-point RPC: route from_peer -> to_peer, then invoke method.

        `requester` is the WebID (or "public") the query was submitted as; it
        travels with the request so the *owning* peer -- not the entry peer,
        and not the network layer -- makes the WAC/ACP authorization decision,
        matching how a Solid Pod server checks access at the resource itself.
        """
        route = self._find_route(from_peer, to_peer, ttl)
        if route is None:
            raise ConnectionError(f"{to_peer} unreachable from {from_peer} within TTL={ttl}")
        self.messages_sent += 1  # the actual request/response
        target = self.peers[to_peer]
        return getattr(target, method)(*args, requester)

    def broadcast(self, from_peer: str, method: str, *args,
                   requester: str = "public", ttl: int = 4) -> Dict[str, Any]:
        """Flood a request to every peer reachable within ttl hops (incl. self)."""
        results = {}
        visited = {from_peer}
        queue = deque([(from_peer, 0)])
        while queue:
            pid, depth = queue.popleft()
            results[pid] = getattr(self.peers[pid], method)(*args, requester)
            self.messages_sent += 1
            if depth >= ttl:
                continue
            for nb in self.peers[pid].neighbors:
                if nb not in visited:
                    visited.add(nb)
                    queue.append((nb, depth + 1))
        return results

    def reset_stats(self):
        self.messages_sent = 0

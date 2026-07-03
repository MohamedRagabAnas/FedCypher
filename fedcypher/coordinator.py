"""
Federated query execution.

Design point: there is no dedicated, privileged "coordinator server".
*Any* peer can be handed a query text and become the transient
coordinator for that one execution -- consistent with a decentralized
system where every node has equal capability. The entry peer:

  1. parses the query,
  2. floods a `match_start` request to discover candidate start bindings
     across the federation,
  3. for each hop in the pattern chain, asks the peer that *owns* the
     current frontier node to expand its local adjacency (point-to-point,
     not broadcast -- because ownership, and therefore the authoritative
     adjacency list, is known once you hold a node id),
  4. resolves any cross-shard stubs by calling the owning peer directly,
  5. applies WHERE filtering, RETURN projection, ORDER BY / LIMIT locally.

This mirrors how real federated graph/query systems avoid full broadcasts
after the first hop: only the first, unconstrained lookup needs discovery;
subsequent hops are routed peer-to-peer using data already resolved.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .ast_nodes import Query
from .parser import parse
from .network import Network
from .peer import node_matches

OPS = {
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<>": lambda a, b: a != b,
    ">": lambda a, b: a is not None and a > b,
    ">=": lambda a, b: a is not None and a >= b,
    "<": lambda a, b: a is not None and a < b,
    "<=": lambda a, b: a is not None and a <= b,
    "CONTAINS": lambda a, b: a is not None and b in a,
}


@dataclass
class ExecutionStats:
    messages: int = 0
    peers_contacted: set = field(default_factory=set)
    bindings_after_each_hop: List[int] = field(default_factory=list)
    bytes_sent: int = 0
    bytes_received: int = 0
    network_seconds: float = 0.0


def _apply_where(bindings: List[Dict[str, Any]], query: Query) -> List[Dict[str, Any]]:
    if not query.where:
        return bindings
    out = []
    for b in bindings:
        ok = True
        for cond in query.where.conditions:
            node = b.get(cond.variable)
            if node is None:
                ok = False
                break
            val = node["props"].get(cond.prop)
            if not OPS[cond.op](val, cond.value):
                ok = False
                break
        if ok:
            out.append(b)
    return out


def _project(bindings: List[Dict[str, Any]], query: Query) -> List[Dict[str, Any]]:
    rows = []
    for b in bindings:
        row = {}
        for item in query.returns:
            key = item.alias or (f"{item.variable}.{item.prop}" if item.prop else item.variable)
            node = b.get(item.variable, {})
            if item.prop:
                value = node.get("props", {}).get(item.prop)
            else:
                value = node.get("id")
            row[key] = value
        rows.append(row)
    return rows


def execute_query(network: Network, entry_peer: str, query_text: str,
                   ttl: int = 4, requester: str = "public") -> "ExecutionResult":
    """
    `requester` is the identity (a WebID string, or "public") the query is
    submitted as. It is not a trust decision made here -- it is carried to
    every peer, which independently decides, against its own ACL, whether
    that identity may read the data being asked for. A peer that grants
    nothing to `requester` simply contributes no bindings, exactly as a
    Solid Pod would return no data (rather than an error) to an
    unauthorized WebID for resources it wasn't granted access to.
    """
    network.reset_stats()
    query = parse(query_text)
    stats = ExecutionStats()

    # Step 1: discover start bindings via bounded flood (only unresolved lookup).
    start_matches = network.broadcast(entry_peer, "match_start", query.pattern.start,
                                       requester=requester, ttl=ttl)
    stats.peers_contacted.update(start_matches.keys())
    bindings: List[Dict[str, Any]] = []
    for pid, nodes in start_matches.items():
        for n in nodes:
            bindings.append({query.pattern.start.variable: n})
    stats.bindings_after_each_hop.append(len(bindings))

    # Step 2: walk the pattern chain, hop by hop, peer-to-peer.
    prev_var = query.pattern.start.variable
    for edge_pattern, node_pattern in query.pattern.hops:
        new_bindings = []
        for b in bindings:
            frontier = b[prev_var]
            owner = frontier["peer"]
            stats.peers_contacted.add(owner)
            expansions = network.call(entry_peer, owner, "expand",
                                       frontier["id"], edge_pattern, node_pattern,
                                       requester=requester, ttl=ttl)
            for exp in expansions:
                target_props = exp["target_props"]
                target_peer = exp["target_peer"]
                if target_props is None:
                    # cross-shard stub: fetch authoritative data from the owning peer
                    stats.peers_contacted.add(target_peer)
                    fetched = network.call(entry_peer, target_peer, "get_node",
                                            exp["target_id"], requester=requester, ttl=ttl)
                    if fetched is None:
                        continue
                    labels = fetched.pop("_labels", [])
                    if not node_matches(fetched, labels, node_pattern):
                        continue
                    target_props = fetched
                nb = dict(b)
                nb[node_pattern.variable] = {
                    "id": exp["target_id"], "peer": target_peer, "props": target_props,
                }
                if edge_pattern.variable:
                    nb[edge_pattern.variable] = {"props": exp["edge_props"]}
                new_bindings.append(nb)
        bindings = new_bindings
        prev_var = node_pattern.variable
        stats.bindings_after_each_hop.append(len(bindings))

    # Step 3: local relational-style post-processing (no further network calls).
    bindings = _apply_where(bindings, query)
    rows = _project(bindings, query)
    if query.order_by:
        rows.sort(key=lambda r: r.get(query.order_by, ""))
    if query.limit is not None:
        rows = rows[: query.limit]

    stats.messages = network.messages_sent
    stats.bytes_sent = getattr(network, "bytes_sent", 0)
    stats.bytes_received = getattr(network, "bytes_received", 0)
    stats.network_seconds = getattr(network, "network_seconds", 0.0)
    return ExecutionResult(rows=rows, stats=stats, query=query)


@dataclass
class ExecutionResult:
    rows: List[Dict[str, Any]]
    stats: ExecutionStats
    query: Query

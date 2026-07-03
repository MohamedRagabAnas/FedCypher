"""
A Peer is an autonomous node in the federation. It owns a *shard* of the
overall property graph (a networkx.MultiDiGraph) and only ever answers
questions about data it holds locally. It has no knowledge of the global
graph -- other peers reach it only through the Network's RPC/gossip layer.

Cross-shard edges are stored as "remote pointers": an edge whose source
is local but whose target lives on another peer is recorded with the
owning peer id of the target, without materializing the target node.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import networkx as nx

from .ast_nodes import NodePattern, EdgePattern
from .access_control import AccessControlList, PUBLIC


def _labels_match(node_labels: List[str], pattern_labels: List[str]) -> bool:
    return all(l in node_labels for l in pattern_labels)


def _props_match(node_props: Dict[str, Any], pattern_props: Dict[str, Any]) -> bool:
    return all(node_props.get(k) == v for k, v in pattern_props.items())


def node_matches(props: Dict[str, Any], labels: List[str], pattern: NodePattern) -> bool:
    return _labels_match(labels, pattern.labels) and _props_match(props, pattern.props)


@dataclass
class Peer:
    peer_id: str
    graph: "nx.MultiDiGraph" = field(default_factory=nx.MultiDiGraph)
    # remote_edges[src_id] = list of (rel_type, target_id, target_peer, props)
    remote_edges: Dict[str, List[tuple]] = field(default_factory=dict)
    neighbors: List[str] = field(default_factory=list)  # partial P2P view
    acl: Optional[AccessControlList] = None  # WAC/ACP-style grants over this peer's data

    def _readable(self, requester: str, node_id: str, labels: List[str]) -> bool:
        if self.acl is None:
            return True  # no ACL configured == open shard (opt-in, not the default in demos)
        return self.acl.can_read(requester, node_id, labels)

    # -- data loading ----------------------------------------------------

    def add_node(self, node_id: str, labels: List[str], props: Dict[str, Any]):
        self.graph.add_node(node_id, labels=labels, **props)

    def add_local_edge(self, src: str, rel_type: str, dst: str, props: Optional[Dict[str, Any]] = None):
        self.graph.add_edge(src, dst, key=rel_type, rel_type=rel_type, **(props or {}))

    def add_remote_edge(self, src: str, rel_type: str, dst_id: str, dst_peer: str,
                         props: Optional[Dict[str, Any]] = None):
        self.remote_edges.setdefault(src, []).append((rel_type, dst_id, dst_peer, props or {}))

    # -- RPC surface: called ONLY via the Network layer -------------------

    def match_start(self, pattern: NodePattern, requester: str = PUBLIC) -> List[Dict[str, Any]]:
        """Return local nodes matching a starting node pattern that `requester`
        is authorized to read (WAC/ACP check happens here, at the data owner's
        own peer -- exactly where a Solid Pod server would enforce it)."""
        out = []
        for nid, data in self.graph.nodes(data=True):
            labels = data.get("labels", [])
            if not self._readable(requester, nid, labels):
                continue
            props = {k: v for k, v in data.items() if k != "labels"}
            if node_matches(props, labels, pattern):
                out.append({"id": nid, "peer": self.peer_id, "props": props, "labels": labels})
        return out

    def expand(self, node_id: str, edge_pattern: EdgePattern,
               next_pattern: NodePattern, requester: str = PUBLIC) -> List[Dict[str, Any]]:
        """
        Expand outward (or inward) from a locally-owned node along an edge
        pattern, filtering by relationship type where specified. Targets
        that live on this same peer are resolved fully; targets on other
        peers are returned as unresolved stubs (id + owning peer only) so
        the coordinator can fetch them from the owning peer.
        """
        results = []

        # A requester who cannot read the frontier node itself cannot use it
        # to pivot into its neighborhood either -- same principle as a Solid
        # Pod refusing to serve a resource's outbound links to an agent that
        # was never granted acl:Read on that resource in the first place.
        if node_id in self.graph:
            src_data = self.graph.nodes[node_id]
            if not self._readable(requester, node_id, src_data.get("labels", [])):
                return []

        def type_ok(rel_type):
            return not edge_pattern.types or rel_type in edge_pattern.types

        if edge_pattern.direction in ("out", "both") and node_id in self.graph:
            for _, dst, key, data in self.graph.out_edges(node_id, keys=True, data=True):
                rel_type = data.get("rel_type", key)
                if not type_ok(rel_type):
                    continue
                dst_data = self.graph.nodes[dst]
                if not self._readable(requester, dst, dst_data.get("labels", [])):
                    continue
                target_props = {k: v for k, v in dst_data.items() if k != "labels"}
                if not node_matches(target_props, dst_data.get("labels", []), next_pattern):
                    continue
                edge_props = {k: v for k, v in data.items() if k not in ("rel_type",)}
                results.append({"target_id": dst, "target_peer": self.peer_id,
                                 "target_props": target_props, "edge_props": edge_props,
                                 "rel_type": rel_type})
            for rel_type, dst_id, dst_peer, props in self.remote_edges.get(node_id, []):
                if not type_ok(rel_type):
                    continue
                # Readability of the remote target is unknown here -- it is
                # owned by another peer and is checked there by get_node().
                results.append({"target_id": dst_id, "target_peer": dst_peer,
                                 "target_props": None, "edge_props": props,
                                 "rel_type": rel_type})

        if edge_pattern.direction in ("in", "both") and node_id in self.graph:
            for src, _, key, data in self.graph.in_edges(node_id, keys=True, data=True):
                rel_type = data.get("rel_type", key)
                if not type_ok(rel_type):
                    continue
                src_node_data = self.graph.nodes[src]
                if not self._readable(requester, src, src_node_data.get("labels", [])):
                    continue
                target_props = {k: v for k, v in src_node_data.items() if k != "labels"}
                if not node_matches(target_props, src_node_data.get("labels", []), next_pattern):
                    continue
                edge_props = {k: v for k, v in data.items() if k not in ("rel_type",)}
                results.append({"target_id": src, "target_peer": self.peer_id,
                                 "target_props": target_props, "edge_props": edge_props,
                                 "rel_type": rel_type})

        return results

    def get_node(self, node_id: str, requester: str = PUBLIC) -> Optional[Dict[str, Any]]:
        """Resolve a remote-edge stub. Mirrors a Solid Pod server's behavior
        of returning nothing usable (rather than a distinguishing error) to
        an agent that was never granted access, to avoid confirming a
        resource's existence to an unauthorized party."""
        if node_id not in self.graph:
            return None
        data = self.graph.nodes[node_id]
        labels = data.get("labels", [])
        if not self._readable(requester, node_id, labels):
            return None
        return {k: v for k, v in data.items() if k != "labels"} | {"_labels": labels}

"""Ladybug-backed implementation of the peer RPC contract.

The generic Entity/Link schema preserves FedCypher's portable graph JSON while
moving persistence, adjacency lookup, and local traversal into embedded
Ladybug. Labels and properties remain JSON so Pods can contain heterogeneous
application schemas without issuing DDL for every new property.
"""

import json
from pathlib import Path
from threading import RLock
from typing import Any, Dict, List, Optional

from .ast_nodes import EdgePattern, NodePattern
from .peer import node_matches


class LadybugPeer:
    def __init__(self, peer_id: str, database_path: str = ":memory:", reset: bool = True):
        try:
            import ladybug as lb
        except ImportError as exc:
            raise RuntimeError("Ladybug backend requires: python -m pip install ladybug") from exc

        self.peer_id = peer_id
        self.neighbors: List[str] = []
        self._lock = RLock()
        if database_path == ":memory:":
            self.database_path = database_path
        else:
            path = Path(database_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            self.database_path = str(path)
        self._database = lb.Database(self.database_path)
        self._connection = lb.Connection(self._database)
        self._connection.execute(
            "CREATE NODE TABLE IF NOT EXISTS Entity("
            "id STRING PRIMARY KEY, labels_json STRING, props_json STRING, owned BOOL)"
        )
        self._connection.execute(
            "CREATE REL TABLE IF NOT EXISTS Link("
            "FROM Entity TO Entity, rel_type STRING, props_json STRING, "
            "target_peer STRING, remote BOOL)"
        )
        if reset:
            self._connection.execute("MATCH (n:Entity) DETACH DELETE n")

    @staticmethod
    def _rows(result):
        return [list(row) for row in result]

    @staticmethod
    def _decode(value: str):
        return json.loads(value)

    def _node_exists(self, node_id: str) -> bool:
        rows = self._rows(self._connection.execute(
            "MATCH (n:Entity) WHERE n.id = $id RETURN count(n)", {"id": node_id}
        ))
        return bool(rows[0][0])

    def add_node(self, node_id: str, labels: List[str], props: Dict[str, Any]):
        with self._lock:
            values = {
                "id": node_id,
                "labels": json.dumps(labels, separators=(",", ":")),
                "props": json.dumps(props, separators=(",", ":")),
            }
            if self._node_exists(node_id):
                self._connection.execute(
                    "MATCH (n:Entity) WHERE n.id = $id "
                    "SET n.labels_json = $labels, n.props_json = $props, n.owned = true",
                    values,
                )
            else:
                self._connection.execute(
                    "CREATE (:Entity {id: $id, labels_json: $labels, "
                    "props_json: $props, owned: true})",
                    values,
                )

    def _ensure_remote_node(self, node_id: str):
        if not self._node_exists(node_id):
            self._connection.execute(
                "CREATE (:Entity {id: $id, labels_json: '[]', "
                "props_json: '{}', owned: false})",
                {"id": node_id},
            )

    def _add_link(self, src: str, rel_type: str, dst: str, props: Dict[str, Any],
                  target_peer: str, remote: bool):
        self._connection.execute(
            "MATCH (a:Entity), (b:Entity) "
            "WHERE a.id = $src AND b.id = $dst "
            "CREATE (a)-[:Link {rel_type: $rel_type, props_json: $props, "
            "target_peer: $target_peer, remote: $remote}]->(b)",
            {
                "src": src,
                "dst": dst,
                "rel_type": rel_type,
                "props": json.dumps(props or {}, separators=(",", ":")),
                "target_peer": target_peer,
                "remote": remote,
            },
        )

    def add_local_edge(self, src: str, rel_type: str, dst: str,
                       props: Optional[Dict[str, Any]] = None):
        with self._lock:
            self._add_link(src, rel_type, dst, props or {}, self.peer_id, False)

    def add_remote_edge(self, src: str, rel_type: str, dst_id: str, dst_peer: str,
                        props: Optional[Dict[str, Any]] = None):
        with self._lock:
            self._ensure_remote_node(dst_id)
            self._add_link(src, rel_type, dst_id, props or {}, dst_peer, True)

    def match_start(self, pattern: NodePattern, requester: str = "public") -> List[Dict[str, Any]]:
        del requester
        with self._lock:
            rows = self._rows(self._connection.execute(
                "MATCH (n:Entity) WHERE n.owned = true "
                "RETURN n.id, n.labels_json, n.props_json"
            ))
        output = []
        for node_id, labels_json, props_json in rows:
            labels, props = self._decode(labels_json), self._decode(props_json)
            if node_matches(props, labels, pattern):
                output.append({
                    "id": node_id, "peer": self.peer_id,
                    "props": props, "labels": labels,
                })
        return output

    def _frontier_is_owned(self, node_id: str) -> bool:
        rows = self._rows(self._connection.execute(
            "MATCH (n:Entity) WHERE n.id = $id RETURN n.owned", {"id": node_id}
        ))
        return bool(rows and rows[0][0])

    def expand(self, node_id: str, edge_pattern: EdgePattern,
               next_pattern: NodePattern, requester: str = "public") -> List[Dict[str, Any]]:
        del requester
        with self._lock:
            if not self._frontier_is_owned(node_id):
                return []
            rows = []
            if edge_pattern.direction in ("out", "both"):
                rows.extend(("out", row) for row in self._rows(self._connection.execute(
                    "MATCH (a:Entity)-[r:Link]->(b:Entity) WHERE a.id = $id "
                    "RETURN b.id, b.labels_json, b.props_json, b.owned, "
                    "r.rel_type, r.props_json, r.target_peer, r.remote",
                    {"id": node_id},
                )))
            if edge_pattern.direction in ("in", "both"):
                rows.extend(("in", row) for row in self._rows(self._connection.execute(
                    "MATCH (a:Entity)-[r:Link]->(b:Entity) WHERE b.id = $id "
                    "RETURN a.id, a.labels_json, a.props_json, a.owned, "
                    "r.rel_type, r.props_json, $peer, false",
                    {"id": node_id, "peer": self.peer_id},
                )))

        output = []
        for direction, row in rows:
            target_id, labels_json, props_json, owned, rel_type, edge_json, target_peer, remote = row
            if edge_pattern.types and rel_type not in edge_pattern.types:
                continue
            labels, props = self._decode(labels_json), self._decode(props_json)
            is_remote = bool(remote) if direction == "out" else False
            if not is_remote and not node_matches(props, labels, next_pattern):
                continue
            output.append({
                "target_id": target_id,
                "target_peer": target_peer,
                "target_props": None if is_remote else props,
                "edge_props": self._decode(edge_json),
                "rel_type": rel_type,
            })
        return output

    def get_node(self, node_id: str, requester: str = "public") -> Optional[Dict[str, Any]]:
        del requester
        with self._lock:
            rows = self._rows(self._connection.execute(
                "MATCH (n:Entity) WHERE n.id = $id AND n.owned = true "
                "RETURN n.labels_json, n.props_json",
                {"id": node_id},
            ))
        if not rows:
            return None
        labels, props = self._decode(rows[0][0]), self._decode(rows[0][1])
        return props | {"_labels": labels}

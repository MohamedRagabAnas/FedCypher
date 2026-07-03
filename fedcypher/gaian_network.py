"""GaianDB-backed implementation of the coordinator's Network contract.

Cypher is parsed by the existing coordinator.  Its three peer operations are
translated to prepared SQL over the live ``FC_NODES`` and ``FC_EDGES`` views.
Each configured route can point at a distinct GaianDB JDBC endpoint; the demo
uses two logical routes on one server and filters each by ``OWNER_PEER``.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess
import time
from typing import Any, Callable, Dict, Iterable, Mapping, Sequence

from .ast_nodes import EdgePattern, NodePattern
from .peer import node_matches


@dataclass(frozen=True)
class GaianNode:
    peer_id: str
    jdbc_url: str
    owner_peer: str
    authenticated_requester: str
    user: str = "gaiandb"
    password_env: str = "GAIAN_PASSWORD"


class JavaJdbcExecutor:
    """Execute prepared SQL using the tiny Java client bundled in ``gaian/``."""

    def __init__(self, classpath: Sequence[str], java: str = "java",
                 timeout: float = 30.0):
        self.classpath = os.pathsep.join(classpath)
        self.java = java
        self.timeout = timeout

    def __call__(self, node: GaianNode, sql: str,
                 params: Sequence[str]) -> list[dict[str, Any]]:
        if node.password_env not in os.environ:
            raise RuntimeError(
                f"GaianDB password environment variable {node.password_env!r} is not set"
            )
        environment = os.environ.copy()
        environment["FEDCYPHER_GAIAN_PASSWORD"] = os.environ[node.password_env]
        command = [
            self.java, "-cp", self.classpath,
            "com.ibm.gaiandb.tools.FedCypherJdbcClient",
            node.jdbc_url, node.user, sql, *[str(value) for value in params],
        ]
        completed = subprocess.run(
            command, capture_output=True, text=True, env=environment,
            timeout=self.timeout, check=False,
        )
        if completed.returncode != 0:
            detail = completed.stderr.strip() or completed.stdout.strip()
            raise ConnectionError(
                f"Gaian node {node.peer_id} SQL execution failed: {detail}"
            )
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise ConnectionError(
                f"Gaian node {node.peer_id} returned invalid JSON: {completed.stdout!r}"
            ) from exc
        return payload["rows"]


SqlExecutor = Callable[[GaianNode, str, Sequence[str]], list[dict[str, Any]]]


class GaianNetwork:
    def __init__(self, nodes: Mapping[str, GaianNode], executor: SqlExecutor):
        self.nodes = dict(nodes)
        self.executor = executor
        self.messages_sent = 0
        self.bytes_sent = 0
        self.bytes_received = 0
        self.network_seconds = 0.0

    @classmethod
    def from_config(cls, config: Mapping[str, Any], base_dir: Path | None = None):
        base_dir = (base_dir or Path.cwd()).resolve()

        def resolve_classpath(value: str) -> str:
            expanded = os.path.expandvars(value)
            path = Path(expanded)
            if not path.is_absolute():
                expanded = str(base_dir / path)
            return expanded

        nodes = {
            peer_id: GaianNode(
                peer_id=peer_id,
                jdbc_url=value["jdbc_url"],
                owner_peer=value.get("owner_peer", peer_id),
                authenticated_requester=value["authenticated_requester"],
                user=value.get("user", "gaiandb"),
                password_env=value.get("password_env", "GAIAN_PASSWORD"),
            )
            for peer_id, value in config["nodes"].items()
        }
        executor = JavaJdbcExecutor(
            [resolve_classpath(value) for value in config["classpath"]],
            java=config.get("java", "java"),
            timeout=float(config.get("timeout", 30)),
        )
        return cls(nodes, executor)

    def reset_stats(self):
        self.messages_sent = 0
        self.bytes_sent = 0
        self.bytes_received = 0
        self.network_seconds = 0.0

    def _execute(self, node: GaianNode, sql: str,
                 params: Sequence[str]) -> list[dict[str, Any]]:
        request_size = len(sql.encode()) + len(json.dumps(list(params)).encode())
        started = time.monotonic()
        self.messages_sent += 1
        self.bytes_sent += request_size
        rows = self.executor(node, sql, params)
        self.network_seconds += time.monotonic() - started
        self.bytes_received += len(json.dumps(rows, separators=(",", ":")).encode())
        return rows

    def _node(self, peer_id: str, requester: str) -> GaianNode:
        try:
            node = self.nodes[peer_id]
        except KeyError as exc:
            raise ConnectionError(f"No Gaian node registered for peer {peer_id!r}") from exc
        if requester != node.authenticated_requester:
            raise PermissionError(
                f"Requester {requester!r} does not match Gaian node "
                f"{peer_id!r} security context"
            )
        return node

    @staticmethod
    def _decode_json(value: str | None, fallback):
        if value is None:
            return fallback
        return json.loads(value)

    def _match_start(self, node: GaianNode,
                     pattern: NodePattern) -> list[dict[str, Any]]:
        where = ["OWNER_PEER = ?"]
        params = [node.owner_peer]
        for label in pattern.labels:
            where.append("LABELS_JSON LIKE ?")
            params.append(f'%"{label}"%')
        sql = (
            "SELECT NODE_ID, OWNER_PEER, LABELS_JSON, PROPERTIES_JSON "
            "FROM FC_NODES WHERE " + " AND ".join(where)
        )
        output = []
        for row in self._execute(node, sql, params):
            labels = self._decode_json(row["LABELS_JSON"], [])
            props = self._decode_json(row["PROPERTIES_JSON"], {})
            if node_matches(props, labels, pattern):
                output.append({
                    "id": row["NODE_ID"], "peer": row["OWNER_PEER"],
                    "labels": labels, "props": props,
                })
        return output

    @staticmethod
    def _type_clause(types: Iterable[str], column: str,
                     params: list[str]) -> str:
        values = list(types)
        if not values:
            return ""
        params.extend(values)
        return f" AND {column} IN ({','.join('?' for _ in values)})"

    def _expand_out(self, node: GaianNode, node_id: str,
                    edge: EdgePattern, target: NodePattern) -> list[dict[str, Any]]:
        params = [node_id, node.owner_peer]
        type_sql = self._type_clause(edge.types, "e.RELATIONSHIP_TYPE", params)
        sql = (
            "SELECT e.TARGET_ID, e.TARGET_PEER, "
            "e.RELATIONSHIP_TYPE AS REL_TYPE, e.PROPERTIES_JSON AS EDGE_PROPS, "
            "n.OWNER_PEER AS TARGET_OWNER, n.LABELS_JSON AS TARGET_LABELS, "
            "n.PROPERTIES_JSON AS TARGET_PROPS "
            "FROM FC_EDGES e LEFT OUTER JOIN FC_NODES n "
            "ON e.TARGET_ID = n.NODE_ID AND e.TARGET_PEER = n.OWNER_PEER "
            "WHERE e.SOURCE_ID = ? AND EXISTS "
            "(SELECT 1 FROM FC_NODES s WHERE s.NODE_ID = e.SOURCE_ID "
            "AND s.OWNER_PEER = ?)" + type_sql
        )
        output = []
        for row in self._execute(node, sql, params):
            is_local = row.get("TARGET_OWNER") == node.owner_peer
            target_props = self._decode_json(row.get("TARGET_PROPS"), {}) if is_local else None
            labels = self._decode_json(row.get("TARGET_LABELS"), []) if is_local else []
            if is_local and not node_matches(target_props, labels, target):
                continue
            output.append({
                "target_id": row["TARGET_ID"],
                "target_peer": row["TARGET_PEER"],
                "target_props": target_props,
                "edge_props": self._decode_json(row.get("EDGE_PROPS"), {}),
                "rel_type": row["REL_TYPE"],
            })
        return output

    def _expand_in(self, node: GaianNode, node_id: str,
                   edge: EdgePattern, target: NodePattern) -> list[dict[str, Any]]:
        params = [node_id, node.owner_peer, node.owner_peer]
        type_sql = self._type_clause(edge.types, "e.RELATIONSHIP_TYPE", params)
        sql = (
            "SELECT e.SOURCE_ID AS TARGET_ID, n.OWNER_PEER AS TARGET_PEER, "
            "e.RELATIONSHIP_TYPE AS REL_TYPE, e.PROPERTIES_JSON AS EDGE_PROPS, "
            "n.OWNER_PEER AS TARGET_OWNER, n.LABELS_JSON AS TARGET_LABELS, "
            "n.PROPERTIES_JSON AS TARGET_PROPS "
            "FROM FC_EDGES e INNER JOIN FC_NODES n ON e.SOURCE_ID = n.NODE_ID "
            "WHERE e.TARGET_ID = ? AND e.TARGET_PEER = ? "
            "AND n.OWNER_PEER = ?" + type_sql
        )
        output = []
        for row in self._execute(node, sql, params):
            labels = self._decode_json(row.get("TARGET_LABELS"), [])
            props = self._decode_json(row.get("TARGET_PROPS"), {})
            if not node_matches(props, labels, target):
                continue
            output.append({
                "target_id": row["TARGET_ID"],
                "target_peer": row["TARGET_PEER"],
                "target_props": props,
                "edge_props": self._decode_json(row.get("EDGE_PROPS"), {}),
                "rel_type": row["REL_TYPE"],
            })
        return output

    def _expand(self, node: GaianNode, node_id: str, edge: EdgePattern,
                target: NodePattern) -> list[dict[str, Any]]:
        output = []
        if edge.direction in ("out", "both"):
            output.extend(self._expand_out(node, node_id, edge, target))
        if edge.direction in ("in", "both"):
            output.extend(self._expand_in(node, node_id, edge, target))
        return output

    def _get_node(self, node: GaianNode, node_id: str):
        sql = (
            "SELECT LABELS_JSON, PROPERTIES_JSON FROM FC_NODES "
            "WHERE NODE_ID = ? AND OWNER_PEER = ?"
        )
        rows = self._execute(node, sql, [node_id, node.owner_peer])
        if not rows:
            return None
        labels = self._decode_json(rows[0]["LABELS_JSON"], [])
        props = self._decode_json(rows[0]["PROPERTIES_JSON"], {})
        return props | {"_labels": labels}

    def _dispatch(self, peer_id: str, method: str, args: tuple,
                  requester: str):
        node = self._node(peer_id, requester)
        if method == "match_start":
            return self._match_start(node, args[0])
        if method == "expand":
            return self._expand(node, args[0], args[1], args[2])
        if method == "get_node":
            return self._get_node(node, args[0])
        raise ValueError(f"Unsupported Gaian peer operation: {method!r}")

    def call(self, from_peer: str, to_peer: str, method: str, *args,
             requester: str = "public", ttl: int = 6):
        del from_peer, ttl
        return self._dispatch(to_peer, method, args, requester)

    def broadcast(self, from_peer: str, method: str, *args,
                  requester: str = "public", ttl: int = 4) -> Dict[str, Any]:
        del from_peer, ttl
        return {
            peer_id: self._dispatch(peer_id, method, args, requester)
            for peer_id in self.nodes
        }

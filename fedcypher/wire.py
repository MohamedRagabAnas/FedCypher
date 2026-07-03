"""JSON wire helpers for the remote peer RPC protocol."""

from dataclasses import asdict
from typing import Any, Dict

from .ast_nodes import EdgePattern, NodePattern


def node_pattern_to_dict(pattern: NodePattern) -> Dict[str, Any]:
    return asdict(pattern)


def node_pattern_from_dict(value: Dict[str, Any]) -> NodePattern:
    return NodePattern(
        variable=value["variable"],
        labels=list(value.get("labels", [])),
        props=dict(value.get("props", {})),
    )


def edge_pattern_to_dict(pattern: EdgePattern) -> Dict[str, Any]:
    return asdict(pattern)


def edge_pattern_from_dict(value: Dict[str, Any]) -> EdgePattern:
    return EdgePattern(
        variable=value.get("variable"),
        types=list(value.get("types", [])),
        direction=value.get("direction", "out"),
        props=dict(value.get("props", {})),
    )


def encode_rpc_arg(value: Any) -> Any:
    if isinstance(value, NodePattern):
        return {"__type__": "NodePattern", "value": node_pattern_to_dict(value)}
    if isinstance(value, EdgePattern):
        return {"__type__": "EdgePattern", "value": edge_pattern_to_dict(value)}
    return value


def decode_rpc_arg(value: Any) -> Any:
    if not isinstance(value, dict) or "__type__" not in value:
        return value
    if value["__type__"] == "NodePattern":
        return node_pattern_from_dict(value["value"])
    if value["__type__"] == "EdgePattern":
        return edge_pattern_from_dict(value["value"])
    raise ValueError(f"Unsupported RPC argument type: {value['__type__']}")

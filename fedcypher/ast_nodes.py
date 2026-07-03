"""
AST node definitions for the supported GQL/Cypher subset:

    MATCH (a:Label {k: v})-[:REL]->(b:Label2)-[:REL2]->(c)
    WHERE a.prop > 10 AND b.prop = 'x'
    RETURN a.name, b.name, r.weight
    ORDER BY a.name
    LIMIT 10
"""

from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any


@dataclass
class NodePattern:
    variable: str
    labels: List[str] = field(default_factory=list)
    props: Dict[str, Any] = field(default_factory=dict)


@dataclass
class EdgePattern:
    variable: Optional[str]
    types: List[str] = field(default_factory=list)
    direction: str = "out"  # "out": -[]->  "in": <-[]-  "both": -[]-
    props: Dict[str, Any] = field(default_factory=dict)


@dataclass
class PatternChain:
    """A node, then alternating (edge, node) pairs."""
    start: NodePattern
    hops: List[tuple] = field(default_factory=list)  # list of (EdgePattern, NodePattern)


@dataclass
class Condition:
    variable: str
    prop: str
    op: str  # =, !=, >, >=, <, <=, CONTAINS
    value: Any


@dataclass
class WhereClause:
    conditions: List[Condition] = field(default_factory=list)  # implicit AND


@dataclass
class ReturnItem:
    variable: str
    prop: Optional[str] = None
    alias: Optional[str] = None


@dataclass
class Query:
    pattern: PatternChain
    where: Optional[WhereClause]
    returns: List[ReturnItem]
    order_by: Optional[str] = None
    limit: Optional[int] = None

"""
A small, dependency-free tokenizer + recursive-descent parser for a
practical subset of Cypher / ISO GQL:

    MATCH (a:Person {city: 'Reading'})-[:FOLLOWS]->(b:Person)-[:FOLLOWS]->(c:Person)
    WHERE b.age > 21
    RETURN a.name, b.name, c.name
    ORDER BY a.name
    LIMIT 25

This is intentionally not a full GQL grammar -- it covers the
node/relationship pattern chains, equality/comparison predicates and
projections that are needed to demonstrate federated execution.
"""

import re
from typing import List, Any, Optional

from .ast_nodes import (
    NodePattern, EdgePattern, PatternChain, Condition,
    WhereClause, ReturnItem, Query,
)

TOKEN_SPEC = [
    ("WS", r"[ \t\r\n]+"),
    ("ARROW_R", r"-->|->"),
    ("ARROW_L", r"<--|<-"),
    ("DASH", r"-"),
    ("LBRACKET", r"\["),
    ("RBRACKET", r"\]"),
    ("LPAREN", r"\("),
    ("RPAREN", r"\)"),
    ("LBRACE", r"\{"),
    ("RBRACE", r"\}"),
    ("COLON", r":"),
    ("COMMA", r","),
    ("DOT", r"\."),
    ("OP", r"<>|!=|>=|<=|=|>|<"),
    ("STRING", r"'[^']*'|\"[^\"]*\""),
    ("NUMBER", r"-?\d+\.\d+|-?\d+"),
    ("KEYWORD", r"(?i:MATCH|WHERE|RETURN|ORDER BY|LIMIT|AND|OR|CONTAINS|AS)"),
    ("IDENT", r"[A-Za-z_][A-Za-z0-9_]*"),
]
MASTER_RE = re.compile("|".join(f"(?P<{n}>{p})" for n, p in TOKEN_SPEC))


class Token:
    __slots__ = ("kind", "value")

    def __init__(self, kind, value):
        self.kind = kind
        self.value = value

    def __repr__(self):
        return f"{self.kind}:{self.value!r}"


def tokenize(text: str) -> List[Token]:
    tokens = []
    pos = 0
    text_norm = re.sub(r"(?i)ORDER\s+BY", "ORDER BY", text)
    while pos < len(text_norm):
        m = MASTER_RE.match(text_norm, pos)
        if not m:
            raise SyntaxError(f"Unexpected character at {pos}: {text_norm[pos:pos+10]!r}")
        kind = m.lastgroup
        value = m.group()
        pos = m.end()
        if kind == "WS":
            continue
        if kind == "KEYWORD":
            value = value.upper()
        tokens.append(Token(kind, value))
    return tokens


class Parser:
    def __init__(self, tokens: List[Token]):
        self.tokens = tokens
        self.i = 0

    def peek(self) -> Optional[Token]:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def next(self) -> Token:
        tok = self.peek()
        if tok is None:
            raise SyntaxError("Unexpected end of query")
        self.i += 1
        return tok

    def expect(self, kind: str, value: Optional[str] = None) -> Token:
        tok = self.peek()
        if tok is None or tok.kind != kind or (value is not None and tok.value != value):
            raise SyntaxError(f"Expected {kind} {value!r}, got {tok}")
        return self.next()

    # ---- top level -----------------------------------------------------

    def parse_query(self) -> Query:
        self.expect("KEYWORD", "MATCH")
        pattern = self.parse_pattern_chain()

        where = None
        if self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "WHERE":
            self.next()
            where = self.parse_where()

        self.expect("KEYWORD", "RETURN")
        returns = self.parse_return_items()

        order_by = None
        if self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "ORDER BY":
            self.next()
            var = self.expect("IDENT").value
            if self.peek() and self.peek().kind == "DOT":
                self.next()
                prop = self.expect("IDENT").value
                order_by = f"{var}.{prop}"
            else:
                order_by = var

        limit = None
        if self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "LIMIT":
            self.next()
            limit = int(self.expect("NUMBER").value)

        return Query(pattern=pattern, where=where, returns=returns,
                     order_by=order_by, limit=limit)

    # ---- pattern --------------------------------------------------------

    def parse_pattern_chain(self) -> PatternChain:
        start = self.parse_node_pattern()
        hops = []
        while self.peek() and self.peek().kind in ("DASH", "ARROW_R", "ARROW_L"):
            edge = self.parse_edge_pattern()
            node = self.parse_node_pattern()
            hops.append((edge, node))
        return PatternChain(start=start, hops=hops)

    def parse_node_pattern(self) -> NodePattern:
        self.expect("LPAREN")
        variable = ""
        if self.peek() and self.peek().kind == "IDENT":
            variable = self.next().value
        labels = []
        while self.peek() and self.peek().kind == "COLON":
            self.next()
            labels.append(self.expect("IDENT").value)
        props = {}
        if self.peek() and self.peek().kind == "LBRACE":
            props = self.parse_prop_map()
        self.expect("RPAREN")
        return NodePattern(variable=variable or f"_n{id(self)}", labels=labels, props=props)

    def parse_edge_pattern(self) -> EdgePattern:
        direction = "out"
        # left side dash/arrow
        tok = self.next()
        if tok.kind == "ARROW_L":
            direction = "in"
            if self.peek() and self.peek().kind == "LBRACKET":
                return self._finish_edge(direction)
            return EdgePattern(variable=None, direction="in")
        # DASH or ARROW_R (rare "-->" without brackets is handled too)
        if tok.kind == "ARROW_R":
            return EdgePattern(variable=None, direction="out")

        variable = None
        types: List[str] = []
        props = {}
        if self.peek() and self.peek().kind == "LBRACKET":
            self.next()
            if self.peek() and self.peek().kind == "IDENT":
                variable = self.next().value
            while self.peek() and self.peek().kind == "COLON":
                self.next()
                types.append(self.expect("IDENT").value)
            if self.peek() and self.peek().kind == "LBRACE":
                props = self.parse_prop_map()
            self.expect("RBRACKET")

        nxt = self.next()  # closing DASH or ARROW_R
        if nxt.kind == "ARROW_R":
            direction = "out"
        elif nxt.kind == "DASH":
            direction = "both" if direction == "out" else direction
        return EdgePattern(variable=variable, types=types, direction=direction, props=props)

    def _finish_edge(self, direction) -> EdgePattern:
        variable = None
        types: List[str] = []
        props = {}
        self.next()  # LBRACKET
        if self.peek() and self.peek().kind == "IDENT":
            variable = self.next().value
        while self.peek() and self.peek().kind == "COLON":
            self.next()
            types.append(self.expect("IDENT").value)
        if self.peek() and self.peek().kind == "LBRACE":
            props = self.parse_prop_map()
        self.expect("RBRACKET")
        self.expect("DASH")
        return EdgePattern(variable=variable, types=types, direction=direction, props=props)

    def parse_prop_map(self) -> dict:
        self.expect("LBRACE")
        props = {}
        while self.peek() and self.peek().kind != "RBRACE":
            key = self.expect("IDENT").value
            self.expect("COLON")
            props[key] = self.parse_literal()
            if self.peek() and self.peek().kind == "COMMA":
                self.next()
        self.expect("RBRACE")
        return props

    def parse_literal(self) -> Any:
        tok = self.next()
        if tok.kind == "STRING":
            return tok.value[1:-1]
        if tok.kind == "NUMBER":
            return float(tok.value) if "." in tok.value else int(tok.value)
        if tok.kind == "IDENT" and tok.value.lower() in ("true", "false"):
            return tok.value.lower() == "true"
        raise SyntaxError(f"Expected literal, got {tok}")

    # ---- where ------------------------------------------------------------

    def parse_where(self) -> WhereClause:
        conditions = [self.parse_condition()]
        while self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "AND":
            self.next()
            conditions.append(self.parse_condition())
        return WhereClause(conditions=conditions)

    def parse_condition(self) -> Condition:
        variable = self.expect("IDENT").value
        self.expect("DOT")
        prop = self.expect("IDENT").value
        if self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "CONTAINS":
            self.next()
            op = "CONTAINS"
        else:
            op = self.expect("OP").value
        value = self.parse_literal()
        return Condition(variable=variable, prop=prop, op=op, value=value)

    # ---- return ------------------------------------------------------------

    def parse_return_items(self) -> List[ReturnItem]:
        items = [self.parse_return_item()]
        while self.peek() and self.peek().kind == "COMMA":
            self.next()
            items.append(self.parse_return_item())
        return items

    def parse_return_item(self) -> ReturnItem:
        variable = self.expect("IDENT").value
        prop = None
        if self.peek() and self.peek().kind == "DOT":
            self.next()
            prop = self.expect("IDENT").value
        alias = None
        if self.peek() and self.peek().kind == "KEYWORD" and self.peek().value == "AS":
            self.next()
            alias = self.expect("IDENT").value
        return ReturnItem(variable=variable, prop=prop, alias=alias)


def parse(query_text: str) -> Query:
    return Parser(tokenize(query_text)).parse_query()

"""Load real Solid HTTP resources into a peer's property-graph projection.

Solid remains the authoritative resource server. RDF resources are projected
with a small, documented mapping; native property-graph JSON resources are
also accepted for experiments where the graph representation itself is kept
inside a Pod. Resources are fetched over HTTP, so Pod WAC/ACP applies to the
fetch. This initial adapter intentionally supports public reads only.
"""

from dataclasses import dataclass, field
import base64
import json
from pathlib import Path
import subprocess
from typing import Any, Dict, Iterable, Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .peer import Peer


class SolidResourceError(RuntimeError):
    pass


@dataclass
class SolidResourceClient:
    timeout: float = 15.0
    auth_helper: Optional[str] = None
    credentials_path: Optional[str] = None
    expected_webid: Optional[str] = None

    def get(self, url: str, accept: str) -> tuple[bytes, str]:
        if self.auth_helper:
            return self._authenticated_get(url, accept)
        request = Request(url, headers={"Accept": accept}, method="GET")
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return response.read(), response.headers.get("Content-Type", "")
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise SolidResourceError(
                    f"{url} is private (HTTP {exc.code}). The public-resource "
                    "adapter does not impersonate a WebID; use public benchmark "
                    "resources until Solid-OIDC delegation is configured."
                ) from exc
            raise SolidResourceError(f"GET {url} failed with HTTP {exc.code}") from exc
        except URLError as exc:
            hint = ""
            if isinstance(exc.reason, ConnectionRefusedError):
                hint = " (start the configured Solid server or correct the resource URL)"
            raise SolidResourceError(f"GET {url} failed: {exc.reason}{hint}") from exc

    def _authenticated_get(self, url: str, accept: str) -> tuple[bytes, str]:
        if not self.credentials_path or not self.expected_webid:
            raise SolidResourceError("Authenticated Solid fetch configuration is incomplete")
        command = [
            "node", self.auth_helper,
            "--credentials", self.credentials_path,
            "--url", url,
            "--accept", accept,
        ]
        try:
            completed = subprocess.run(
                command, capture_output=True, text=True,
                timeout=max(self.timeout, 30), check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SolidResourceError(f"Authenticated GET {url} failed: {exc}") from exc
        if completed.returncode != 0:
            detail = completed.stderr.strip() or "authentication helper failed"
            raise SolidResourceError(f"Authenticated GET {url} failed: {detail}")
        try:
            payload = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            raise SolidResourceError("Authentication helper returned invalid JSON") from exc
        if payload.get("webId") != self.expected_webid:
            raise SolidResourceError(
                f"Expected authenticated WebID {self.expected_webid!r}, "
                f"received {payload.get('webId')!r}"
            )
        if not payload.get("ok"):
            raise SolidResourceError(
                f"Authenticated GET {url} returned HTTP {payload.get('status')}"
            )
        return base64.b64decode(payload["body"]), payload.get("contentType", "")

    def get_json(self, url: str) -> Any:
        raw, _ = self.get(url, "application/json, application/ld+json;q=0.9")
        return json.loads(raw)


@dataclass
class OwnerResolver:
    """Resolve node IRIs using the longest configured Pod URL prefix."""

    owner_prefixes: Mapping[str, Iterable[str]] = field(default_factory=dict)

    def resolve(self, node_id: str) -> Optional[str]:
        candidates = (
            (prefix, peer_id)
            for peer_id, prefixes in self.owner_prefixes.items()
            for prefix in prefixes
            if node_id.startswith(prefix)
        )
        best = max(candidates, key=lambda item: len(item[0]), default=None)
        return best[1] if best else None


def _term_name(value: str, aliases: Mapping[str, str]) -> str:
    if value in aliases:
        return aliases[value]
    trimmed = value.rstrip("/#")
    return trimmed.rsplit("#", 1)[-1].rsplit("/", 1)[-1]


def _literal_value(value):
    converted = value.toPython()
    if converted is value:
        return str(value)
    if converted is None or isinstance(converted, (str, int, float, bool)):
        return converted
    if hasattr(converted, "isoformat"):
        return converted.isoformat()
    # Decimal and other RDF datatype values must remain JSON-safe on the
    # adapter wire protocol while preserving their lexical value.
    if not isinstance(converted, (list, dict)):
        return str(converted)
    return converted


def _put_property(props: Dict[str, Any], key: str, value: Any):
    if key not in props:
        props[key] = value
    elif isinstance(props[key], list):
        props[key].append(value)
    else:
        props[key] = [props[key], value]


def project_rdf_resources(peer: Peer, urls: Iterable[str], resolver: OwnerResolver,
                          aliases: Mapping[str, str] | None = None,
                          edge_resource_rules: Iterable[Mapping[str, Any]] | None = None,
                          client: SolidResourceClient | None = None):
    """Fetch RDF documents and add their deterministic property-graph view."""
    try:
        from rdflib import BNode, Graph, Literal, RDF, URIRef
    except ImportError as exc:
        raise RuntimeError("RDF projection requires: python -m pip install rdflib") from exc

    aliases = aliases or {}
    edge_resource_rules = list(edge_resource_rules or [])
    client = client or SolidResourceClient()
    graph = Graph()
    for url in urls:
        raw, content_type = client.get(
            url,
            "text/turtle, application/ld+json;q=0.9, "
            "application/n-triples;q=0.8, application/rdf+xml;q=0.7",
        )
        media_type = content_type.split(";", 1)[0].strip()
        formats = {
            "text/turtle": "turtle",
            "application/ld+json": "json-ld",
            "application/n-triples": "nt",
            "application/rdf+xml": "xml",
        }
        graph.parse(data=raw, format=formats.get(media_type), publicID=url)

    def matching_rule(predicate) -> Optional[Mapping[str, Any]]:
        iri = str(predicate)
        name = _term_name(iri, aliases)
        for rule in edge_resource_rules:
            if rule.get("predicate") == iri or rule.get("predicate_name") == name:
                return rule
        return None

    relationship_nodes = {
        obj
        for subject, predicate, obj in graph
        if matching_rule(predicate) is not None
    }
    subjects = set(graph.subjects()) - relationship_nodes
    local_ids = {str(subject) for subject in subjects}
    for subject in subjects:
        node_id = str(subject)
        labels = [
            _term_name(str(obj), aliases)
            for obj in graph.objects(subject, RDF.type)
            if isinstance(obj, URIRef)
        ]
        props: Dict[str, Any] = {}
        for predicate, obj in graph.predicate_objects(subject):
            if predicate == RDF.type or not isinstance(obj, Literal):
                continue
            _put_property(props, _term_name(str(predicate), aliases), _literal_value(obj))
        peer.add_node(node_id, labels, props)

    for subject, predicate, obj in graph:
        if predicate == RDF.type or not isinstance(obj, (URIRef, BNode)):
            continue
        source_id, target_id = str(subject), str(obj)
        rule = matching_rule(predicate)
        edge_props: Dict[str, Any] = {}
        if rule is not None:
            target = None
            for candidate_predicate, candidate_object in graph.predicate_objects(obj):
                candidate_name = _term_name(str(candidate_predicate), aliases)
                if (
                    rule.get("target_predicate") == str(candidate_predicate)
                    or rule.get("target_predicate_name") == candidate_name
                ):
                    target = candidate_object
                    continue
                if isinstance(candidate_object, Literal):
                    key = rule.get("property_aliases", {}).get(
                        str(candidate_predicate), candidate_name
                    )
                    _put_property(edge_props, key, _literal_value(candidate_object))
            if not isinstance(target, (URIRef, BNode)):
                continue
            target_id = str(target)
            rel_type = rule.get("type") or _term_name(str(predicate), aliases)
        else:
            rel_type = _term_name(str(predicate), aliases)
        if target_id in local_ids:
            peer.add_local_edge(source_id, rel_type, target_id, edge_props)
            continue
        target_peer = resolver.resolve(target_id)
        if target_peer:
            peer.add_remote_edge(source_id, rel_type, target_id, target_peer, edge_props)


def load_property_graph(peer: Peer, document: Mapping[str, Any],
                        resolver: OwnerResolver):
    """Load the portable property-graph JSON representation documented below."""
    local_ids = set()
    for node in document.get("nodes", []):
        node_id = str(node["id"])
        local_ids.add(node_id)
        peer.add_node(node_id, list(node.get("labels", [])), dict(node.get("props", {})))
    for edge in document.get("edges", []):
        source, target = str(edge["source"]), str(edge["target"])
        rel_type = edge["type"]
        props = dict(edge.get("props", {}))
        if target in local_ids:
            peer.add_local_edge(source, rel_type, target, props)
        else:
            target_peer = edge.get("target_peer") or resolver.resolve(target)
            if not target_peer:
                raise ValueError(f"No owning peer is known for remote node {target!r}")
            peer.add_remote_edge(source, rel_type, target, target_peer, props)


def load_peer_from_config(config: Mapping[str, Any],
                          client: SolidResourceClient | None = None) -> Peer:
    """Build a Peer from inline and/or HTTP-hosted graph resources.

    Configuration keys:
      ``peer_id`` (required), ``owner_prefixes``, ``term_aliases``,
      ``solid_rdf_resources``, ``property_graph_resources``, ``query_source``
      (``all``, ``rdf``, or ``property_graph``), and ``graph``.
    """
    backend = config.get("graph_backend", "networkx")
    if backend == "networkx":
        peer = Peer(peer_id=config["peer_id"])
    elif backend == "ladybug":
        from .ladybug_peer import LadybugPeer
        peer = LadybugPeer(
            peer_id=config["peer_id"],
            database_path=config.get(
                "ladybug_database", ":memory:"
            ),
            reset=bool(config.get("reset_graph_on_start", True)),
        )
    else:
        raise ValueError(f"Unsupported graph_backend: {backend!r}")
    resolver = OwnerResolver(config.get("owner_prefixes", {}))
    if client is None:
        auth = config.get("solid_auth")
        if auth:
            client = SolidResourceClient(
                timeout=float(config.get("timeout", 15)),
                auth_helper=str(Path(auth["helper"]).resolve()),
                credentials_path=str(Path(auth["credentials"]).resolve()),
                expected_webid=auth["webid"],
            )
        else:
            client = SolidResourceClient(timeout=float(config.get("timeout", 15)))

    query_source = config.get("query_source", "all")
    if query_source not in {"all", "rdf", "property_graph"}:
        raise ValueError(f"Unsupported query_source: {query_source!r}")

    rdf_urls = config.get("solid_rdf_resources", [])
    if rdf_urls and query_source in {"all", "rdf"}:
        project_rdf_resources(
            peer, rdf_urls, resolver, config.get("term_aliases", {}),
            config.get("edge_resource_rules", []), client,
        )
    if query_source in {"all", "property_graph"}:
        for url in config.get("property_graph_resources", []):
            load_property_graph(peer, client.get_json(url), resolver)
    if "graph" in config and query_source in {"all", "property_graph"}:
        load_property_graph(peer, config["graph"], resolver)
    return peer

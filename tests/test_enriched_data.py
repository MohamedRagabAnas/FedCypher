import json
from pathlib import Path
from urllib.parse import urlparse

from fedcypher import Network, execute_query
from fedcypher.ladybug_peer import LadybugPeer
from fedcypher.solid import SolidResourceClient, load_peer_from_config


ROOT = Path(__file__).parent.parent


class LocalSeedClient(SolidResourceClient):
    def get(self, url, accept):
        parts = Path(urlparse(url).path).parts
        # /alice/public/medical.ttl -> solid/seed/alice/medical.ttl
        path = ROOT / "solid" / "seed" / parts[1] / parts[-1]
        content_type = "application/json" if path.suffix == ".json" else "text/turtle"
        return path.read_bytes(), content_type


def build_enriched_federation(query_source="property_graph", backend="networkx", database_dir=None):
    peers = []
    for name in ("alice", "bob"):
        config = json.loads((ROOT / "examples" / f"adapter-{name}.json").read_text())
        config["query_source"] = query_source
        config["graph_backend"] = backend
        if backend == "ladybug":
            config["ladybug_database"] = str(database_dir / f"{name}-{query_source}.lbug")
        peers.append(load_peer_from_config(config, client=LocalSeedClient()))
    network = Network()
    for peer in peers:
        network.register(peer)
    network.link("pod-alice", "pod-bob")
    return network


def run_example(network, name):
    query = (ROOT / "examples" / "queries" / name).read_text()
    return execute_query(network, "pod-alice", query).rows


def test_health_and_activity_queries_return_expected_rows():
    network = build_enriched_federation()
    assert run_example(network, "high-step-days.cypher") == [
        {"person": "Alice", "date": "2026-07-01", "steps": 10420},
        {"person": "Bob", "date": "2026-07-02", "steps": 12450},
    ]
    assert run_example(network, "elevated-resting-heart-rate.cypher") == [
        {"person": "Alice", "heart_rate": 84, "unit": "bpm"},
    ]
    assert run_example(network, "medications.cypher") == [
        {"person": "Alice", "medication": "Metformin", "dose": "500 mg", "frequency": "twice daily"},
        {"person": "Bob", "medication": "Atorvastatin", "dose": "20 mg", "frequency": "once daily"},
    ]


def test_cross_pod_friend_activity_query():
    network = build_enriched_federation()
    assert run_example(network, "friend-high-step-days.cypher") == [
        {"person": "Alice", "friend": "Bob", "date": "2026-07-02", "steps": 12450},
    ]


def test_rdf_and_property_graph_views_answer_queries_equivalently():
    rdf_network = build_enriched_federation("rdf")
    property_graph_network = build_enriched_federation("property_graph")
    for name in (
        "high-step-days.cypher",
        "elevated-resting-heart-rate.cypher",
        "medications.cypher",
        "medical-conditions.cypher",
        "blood-type.cypher",
        "friend-high-step-days.cypher",
    ):
        assert run_example(property_graph_network, name) == run_example(rdf_network, name), name


def test_ladybug_and_networkx_backends_answer_queries_equivalently(tmp_path):
    networkx_network = build_enriched_federation("property_graph", "networkx")
    ladybug_network = build_enriched_federation("property_graph", "ladybug", tmp_path)
    for name in (
        "high-step-days.cypher",
        "elevated-resting-heart-rate.cypher",
        "medications.cypher",
        "medical-conditions.cypher",
        "blood-type.cypher",
        "friend-high-step-days.cypher",
    ):
        assert run_example(ladybug_network, name) == run_example(networkx_network, name), name


def test_ladybug_privacy_mode_creates_no_database_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    peer = LadybugPeer("private-pod")
    peer.add_node("person", ["Person"], {"name": "Private"})
    assert peer.database_path == ":memory:"
    assert list(tmp_path.iterdir()) == []

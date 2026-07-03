import pytest

from fedcypher import GaianNetwork, execute_query
from fedcypher.gaian_network import GaianNode


RESEARCHER = "https://researcher.example/profile#me"


def _nodes():
    return {
        peer: GaianNode(
            peer_id=peer,
            jdbc_url="jdbc:derby://localhost:6414/gaiandb",
            owner_peer=peer,
            authenticated_requester=RESEARCHER,
        )
        for peer in ("pod-alice", "pod-bob")
    }


def test_cypher_is_routed_as_prepared_gaian_sql_across_nodes():
    calls = []

    def execute(node, sql, params):
        calls.append((node.peer_id, sql, list(params)))
        if "FROM FC_NODES WHERE" in sql:
            props = (
                '{"firstName":"Alice"}' if node.peer_id == "pod-alice"
                else '{"firstName":"Bob"}'
            )
            return [{
                "NODE_ID": node.peer_id + "-person",
                "OWNER_PEER": node.peer_id,
                "LABELS_JSON": '["Person"]',
                "PROPERTIES_JSON": props,
            }]
        if "FROM FC_EDGES e" in sql and node.peer_id == "pod-alice":
            return [{
                "TARGET_ID": "pod-bob-person",
                "TARGET_PEER": "pod-bob",
                "REL_TYPE": "KNOWS",
                "EDGE_PROPS": "{}",
                "TARGET_OWNER": "pod-bob",
                "TARGET_LABELS": '["Person"]',
                "TARGET_PROPS": '{"firstName":"Bob"}',
            }]
        if "FROM FC_EDGES e" in sql:
            return []
        if "WHERE NODE_ID = ? AND OWNER_PEER = ?" in sql:
            return [{
                "LABELS_JSON": '["Person"]',
                "PROPERTIES_JSON": '{"firstName":"Bob"}',
            }]
        raise AssertionError(sql)

    network = GaianNetwork(_nodes(), execute)
    result = execute_query(
        network, "pod-alice",
        "MATCH (a:Person)-[:KNOWS]->(b:Person) "
        "RETURN a.firstName, b.firstName",
        requester=RESEARCHER,
    )

    assert result.rows == [{"a.firstName": "Alice", "b.firstName": "Bob"}]
    assert any("FROM FC_NODES" in sql for _, sql, _ in calls)
    assert any("FROM FC_EDGES" in sql for _, sql, _ in calls)
    assert any("WHERE NODE_ID = ?" in sql for _, sql, _ in calls)
    assert all("Alice" not in sql and "Bob" not in sql for _, sql, _ in calls)


def test_gaian_route_rejects_webid_outside_fixed_security_context():
    network = GaianNetwork(_nodes(), lambda node, sql, params: [])
    with pytest.raises(PermissionError, match="does not match Gaian node"):
        execute_query(
            network, "pod-alice", "MATCH (n) RETURN n",
            requester="https://stranger.example/profile#me",
        )

import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from fedcypher.parser import parse
from fedcypher import Peer, Network, execute_query


def test_parser_basic():
    q = parse("""
        MATCH (a:Person {city: 'Reading'})-[:FOLLOWS]->(b:Person)
        WHERE a.age > 20
        RETURN a.name, b.name AS bname
        ORDER BY a.name
        LIMIT 5
    """)
    assert q.pattern.start.variable == "a"
    assert q.pattern.start.labels == ["Person"]
    assert q.pattern.start.props == {"city": "Reading"}
    assert len(q.pattern.hops) == 1
    assert q.pattern.hops[0][0].types == ["FOLLOWS"]
    assert q.where.conditions[0].op == ">"
    assert q.returns[1].alias == "bname"
    assert q.limit == 5


def _build_two_peer_federation():
    p0, p1 = Peer(peer_id="p0"), Peer(peer_id="p1")
    net = Network()
    net.register(p0)
    net.register(p1)
    net.link("p0", "p1")

    p0.add_node("x1", ["Person"], {"name": "X1", "age": 30})
    p1.add_node("y1", ["Person"], {"name": "Y1", "age": 40})
    p1.add_node("y2", ["Person"], {"name": "Y2", "age": 20})

    p0.add_remote_edge("x1", "KNOWS", "y1", "p1")
    p1.add_local_edge("y1", "KNOWS", "y2")
    return net


def test_federated_two_hop_matches_expected():
    net = _build_two_peer_federation()
    result = execute_query(
        net, "p0",
        "MATCH (a)-[:KNOWS]->(b)-[:KNOWS]->(c) WHERE a.age > 25 RETURN a.name, b.name, c.name",
    )
    assert result.rows == [{"a.name": "X1", "b.name": "Y1", "c.name": "Y2"}]


def test_where_filters_out_everything():
    net = _build_two_peer_federation()
    result = execute_query(
        net, "p0",
        "MATCH (a)-[:KNOWS]->(b) WHERE a.age > 1000 RETURN a.name",
    )
    assert result.rows == []


def test_cross_shard_message_overhead_is_tracked():
    net = _build_two_peer_federation()
    result = execute_query(
        net, "p0",
        "MATCH (a)-[:KNOWS]->(b) RETURN a.name, b.name",
    )
    assert result.stats.messages > 0
    assert "p1" in result.stats.peers_contacted


def test_acl_hides_ungranted_data_without_erroring():
    from fedcypher.access_control import AccessControlList, PUBLIC

    p0, p1 = Peer(peer_id="p0"), Peer(peer_id="p1")
    net = Network()
    net.register(p0)
    net.register(p1)
    net.link("p0", "p1")

    p0.add_node("secret", ["Person"], {"name": "Secret"})
    acl = AccessControlList(owner="https://owner.example/profile#me")
    acl.grant(grantee="https://friend.example/profile#me", node_ids={"secret"})
    p0.acl = acl  # no PUBLIC grant issued

    r1 = execute_query(net, "p0", "MATCH (a:Person) RETURN a.name",
                        requester="https://friend.example/profile#me")
    assert r1.rows == [{"a.name": "Secret"}]

    r2 = execute_query(net, "p0", "MATCH (a:Person) RETURN a.name", requester=PUBLIC)
    assert r2.rows == []  # no error, just nothing granted


if __name__ == "__main__":
    test_parser_basic()
    test_federated_two_hop_matches_expected()
    test_where_filters_out_everything()
    test_cross_shard_message_overhead_is_tracked()
    test_acl_hides_ungranted_data_without_erroring()
    print("All tests passed.")

"""
Demo: a small social graph, sharded (partitioned) across three autonomous
peers by a simple hash of the node id, connected in a partial-mesh gossip
overlay (not a full mesh -- p1 and p3 are NOT direct neighbors, so a
query touching both must be routed via p2, showing multi-hop RPC routing).

Run:  python demo.py
"""

import hashlib
from fedcypher import Peer, Network, execute_query
from fedcypher.access_control import AccessControlList, PUBLIC

ALICE_WEBID = "https://alice.pod.example/profile#me"
RESEARCHER_WEBID = "https://researcher.example/profile#me"
STRANGER_WEBID = "https://stranger.example/profile#me"


def shard_for(node_id: str, n_shards: int = 3) -> int:
    h = hashlib.sha256(node_id.encode()).hexdigest()
    return int(h, 16) % n_shards


PEOPLE = [
    ("alice", "Person", {"name": "Alice", "age": 29, "city": "Reading"}),
    ("bob", "Person", {"name": "Bob", "age": 34, "city": "London"}),
    ("carol", "Person", {"name": "Carol", "age": 22, "city": "Reading"}),
    ("dave", "Person", {"name": "Dave", "age": 41, "city": "Oxford"}),
    ("erin", "Person", {"name": "Erin", "age": 27, "city": "London"}),
    ("frank", "Person", {"name": "Frank", "age": 31, "city": "Bristol"}),
]

FOLLOWS = [
    ("alice", "bob"), ("alice", "carol"), ("bob", "dave"),
    ("carol", "erin"), ("dave", "frank"), ("erin", "frank"),
    ("frank", "alice"), ("bob", "erin"),
]


def build_federation():
    peers = {i: Peer(peer_id=f"peer{i}") for i in range(3)}
    net = Network()
    for p in peers.values():
        net.register(p)

    # partial mesh: peer0-peer1, peer1-peer2 linked; peer0<->peer2 NOT
    # directly linked, forcing multi-hop routing through peer1.
    net.link("peer0", "peer1")
    net.link("peer1", "peer2")

    owner_of = {}
    for node_id, label, props in PEOPLE:
        shard = shard_for(node_id)
        owner_of[node_id] = f"peer{shard}"
        peers[shard].add_node(node_id, labels=[label], props=props)

    for src, dst in FOLLOWS:
        src_peer = owner_of[src]
        dst_peer = owner_of[dst]
        src_shard = int(src_peer[-1])
        if src_peer == dst_peer:
            peers[src_shard].add_local_edge(src, "FOLLOWS", dst, props={"since": 2023})
        else:
            peers[src_shard].add_remote_edge(src, "FOLLOWS", dst, dst_peer, props={"since": 2023})

    return net, owner_of


def main():
    net, owner_of = build_federation()

    print("=== Shard placement ===")
    for node_id, peer_id in owner_of.items():
        print(f"  {node_id:8s} -> {peer_id}")
    print()

    query = """
    MATCH (a:Person)-[:FOLLOWS]->(b:Person)
    WHERE a.city = 'Reading'
    RETURN a.name AS follower, b.name AS followed, b.city AS followed_city
    ORDER BY follower
    """
    print("=== Query ===")
    print(query.strip())
    print()

    result = execute_query(net, entry_peer="peer0", query_text=query, ttl=4)

    print("=== Results ===")
    for row in result.rows:
        print(" ", row)
    print()
    print("=== Federation stats ===")
    print(f"  peers contacted   : {sorted(result.stats.peers_contacted)}")
    print(f"  network messages  : {result.stats.messages}")
    print(f"  bindings per hop  : {result.stats.bindings_after_each_hop}")

    print()
    print("=== Two-hop query spanning the non-adjacent peer0 <-> peer2 link ===")
    query2 = """
    MATCH (a:Person)-[:FOLLOWS]->(b:Person)-[:FOLLOWS]->(c:Person)
    WHERE a.age > 25
    RETURN a.name AS a_name, b.name AS b_name, c.name AS c_name
    """
    print(query2.strip())
    result2 = execute_query(net, entry_peer="peer0", query_text=query2, ttl=4)
    for row in result2.rows:
        print(" ", row)
    print(f"  peers contacted   : {sorted(result2.stats.peers_contacted)}")
    print(f"  network messages  : {result2.stats.messages}")


if __name__ == "__main__":
    main()

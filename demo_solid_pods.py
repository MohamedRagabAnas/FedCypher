"""
Demo 2: personal knowledge graphs, one per Solid Pod / peer, with explicit
WAC/ACP-style access grants -- the scenario from the follow-up design
question: "Solid Pods for personal KGs + a GaianDB-style overlay for
routing; only search parties with explicit access get results."

Differences from demo.py:
  * One peer == one person's pod (their own personal KG), not a hashed
    shard shared by several people -- this matches how Solid actually
    partitions data (by individual, not by a federation-chosen hash).
  * Peers are linked in a ring, so every cross-pod query needs multi-hop
    routing (GaianDB's own connectivity model is similarly "not fully
    meshed" -- it forms and maintains a bounded number of connections
    per node and routes through them).
  * Alice's pod carries an explicit AccessControlList: only Alice herself
    and a named researcher WebID may read her node; everyone else
    (including "public", the default identity for an unauthenticated
    search party) gets nothing back for her data -- without an error,
    matching how a Solid Pod server avoids confirming a resource's
    existence to an unauthorized agent.

Run: python demo_solid_pods.py
"""

from fedcypher import Peer, Network, execute_query
from fedcypher.access_control import AccessControlList, PUBLIC

ALICE_WEBID = "https://alice.pod.example/profile#me"
RESEARCHER_WEBID = "https://researcher.example/profile#me"
STRANGER_WEBID = "https://stranger.example/profile#me"  # unauthenticated / no grant

PEOPLE = {
    "alice": {"name": "Alice", "age": 29, "city": "Reading"},
    "bob":   {"name": "Bob", "age": 34, "city": "London"},
    "carol": {"name": "Carol", "age": 22, "city": "Reading"},
    "dave":  {"name": "Dave", "age": 41, "city": "Oxford"},
    "erin":  {"name": "Erin", "age": 27, "city": "London"},
    "frank": {"name": "Frank", "age": 31, "city": "Bristol"},
}
FOLLOWS = [
    ("alice", "bob"), ("alice", "carol"), ("bob", "dave"),
    ("carol", "erin"), ("dave", "frank"), ("erin", "frank"), ("frank", "alice"),
]


def build_personal_pod_federation():
    peers = {pid: Peer(peer_id=f"pod-{pid}") for pid in PEOPLE}
    net = Network()
    for p in peers.values():
        net.register(p)

    # Ring overlay: each pod only gossips with its two ring neighbors --
    # analogous to GaianDB nodes maintaining a bounded connection set
    # rather than a full mesh, and to the P2P overlays it draws from.
    order = list(PEOPLE.keys())
    for i, pid in enumerate(order):
        nxt = order[(i + 1) % len(order)]
        net.link(f"pod-{pid}", f"pod-{nxt}")

    for pid, props in PEOPLE.items():
        peers[pid].add_node(pid, labels=["Person"], props=props)

    for src, dst in FOLLOWS:
        peers[src].add_remote_edge(src, "FOLLOWS", dst, f"pod-{dst}", props={"since": 2023})

    # --- Alice's explicit access grants (her pod, her rules) -----------------
    alice_acl = AccessControlList(owner=ALICE_WEBID)
    alice_acl.grant(grantee=RESEARCHER_WEBID, node_ids={"alice"})  # explicit, named grant
    # No PUBLIC grant issued -> unauthenticated / unlisted requesters get nothing.
    peers["alice"].acl = alice_acl

    # Everyone else's pod: open to any search party for this demo, to isolate
    # the effect of Alice's restriction in the results below.
    for pid in PEOPLE:
        if pid == "alice":
            continue
        acl = AccessControlList(owner=f"https://{pid}.pod.example/profile#me")
        acl.grant(grantee=PUBLIC)
        peers[pid].acl = acl

    return net


def run_as(net, requester_label, requester_webid):
    query = """
    MATCH (a:Person)-[:FOLLOWS]->(b:Person)
    RETURN a.name AS follower, b.name AS followed
    ORDER BY follower
    """
    result = execute_query(net, entry_peer="pod-bob", query_text=query,
                            requester=requester_webid, ttl=6)
    print(f"=== Query as {requester_label} ({requester_webid}) ===")
    if not result.rows:
        print("  (no rows -- either no grants matched, or nothing to see)")
    for row in result.rows:
        print(" ", row)
    print(f"  messages: {result.stats.messages}, peers contacted: {sorted(result.stats.peers_contacted)}")
    print()


def main():
    net = build_personal_pod_federation()
    print("One pod per person; Alice's pod grants read access only to herself")
    print("and to RESEARCHER_WEBID. Every other pod is open to any requester.\n")

    run_as(net, "Alice herself", ALICE_WEBID)
    run_as(net, "the named researcher", RESEARCHER_WEBID)
    run_as(net, "an unauthenticated stranger", STRANGER_WEBID)
    run_as(net, "public (no WebID presented)", PUBLIC)


if __name__ == "__main__":
    main()

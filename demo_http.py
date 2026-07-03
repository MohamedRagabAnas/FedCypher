"""End-to-end demo using actual HTTP requests between two graph adapters."""

from threading import Thread

from fedcypher import HttpNetwork, Peer, execute_query
from fedcypher.adapter_server import create_server


def main():
    alice = Peer("pod-alice")
    bob = Peer("pod-bob")
    alice.add_node("https://pods.example/alice#me", ["Person"], {"name": "Alice"})
    bob.add_node("https://pods.example/bob#me", ["Person"], {"name": "Bob"})
    alice.add_remote_edge(
        "https://pods.example/alice#me", "KNOWS",
        "https://pods.example/bob#me", "pod-bob",
    )

    servers = [create_server(alice), create_server(bob)]
    threads = [Thread(target=server.serve_forever, daemon=True) for server in servers]
    for thread in threads:
        thread.start()
    try:
        endpoints = {
            peer.peer_id: f"http://127.0.0.1:{server.server_port}"
            for peer, server in zip((alice, bob), servers)
        }
        result = execute_query(
            HttpNetwork(endpoints), "pod-alice",
            "MATCH (a:Person)-[:KNOWS]->(b:Person) "
            "RETURN a.name, b.name",
        )
        print("Rows:", result.rows)
        print("Actual HTTP requests:", result.stats.messages)
        print("Bytes sent/received:", result.stats.bytes_sent, result.stats.bytes_received)
    finally:
        for server in servers:
            server.shutdown()
        for thread in threads:
            thread.join(timeout=2)
        for server in servers:
            server.server_close()


if __name__ == "__main__":
    main()

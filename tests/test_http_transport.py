from threading import Thread
import pytest

from fedcypher import HttpNetwork, Peer, execute_query
from fedcypher.adapter_server import create_server


def test_query_crosses_real_http_adapters():
    p0, p1 = Peer("p0"), Peer("p1")
    p0.add_node("a", ["Person"], {"name": "Alice"})
    p1.add_node("b", ["Person"], {"name": "Bob"})
    p0.add_remote_edge("a", "KNOWS", "b", "p1")
    servers = [create_server(p0), create_server(p1)]
    threads = [Thread(target=s.serve_forever, daemon=True) for s in servers]
    for thread in threads:
        thread.start()
    try:
        network = HttpNetwork({
            "p0": f"http://127.0.0.1:{servers[0].server_port}",
            "p1": f"http://127.0.0.1:{servers[1].server_port}",
        })
        result = execute_query(
            network, "p0",
            "MATCH (a:Person)-[:KNOWS]->(b:Person) RETURN a.name, b.name",
        )
        assert result.rows == [{"a.name": "Alice", "b.name": "Bob"}]
        # 2 start-pattern requests, 2 expansions, and 1 remote-node resolve.
        assert result.stats.messages == 5
        assert result.stats.bytes_sent > 0
        assert result.stats.bytes_received > 0
    finally:
        for server in servers:
            server.shutdown()
        for thread in threads:
            thread.join(timeout=2)
        for server in servers:
            server.server_close()


def test_adapter_rejects_requester_outside_authenticated_context():
    peer = Peer("private")
    peer.add_node("secret", ["Person"], {"name": "Secret"})
    webid = "https://researcher.example/profile#me"
    server = create_server(
        peer, service_token="adapter-secret", authenticated_requester=webid
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint = f"http://127.0.0.1:{server.server_port}"
        unauthorized = HttpNetwork({"private": endpoint}, service_token="adapter-secret")
        with pytest.raises(ConnectionError, match="HTTP 403"):
            execute_query(unauthorized, "private", "MATCH (a) RETURN a.name")

        authorized = HttpNetwork({"private": endpoint}, service_token="adapter-secret")
        result = execute_query(
            authorized, "private", "MATCH (a) RETURN a.name", requester=webid
        )
        assert result.rows == [{"a.name": "Secret"}]
    finally:
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()

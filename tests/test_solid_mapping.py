from fedcypher.solid import OwnerResolver, SolidResourceClient, project_rdf_resources
from fedcypher import Peer
from fedcypher.ast_nodes import NodePattern


class FakeSolidClient(SolidResourceClient):
    documents = {
        "https://pods.example/alice/social.ttl": b"""
            @prefix foaf: <http://xmlns.com/foaf/0.1/> .
            <https://pods.example/alice/#me> a foaf:Person ;
                foaf:name "Alice" ;
                foaf:knows <https://pods.example/bob/#me> .
        """,
        "https://pods.example/bob/social.ttl": b"""
            @prefix foaf: <http://xmlns.com/foaf/0.1/> .
            <https://pods.example/bob/#me> a foaf:Person ; foaf:name "Bob" .
        """,
    }

    def get(self, url, accept):
        return self.documents[url], "text/turtle"


ALIASES = {
    "http://xmlns.com/foaf/0.1/Person": "Person",
    "http://xmlns.com/foaf/0.1/name": "name",
    "http://xmlns.com/foaf/0.1/knows": "KNOWS",
}


def test_rdf_documents_project_to_cross_pod_property_graph():
    resolver = OwnerResolver({
        "alice": ["https://pods.example/alice/"],
        "bob": ["https://pods.example/bob/"],
    })
    alice = Peer("alice")
    project_rdf_resources(
        alice, ["https://pods.example/alice/social.ttl"],
        resolver, ALIASES, client=FakeSolidClient(),
    )
    match = alice.match_start(NodePattern("a", ["Person"], {"name": "Alice"}))
    assert len(match) == 1
    assert alice.remote_edges["https://pods.example/alice/#me"][0][2] == "bob"


def test_ldbc_relationship_resource_collapses_to_property_edge():
    class LdbcClient(SolidResourceClient):
        def get(self, url, accept):
            return b"""
                @prefix sn: <http://example.test/snb/> .
                <https://pods.example/alice/#me> a sn:Person ;
                    sn:firstName "Alice" ; sn:knows _:relationship .
                _:relationship sn:hasPerson <https://pods.example/bob/#me> ;
                    sn:creationDate "2024-01-01T00:00:00Z"^^<http://www.w3.org/2001/XMLSchema#dateTime> .
            """, "text/turtle"

    peer = Peer("alice")
    resolver = OwnerResolver({"bob": ["https://pods.example/bob/"]})
    project_rdf_resources(
        peer, ["https://pods.example/alice/profile"], resolver,
        edge_resource_rules=[{
            "predicate_name": "knows",
            "target_predicate_name": "hasPerson",
            "type": "KNOWS",
        }],
        client=LdbcClient(),
    )
    edge = peer.remote_edges["https://pods.example/alice/#me"][0]
    assert edge[0] == "KNOWS"
    assert edge[1] == "https://pods.example/bob/#me"
    assert edge[3] == {"creationDate": "2024-01-01T00:00:00+00:00"}

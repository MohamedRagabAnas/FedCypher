# fedcypher — Federated / Decentralized Cypher-GQL Prototype

A small, dependency-free (besides `networkx`) reference implementation of
**federated, multi-hop pattern matching** over a Cypher/GQL query subset,
executed across autonomous peer nodes that each own a disjoint shard of
a property graph and only communicate over a simulated peer-to-peer
overlay (partial neighbor views + TTL-bounded flood routing).

This accompanies the paper `federated-cypher-gql-paper.docx`.

## Layout

```
fedcypher/
  ast_nodes.py       # Query AST (NodePattern, EdgePattern, WhereClause, ...)
  parser.py          # Tokenizer + recursive-descent parser for the query subset
  peer.py            # Peer: owns a graph shard, answers match/expand/get_node RPCs
  network.py         # Simulated P2P overlay: partial views, flood routing, RPC counting
  coordinator.py     # Federated execution engine (any peer can be the entry point)
  access_control.py  # WAC/ACP-style Grant / AccessControlList, enforced inside Peer
demo.py              # 3-peer hashed-shard social graph + example queries
demo_solid_pods.py   # One-pod-per-person + explicit access grants (Solid/GaianDB scenario)
tests/               # Correctness tests (parser, federated execution, ACL enforcement)
```

## Supported query subset

```
MATCH (a:Label {prop: 'val'})-[:REL_TYPE]->(b:Label2)-[:REL2]->(c)
WHERE a.prop2 > 10 AND b.prop3 CONTAINS 'x'
RETURN a.name, b.name AS bname
ORDER BY bname
LIMIT 10
```

Supports: multiple labels, inline property maps, multi-hop chains,
directed (`->`, `<-`) and undirected (`-`) edges, relationship types and
variables, `WHERE` with `=,!=,<>,>,>=,<,<=,CONTAINS` (implicit AND),
`RETURN` with property projection and aliasing, `ORDER BY`, `LIMIT`.

Not supported (see paper §7 "Limitations"): `OPTIONAL MATCH`, aggregation
(`COUNT`, `collect`), `WITH` chaining, `CREATE`/`MERGE`/writes, variable-length
paths (`*1..3`), `OR` in `WHERE`, subqueries, GQL's linear/CASE syntax.

## Running

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 demo.py
python3 tests/test_fedcypher.py
```

## Real HTTP federation and Solid Pod resources

The original `Network` remains a simulator for repeatable unit tests. The
repository now also contains a real network path:

* `HttpNetwork` sends JSON RPCs over actual HTTP.
* `adapter_server` exposes one autonomous property-graph peer as a service.
* `solid.py` fetches resources from real Solid URLs and projects RDF into a
  property graph.
* `LadybugPeer` persists each adapter's local graph and executes adjacency
  traversal through embedded Ladybug Cypher.
* `run_http_query.py` submits Cypher queries to a federation of adapters.

Verify the HTTP path without installing a Pod server:

```bash
python3 demo_http.py
```

This starts two independent HTTP adapters on ephemeral ports. It is a network
integration test, but its sample graph is still in memory.

To run the same local example as three long-running processes, use
`examples/local-adapter-alice.json` and `examples/local-adapter-bob.json`:

```bash
# terminal 1
python3 -m fedcypher.adapter_server \
  --config examples/local-adapter-alice.json --port 4101

# terminal 2
python3 -m fedcypher.adapter_server \
  --config examples/local-adapter-bob.json --port 4102

# terminal 3
python3 run_http_query.py --federation examples/federation.json \
  --entry pod-alice \
  --query "MATCH (a:Person)-[:KNOWS]->(b:Person) RETURN a.name, b.name"
```

### Property-graph projection

For RDF resources, the mapping is deterministic:

| RDF | Property graph |
|---|---|
| subject IRI or blank node | node id |
| `rdf:type` object | node label |
| predicate with literal object | node property |
| predicate with IRI/blank-node object | directed edge |
| repeated literal predicate | array property |

`term_aliases` in each adapter configuration maps vocabulary IRIs to the
Cypher label/property/relationship names used by queries. Longest-prefix
matching over `owner_prefixes` assigns cross-Pod target IRIs to adapters.

The alternative `property_graph_resources` setting reads a JSON property graph
stored as a non-RDF Solid resource. Its format is described by
`examples/property-graph.schema.json`. RDF is recommended as the canonical Pod
representation because it retains Solid/Linked Data interoperability.

### Run against real public Solid resources

This repository contains a reproducible CSS 7.1.9 deployment with two separate
accounts and Pods. The credentials are benchmark-only and must not be reused in
a real deployment.

```bash
# Start CSS and create the alice/ and bob/ Pods
docker compose up -d solid

# Install the loader once, then authenticate with Solid-OIDC and upload data
cd solid-loader
npm install
node seed-pods.mjs
cd ..

# Confirm that the Pod, rather than a Python fixture, serves the resource
curl http://localhost:3000/alice/public/social.ttl
```

The loader authenticates as each Pod owner, writes `public/social.ttl`, and
creates a resource ACL granting read access only to the benchmark researcher
WebID. It also creates short-lived benchmark client credentials under the
ignored `solid-loader/runtime/` directory. CSS data persists under `solid/data/`.
Stop the server with `docker compose down` (the data remains).

Then:

1. Optionally replace the two small seed documents with generated SolidBench
   Turtle files. For an initial experiment, keep benchmark reads public; Pod
   writes still require authentication.
2. Edit `examples/adapter-alice.json` and `examples/adapter-bob.json` so their
   `solid_rdf_resources`, `owner_prefixes`, and vocabulary aliases match the
   generated dataset.
3. Start one adapter per Pod:

   ```bash
   python3 -m fedcypher.adapter_server --config examples/adapter-alice.json --port 4101
   python3 -m fedcypher.adapter_server --config examples/adapter-bob.json --port 4102
   ```

4. In another terminal, execute a federated query:

   ```bash
   python3 run_http_query.py \
     --federation examples/federation.json \
     --entry pod-alice \
     --requester "http://localhost:3000/researcher/profile/card#me" \
     --query "MATCH (a:Person)-[r:KNOWS]->(b:Person) RETURN a.firstName, b.firstName, r.creationDate"
   ```

The output includes actual HTTP request counts, payload bytes, and accumulated
network time. A single Community Solid Server can host many logical Pods for a
first experiment. Use multiple server processes/containers/hosts when the
experiment needs physical distribution and independent failure domains.

### Enriched medical and activity queries

Each private Pod now contains three independently ACL-protected resources:
`social.ttl`, `medical.ttl`, and `activity.ttl`, plus an ACL-protected
`graph.json` materialized property-graph view. The medical and activity data
contains health observations, conditions, medications, and daily step/activity
measurements.
All example queries use the explicitly authorized researcher WebID:

```bash
python3 run_http_query.py \
  --federation examples/federation.json \
  --entry pod-alice \
  --requester "http://localhost:3000/researcher/profile/card#me" \
  --query-file examples/queries/high-step-days.cypher
```

Replace the query file with any of:

* `elevated-resting-heart-rate.cypher`
* `medications.cypher`
* `medical-conditions.cypher`
* `blood-type.cypher`
* `friend-high-step-days.cypher` (cross-Pod, two-hop traversal)

Adapters load their property-graph view at startup. After running
`solid-loader/seed-pods.mjs` again, restart both adapters before querying.

The adapter configs set `query_source` to `property_graph`, so Cypher reads
`graph.json` directly and does not also load the RDF resources (which would
duplicate edges). Change it to `rdf` to query a graph projected from Turtle, or
to `all` only when the configured resources are disjoint. Automated tests run
all six example queries against both the JSON and RDF views and require equal
results.

### Ladybug backend

The real-Pod adapter configs select Ladybug by default:

```json
{
  "graph_backend": "ladybug",
  "ladybug_database": ":memory:",
  "reset_graph_on_start": true
}
```

Ladybug is embedded in the Python adapter process; no separate database server
is required. It runs as `Database(":memory:")`: on startup, the adapter performs
an authenticated fetch of the Pod's `graph.json`, builds a transient graph, and
then services `match_start`, `expand`, and `get_node` RPCs. Local relationship
expansion is a native Ladybug Cypher traversal. When the adapter exits, the
graph disappears and no `.lbug` database remains outside the Pod. The federated
coordinator still parses the global query, routes cross-Pod stubs, combines
bindings, and applies final projection/order/limit.

This mode prevents persistent graph copies, but authorized Pod bytes and query
results necessarily exist transiently in process memory and may be subject to
operating-system paging. A stronger deployment should run the adapter beside
the Pod, disable or encrypt swap, avoid payload logging/core dumps, isolate one
security context per process, and return only minimized query results.

The generic Ladybug schema stores heterogeneous labels/properties as JSON in
`Entity` and `Link` tables. This preserves the portable Pod graph format, but
property predicates are currently filtered by the adapter after candidate
retrieval. A benchmark-focused implementation can generate structured Ladybug
node/relationship tables from the Pod schema to enable typed property indexes
and more aggressive query optimization.

### GaianDB bridge

The optional `gaian/` integration exposes the authorized live graph through
GaianDB logical tables `FC_NODES` and `FC_EDGES`. The custom VTI calls the
Pod-local adapters for every scan and performs no CSV, Derby-table, or other
persistent materialization. `run_gaian_query.py` parses Cypher and routes its
peer operations to the configured Gaian JDBC nodes as prepared SQL over those
views. See `gaian/README.md` for installation, SQL, and Cypher commands.

To return to the reference backend, set `graph_backend` to `networkx` in both
adapter configs and restart them. Automated tests require Ladybug and NetworkX
to produce identical results for all example workloads.

### SolidBench ingestion

SolidBench already generates LDBC-SNB-derived RDF vaults. Preserve its
per-person fragmentation, upload each vault's files into the matching Pod, and
list the query-relevant documents under `solid_rdf_resources`. A later source
discovery layer can replace this explicit manifest with WebID/container link
traversal; keeping the manifest first makes query-engine results measurable
without conflating them with discovery completeness.

The official generator is installed under `vendor/SolidBench.js`. Its minimum
scale factor is 0.1 (about five million triples), and it needs substantial free
disk space for a 3.66 GB Docker image plus intermediate and fragmented data:

```bash
cd vendor/SolidBench.js
npm install
npm run build
node bin/solidbench generate \
  --cwd "$(cd ../.. && pwd)/solidbench-data" \
  --scale 0.1 --overwrite true
```

SolidBench represents relationship properties through intermediate RDF nodes.
The adapter setting `edge_resource_rules` collapses, for example,
`person --knows--> relationship --hasPerson--> person` into a property-graph
`KNOWS` edge while retaining literal relationship properties. See
`examples/solidbench-adapter.template.json`.

Validate each result set against both SolidBench's expected SPARQL results and
a centralized property-graph import. Useful measurements are cold/warm latency,
time to first row, HTTP requests, bytes transferred, completeness, and behavior
when resources are denied or unavailable.

### Authentication boundary

The real-Pod example seeds a third account with WebID
`http://localhost:3000/researcher/profile/card#me`. Alice's and Bob's resource
ACLs name that WebID explicitly and contain no public-read authorization.
Anonymous `curl` requests therefore receive `401`, while
`solid-loader/authenticated-fetch.mjs` uses Solid-OIDC client credentials and
DPoP-bound requests in the researcher's security context. The Pod—not the
FedCypher `requester` string—makes the read decision.

Each adapter is a researcher-scoped local query agent: it loads only data the
researcher can read, requires an internal service token, and rejects a query
whose requester differs from its fixed authenticated WebID. This is suitable
for demonstrating ACL-gated discovery. It is not yet a multi-tenant delegation
service: production use should isolate each user's cache/process and issue
credentials through an interactive authorization flow instead of benchmark
passwords.

## Grounding in Solid Pods + a GaianDB-style overlay

The `Peer` / `Network` split in this codebase maps directly onto a real,
previously-published architecture (the EPSRC-funded **ESPRESSO** project,
which fronts Solid Pods with a customized **GaianDB** overlay for
decentralized *keyword* search). This codebase targets the same pairing
but for **graph pattern-matching queries** rather than keyword search:

| fedcypher concept | Solid Pods + GaianDB equivalent |
|---|---|
| `Peer` (owns a graph shard) | A Solid Pod: a personal online datastore holding one person's/org's RDF resources (their personal KG), fronted by a GaianDB node exposing it as a logical table |
| `Peer.match_start` / `expand` / `get_node` | A GaianDB distributed sub-query (`GaianQuery('select ... from ...')`) hitting the pod's logical table, or a SPARQL query run directly against the pod (as in ESPRESSO's Comunica-based query segment) |
| `Network.link` (partial-mesh neighbor view) | GaianDB's own "biologically inspired" connectivity model: nodes auto-discover peers and keep a bounded, not-fully-meshed connection set |
| `Network.broadcast` (TTL-bounded flood) | GaianDB's default: **queries are flooded to every node in the network** -- a known scalability ceiling (GaianDB "was only ever meant to scale to the level of an enterprise, not to the wider internet") |
| `fedcypher.access_control` (`AccessControlList`, `Grant`, `PUBLIC`) | Solid's **Web Access Control (WAC)** or **Access Control Policy (ACP)**: an ACL/ACR resource on the pod naming which WebIDs (or `acl:PublicOnly`) may read which resources |

Running `python demo_solid_pods.py` shows the access-control behavior this
implies: one peer per person (matching how Solid actually partitions data
by individual, not by an arbitrary federation hash), a ring overlay
(forcing multi-hop routing, as a full mesh would in a real deployment),
and an `AccessControlList` on Alice's pod that names exactly one other
WebID as authorized. Querying as Alice or that named WebID returns her
edges; querying as an unauthenticated stranger or `PUBLIC` returns
everyone else's data but silently omits hers -- no error, matching a
Solid Pod server's practice of not confirming a resource's existence to
an agent it has no grant for.

**Where this genuinely would need more work to become a real Solid/GaianDB
deployment** (see the paper's "Grounding" section for the full discussion):
GaianDB speaks SQL over logical tables, not Cypher/GQL, so a translation
layer (or a GaianDB "Policy plugin" doing pattern matching directly) would
be needed; WAC/ACP grant access at the resource/document level, not the
sub-document triple level, so a personal KG stored as one large document
per pod would need to be split into per-node-or-finer resources for grants
to be meaningful at pattern-matching granularity; and GaianDB's flood-to-
everyone default is exactly the scalability ceiling this paper's Section 6
message-complexity analysis already flags for the first-hop broadcast.

## How execution is decentralized

1. **No fixed coordinator.** `execute_query(network, entry_peer, query)` can
   be called with *any* peer id as the entry point — that peer becomes the
   transient coordinator for this one query only.
2. **Partial views.** Peers only know their gossip `neighbors`, not the
   full peer set. `Network._find_route` performs a TTL-bounded flood to
   discover a route to a peer that isn't a direct neighbor (comparable to
   Gnutella-style flooding / a DHT lookup hop), and caches the discovered
   route.
3. **One broadcast, then point-to-point.** Only the first, unconstrained
   pattern node needs a federation-wide flood (`match_start`). Every
   subsequent hop is routed directly to the peer that owns the current
   frontier node (`expand`), because ownership of a node id also identifies
   the peer holding its authoritative adjacency list.
4. **Cross-shard edges as stubs.** An edge whose target lives on another
   shard is stored as `(rel_type, target_id, target_peer, props)` on the
   source peer, without materializing the target node. Coordinators resolve
   stubs with a direct `get_node` RPC to the owning peer.
5. **Local post-processing.** `WHERE` filtering, `RETURN` projection,
   `ORDER BY`/`LIMIT` all run locally on the coordinator once bindings are
   resolved — no further network round-trips.

`ExecutionStats` (messages sent, peers contacted, bindings per hop) is
returned alongside results so query cost/overhead is directly observable —
used for the evaluation numbers in the paper.

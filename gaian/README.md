# GaianDB live Pod bridge

`FedCypherVTI` presents the authorized property graph as two GaianDB logical
tables, `FC_NODES` and `FC_EDGES`. It calls the Pod-local HTTP adapters during
each scan. It does not create a CSV, Derby table, cache, or graph database.

Build the bridge against an installed GaianDB distribution:

```bash
export GAIAN_HOME=/path/to/GaianDB_Keyword_Search_Build
mkdir -p gaian/build/classes
javac -source 8 -target 8 -cp "$GAIAN_HOME/lib/*" \
  -d gaian/build/classes \
  gaian/src/com/ibm/db2j/FedCypherVTI.java \
  gaian/src/com/ibm/gaiandb/tools/FedCypherJdbcClient.java
jar cf gaian/build/fedcypher-gaian-vti.jar -C gaian/build/classes .
cp gaian/build/fedcypher-gaian-vti.jar "$GAIAN_HOME/lib/"
```

Append `gaian/fedcypher-gaian.properties` to the Gaian workspace's
`gaiandb_config.properties`, then restart GaianDB so the new JAR is on its JVM
classpath. Start the FedCypher adapters before querying.

```sql
select * from FC_NODES;
select * from FC_EDGES;
```

Use the generated logical-table views above for local SQL. Explicit
`new com.ibm.db2j.GaianTable(...)` calls are intended for Gaian's propagated
query path and can exclude the originating node depending on query options.

The configured WebID is a server-side security context. Do not expose a SQL
parameter that lets callers substitute an arbitrary WebID. For another user,
run a separate adapter and Gaian security context authenticated as that user.

## Cypher routed through GaianDB

Set the Gaian distribution and password, then use the Gaian federation file:

```bash
export GAIAN_HOME=/path/to/GaianDB_Keyword_Search_Build
export GAIAN_PASSWORD=passw0rd

python3 run_gaian_query.py \
  --federation examples/gaian-federation.json \
  --entry pod-alice \
  --requester http://localhost:3000/researcher/profile/card#me \
  --query-file examples/queries/friend-high-step-days.cypher
```

`GaianNetwork` translates the parsed Cypher plan into prepared SQL operations:

* start-node discovery selects and filters `FC_NODES`;
* relationship expansion joins `FC_EDGES` with `FC_NODES`;
* cross-node target resolution selects the authoritative `FC_NODES` row.

Each entry under `nodes` can use a different `jdbc_url`, so a physical
deployment can route Alice to one Gaian node and Bob to another. The local
example maps both logical peers to the currently running port 6414 instance.
Derby has no native JSON operators in this version, so labels and structural
constraints are pushed into SQL while exact property-map predicates are
checked by the coordinator after the candidate rows return.

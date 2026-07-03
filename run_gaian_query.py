"""Execute federated Cypher through one or more GaianDB nodes."""

import argparse
import json
from pathlib import Path

from fedcypher import GaianNetwork, execute_query


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--federation", type=Path, required=True)
    parser.add_argument("--entry", required=True)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--query")
    group.add_argument("--query-file", type=Path)
    parser.add_argument("--requester", required=True)
    args = parser.parse_args()

    config = json.loads(args.federation.read_text())
    query = args.query if args.query is not None else args.query_file.read_text()
    network = GaianNetwork.from_config(config, args.federation.parent.parent)
    result = execute_query(network, args.entry, query, requester=args.requester)
    print(json.dumps({
        "rows": result.rows,
        "stats": {
            "gaian_sql_requests": result.stats.messages,
            "gaian_nodes_contacted": sorted(result.stats.peers_contacted),
            "bindings_after_each_hop": result.stats.bindings_after_each_hop,
            "bytes_sent": result.stats.bytes_sent,
            "bytes_received": result.stats.bytes_received,
            "jdbc_seconds": result.stats.network_seconds,
        },
    }, indent=2))


if __name__ == "__main__":
    main()

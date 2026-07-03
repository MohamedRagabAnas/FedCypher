from pathlib import Path

from fedcypher.parser import parse


def test_all_example_queries_parse():
    query_dir = Path(__file__).parent.parent / "examples" / "queries"
    queries = sorted(query_dir.glob("*.cypher"))
    assert len(queries) >= 6
    for path in queries:
        parsed = parse(path.read_text())
        assert parsed.returns, path.name

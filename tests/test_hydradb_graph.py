"""Unit tests for the optional AEPP projection (no Adobe credentials required)."""
import unittest
from unittest.mock import patch

from rdflib import Graph, URIRef, Literal
from rdflib.namespace import RDF, RDFS

from aepp.hydradb_graph import project, impact_report, HydraDBGraphStore, HydraDBError, HydraDBClient

BASE = "https://sandbox/dev/"
SCHEMA = URIRef("urn:example:schema")
DATASET = URIRef(BASE + "catalog/data")
FLOW = URIRef(BASE + "flows/flow")


def fixture():
    graph = Graph()
    graph.add((DATASET, URIRef(BASE + "xdm/implements"), SCHEMA))
    graph.add((FLOW, URIRef(BASE + "flows/loads"), DATASET))
    graph.add((SCHEMA, RDFS.label, Literal("Sample", lang="en")))
    graph.add((SCHEMA, RDF.type, Literal("schema")))
    return graph


class ScriptedGraph:
    """Transport double for the documented mutation/response contract."""
    def __init__(self):
        self.nodes = {}
        self.edges = set()

    def query(self, statement, parameters, columns):
        if "RETURN n.owner" in statement:
            n = self.nodes.get(parameters["id"])
            return [[n["owner"], n.get("state")]] if n else []
        if "RETURN b.owner" in statement:
            return [[self.nodes[b]["owner"], self.nodes[b]["record"]]
                    for a, b in self.edges if a == parameters["id"]]
        if "AEP_HAS_STATEMENT" in statement:
            self.edges.update((r["src"], r["dst"]) for r in parameters["rows"])
        else:
            for r in parameters["rows"]:
                self.nodes[r["id"]] = dict(r)
        return []


class ProjectionTests(unittest.TestCase):
    def test_projection_and_labels(self):
        self.assertEqual(len(project(fixture(), "dev")), 3)
        rows = project(fixture(), "dev", include_labels=True)
        self.assertEqual(len(rows), 4)
        self.assertEqual(next(r for r in rows if r["p"] == str(RDFS.label))["language"], "en")

    def test_direction_and_depth(self):
        rows = project(fixture(), "dev")
        result = impact_report(rows, "dev", "test", str(SCHEMA), max_depth=2)
        self.assertEqual([r["resource_uri"] for r in result["affected"]], [str(DATASET), str(FLOW)])
        self.assertEqual(len(impact_report(rows, "dev", "test", str(SCHEMA), max_depth=1)["affected"]), 1)

    def test_snapshot_replay_and_diff(self):
        client = ScriptedGraph()
        store = HydraDBGraphStore(client, "org", "dev")
        graph = fixture()
        first = store.ingest(graph, allow_export=True, complete=True)
        self.assertEqual(first, store.ingest(graph, allow_export=True, complete=True))
        self.assertEqual(len(client.edges), 3)
        graph.remove((FLOW, None, None))
        second = store.ingest(graph, allow_export=True, complete=True)
        self.assertEqual(len(store.compare(first, second)["removed"]), 1)
        self.assertEqual(len(store.impact(first, str(SCHEMA))["affected"]), 2)

    def test_scope_and_consent(self):
        store = HydraDBGraphStore(ScriptedGraph(), "org", "dev")
        with self.assertRaises(ValueError):
            store.ingest(fixture(), complete=True)
        snapshot = store.ingest(fixture(), allow_export=True, complete=True)
        with self.assertRaises(HydraDBError):
            HydraDBGraphStore(store.client, "other", "dev").load(snapshot)

    def test_incomplete_snapshot(self):
        store = HydraDBGraphStore(ScriptedGraph(), "org", "dev")
        snapshot = store.ingest(fixture(), allow_export=True, complete=True)
        store.client.edges.pop()
        with self.assertRaises(HydraDBError):
            store.load(snapshot)

    def test_collision(self):
        store = HydraDBGraphStore(ScriptedGraph(), "org", "dev")
        with patch("aepp.hydradb_graph._id", return_value=1):
            with self.assertRaises(HydraDBError):
                store.ingest(fixture(), allow_export=True, complete=True)
        self.assertFalse(store.client.nodes)

    def test_insecure_origin(self):
        with self.assertRaises(ValueError):
            HydraDBClient("http://example.org", "token", "ns", "graph", "cell")


if __name__ == "__main__":
    unittest.main()

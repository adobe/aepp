"""Unit tests for the optional AEPP projection (no Adobe credentials required)."""
import importlib.util
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from rdflib import BNode, Dataset, Graph, URIRef, Literal
from rdflib.namespace import RDF, RDFS

from aepp.hydradb_graph import compare_graphs, graph_impact, project, impact_report, HydraDBGraphStore, HydraDBError, HydraDBClient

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

    def test_local_diff_and_impact_match_the_store(self):
        before, after = fixture(), fixture()
        after.remove((FLOW, None, None))
        store = HydraDBGraphStore(ScriptedGraph(), "org", "dev")
        first = store.ingest(before, allow_export=True, complete=True)
        second = store.ingest(after, allow_export=True, complete=True)
        stored, local = store.compare(first, second), compare_graphs(before, after, "dev")
        self.assertEqual((local["added"], local["removed"]), (stored["added"], stored["removed"]))
        self.assertEqual(len(local["removed"]), 1)
        self.assertEqual(graph_impact(before, "dev", str(SCHEMA))["affected"],
                         store.impact(first, str(SCHEMA))["affected"])
        self.assertEqual([r["resource_uri"] for r in graph_impact(after, "dev", str(SCHEMA))["affected"]],
                         [str(DATASET)])

    def test_local_comparison_uses_sparql_and_preserves_literal_terms(self):
        before, after = fixture(), fixture()
        after.remove((SCHEMA, RDFS.label, None))
        after.add((SCHEMA, RDFS.label, Literal("Sample", lang="fr")))
        after.add((SCHEMA, URIRef("urn:unrelated"), Literal("ignored")))
        after.add((FLOW, URIRef(BASE + "flows/loads"), SCHEMA))
        with patch.object(Dataset, "query", autospec=True, side_effect=Dataset.query) as query:
            result = compare_graphs(before, after, "dev", include_labels=True)
        self.assertEqual(query.call_count, 2)
        self.assertEqual(len(result["removed"]), 1)
        self.assertEqual(result["removed"][0]["language"], "en")
        self.assertEqual(len(result["added"]), 2)
        self.assertIn("fr", [r["language"] for r in result["added"]])
        self.assertEqual(compare_graphs(before, before, "dev"), {"added": [], "removed": []})
        self.assertEqual(len(compare_graphs(Graph(), before, "dev")["added"]), 3)

    def test_sparql_impact_reverse_predicate_cycles_and_depth(self):
        graph = fixture()
        audience = URIRef("urn:example:audience")
        # usedIn is oriented dependency -> dependent for audiences.
        graph.add((SCHEMA, URIRef(BASE + "audiences/usedIn"), audience))
        graph.add((SCHEMA, URIRef(BASE + "xdm/implements"), FLOW))
        graph.add((URIRef("urn:literal"), URIRef(BASE + "xdm/implements"), Literal(str(SCHEMA))))
        graph.add((URIRef("urn:other-sandbox"), URIRef("https://sandbox/other/xdm/implements"), SCHEMA))
        with patch.object(Graph, "query", autospec=True, side_effect=Graph.query) as query:
            local = graph_impact(graph, "dev", str(SCHEMA), max_depth=3)
        self.assertGreater(query.call_count, 0)
        expected = impact_report(project(graph, "dev"), "dev", None, str(SCHEMA), max_depth=3)
        self.assertEqual(local, expected)
        self.assertEqual({r["resource_uri"] for r in local["affected"]},
                         {str(DATASET), str(FLOW), str(audience)})
        self.assertEqual(len(graph_impact(graph, "dev", str(SCHEMA), max_depth=1)["affected"]), 2)
        self.assertEqual(graph_impact(graph, "dev", "urn:missing")["affected"], [])
        self.assertEqual(graph_impact(graph, "dev", 'urn:missing> } UNION { ?s ?p ?o }')["affected"], [])

    def test_local_analysis_preserves_projection_limits(self):
        graph = fixture()
        graph.add((BNode(), RDF.type, SCHEMA))
        with self.assertRaises(ValueError):
            compare_graphs(fixture(), graph, "dev")
        with self.assertRaises(ValueError):
            graph_impact(graph, "dev", str(SCHEMA))
        with patch("aepp.hydradb_graph.MAX_TRIPLES", 2):
            with self.assertRaises(ValueError):
                compare_graphs(fixture(), fixture(), "dev")
            with self.assertRaises(ValueError):
                graph_impact(fixture(), "dev", str(SCHEMA))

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


LIVE_ENV = ("HYDRADB_URL", "HYDRADB_TOKEN", "HYDRADB_NAMESPACE", "HYDRADB_GRAPH", "HYDRADB_CELL")
LIVE = os.environ.get("HYDRADB_DISPOSABLE") == "yes" and all(os.environ.get(k) for k in LIVE_ENV)


@unittest.skipUnless(LIVE, "set the HydraDB variables and HYDRADB_DISPOSABLE=yes to run against a live graph")
class LiveHydraDBTests(unittest.TestCase):
    """Round trips against a running HydraDB; writes synthetic vertices that are not removed."""

    def store(self, organization="live-test-org"):
        client = HydraDBClient(*(os.environ[k] for k in LIVE_ENV))
        return HydraDBGraphStore(client, organization, "dev")

    def test_ingest_replay_compare_and_impact(self):
        store, graph = self.store(), fixture()
        first = store.ingest(graph, allow_export=True, complete=True, include_labels=True)
        self.assertEqual(first, store.ingest(graph, allow_export=True, complete=True, include_labels=True))
        # A new client has no bookmark and must still read the completed snapshot.
        reader = self.store()
        self.assertEqual(reader.load(first), project(graph, "dev", include_labels=True))
        self.assertEqual([r["resource_uri"] for r in reader.impact(first, str(SCHEMA))["affected"]],
                         [str(DATASET), str(FLOW)])
        graph.remove((FLOW, None, None))
        second = store.ingest(graph, allow_export=True, complete=True, include_labels=True)
        diff = reader.compare(first, second)
        self.assertEqual((len(diff["added"]), len(diff["removed"])), (0, 1))
        with self.assertRaises(HydraDBError):
            self.store("live-test-other").load(first)

    def test_full_snapshot_budget(self):
        graph = Graph()
        for i in range(512):
            graph.add((URIRef(f"urn:example:dataset:{i}"), URIRef(BASE + "xdm/implements"),
                       URIRef(f"urn:example:schema:{i % 7}")))
        store = self.store()
        snapshot = store.ingest(graph, allow_export=True, complete=True)
        self.assertEqual(len(self.store().load(snapshot)), 512)

    def test_rejected_credentials(self):
        env = dict(os.environ, HYDRADB_TOKEN="rejected-" + "x" * 32)
        store = HydraDBGraphStore(HydraDBClient(*(env[k] for k in LIVE_ENV)), "live-test-org", "dev")
        with self.assertRaises(HydraDBError):
            store.ingest(fixture(), allow_export=True, complete=True)

    def test_cja_evidence_service(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "hydradb_cja_mcp" / "server.py"
        spec = importlib.util.spec_from_file_location("hydradb_cja_mcp_server", path)
        server = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(server)
        store = self.store()
        snapshot = store.ingest(fixture(), allow_export=True, complete=True)
        service = server.EvidenceService(self.store(), {
            "organization": "live-test-org", "sandbox": "dev", "data_view_id": "synthetic-view",
            "snapshot": snapshot, "captured_at": "2026-12-01T00:00:00Z",
            "metric_resources": {"synthetic-conversion": str(SCHEMA)}})
        result = service.lookup("live-test-org", "synthetic-view", "synthetic-conversion")
        self.assertEqual([r["resource_uri"] for r in result["affected"]], [str(DATASET), str(FLOW)])
        self.assertEqual((result["snapshot"], result["read_only"], result["truncated"]), (snapshot, True, False))
        with self.assertRaises(PermissionError):
            service.lookup("other-org", "synthetic-view", "synthetic-conversion")


if __name__ == "__main__":
    unittest.main()

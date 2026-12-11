# Optional HydraDB knowledge graph projection

This experimental, AI-assisted reference integration consumes the RDFLib graph
from AEPP's existing KnowledgeGraph or a Turtle export. It does not replace RDF,
SPARQL, visualization, or Adobe API crawling. It indexes a deliberately limited
set of actual AEPP predicates and RDF types; labels are opt-in. Literal datatype
and language are retained in the serialized projected statements. Blank nodes in
selected statements are rejected, not silently rewritten.

## Scope and safeguards

Use a dedicated disposable HydraDB graph with a single writer and operator-provided
namespace, graph and cell. The HTTP contract follows
[HydraDB's usage guide](https://github.com/hydra-db/hydradb/blob/main/USING-HYDRADB.md).
Do not send production customer data, credentials or sensitive metadata. Even
resource URIs may be sensitive. Review the projection before explicitly approving
export. The caller must attest that the crawl is complete; AEPP filters and crawl
failures are not detected here. Compare snapshots only with equivalent crawl
filters, projection options and source coverage.

Snapshots are content-addressed by organization, sandbox and projected triples.
A completion marker is written only after reading back and verifying the digest.
Replays reuse IDs; collisions fail closed. This is not a transactional concurrent
writer or a database authorization system. Scope isolation also requires a
dedicated database namespace and appropriately restricted credentials. No garbage
collection or deletion is implemented. The example stores statement vertices
linked to a snapshot root; dependency traversal and diff run client-side over the
verified bounded projection, not native arbitrary Cypher or SPARQL. Limit: 512
selected triples per snapshot, depth 1–5. Large field-level crawls may exceed it.
Potential impact is not a prediction of failure.

## Try with synthetic metadata

```python
import os
from rdflib import Graph
from aepp.hydradb_graph import HydraDBClient, HydraDBGraphStore

rdf = Graph().parse(data="""
@prefix xdm: <https://sandbox/dev/xdm/> .
@prefix flows: <https://sandbox/dev/flows/> .
<urn:example:dataset> xdm:implements <urn:example:schema> .
<urn:example:flow> flows:loads <urn:example:dataset> .
""", format="turtle")
client = HydraDBClient(os.environ["HYDRADB_URL"], os.environ["HYDRADB_TOKEN"],
                      os.environ["HYDRADB_NAMESPACE"], os.environ["HYDRADB_GRAPH"],
                      os.environ["HYDRADB_CELL"])
store = HydraDBGraphStore(client, "example-org", "dev")
snapshot = store.ingest(rdf, allow_export=True, complete=True)
print(store.impact(snapshot, "urn:example:schema"))
assert store.ingest(rdf, allow_export=True, complete=True) == snapshot
```

For a reviewed real metadata export, pass a Graph returned by buildGraph or
Graph().parse("sandbox.ttl", format="turtle") instead; set the actual sandbox and
organization explicitly. Never use the synthetic example credentials for a
production deployment.

## Tests

```bash
python -m unittest discover -s tests -p test_hydradb_graph.py
```

Unit tests use a scripted transport. Four further tests run the same code against
a running HydraDB and are skipped unless the five variables above and
`HYDRADB_DISPOSABLE=yes` are set:

```bash
HYDRADB_URL=http://127.0.0.1:8443 HYDRADB_TOKEN=local-development-token-32-bytes \
HYDRADB_NAMESPACE=default HYDRADB_GRAPH=default HYDRADB_CELL=cell-0 HYDRADB_DISPOSABLE=yes \
python -m unittest discover -s tests -p test_hydradb_graph.py
```

Those values match the single-node `docker run` recipe in the
[HydraDB README](https://github.com/hydra-db/hydradb#readme). The live tests
write synthetic vertices and do not delete them, so point them at a disposable
graph only. They passed against `ghcr.io/hydra-db/hydradb` v0.5.0 with the
default `legacy` Cypher engine, covering ingest, replay, a 512-triple snapshot,
comparison, impact traversal, a rejected token and the CJA evidence lookup.
A deployed TLS endpoint, multi-node clusters, the full AEPP regression suite,
an authenticated Adobe crawl and benchmarks have not been validated.

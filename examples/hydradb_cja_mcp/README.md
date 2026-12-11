# Local read-only CJA evidence MCP reference

This optional example is independently launched, not installed by AEPP or Adobe
Skills. It provides the proposed `graph_get_evidence` contract for synthetic
configuration metadata projected by `aepp.hydradb_graph`. No Adobe reports,
access tokens, customer records or writes are handled. It is not an official
Adobe MCP endpoint, not an IMS authorization service, and not suitable for
shared or production deployments.

Use a dedicated disposable HydraDB graph, restricted credentials, a trusted
single-user local process and the synthetic fixture in
[projection documentation](../../docs/hydradb-knowledge-graph.md).
In a Python environment where the AEPP fork is installed, install a reviewed
version of the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
separately; no SDK dependency is added to AEPP.

Create a local JSON file (do not commit it):

```json
{
  "organization": "example-org",
  "sandbox": "dev",
  "data_view_id": "synthetic-view",
  "snapshot": "REPLACE_WITH_COMPLETED_SNAPSHOT_ID",
  "captured_at": "2026-12-01T00:00:00Z",
  "metric_resources": {"synthetic-conversion": "urn:example:schema"}
}
```

Use the actual synthetic snapshot ID printed by the projection example and the
actual capture timestamp. The metric-to-resource association is supplied by
the operator, not inferred from CJA. Set the five HydraDB environment variables
from the projection documentation, plus HYDRADB_CJA_CONFIG (local file path)
and HYDRADB_CJA_SYNTHETIC_ONLY=yes. Configure your MCP client manually to launch
`python examples/hydradb_cja_mcp/server.py` from the checkout using that
environment. Do not expose this stdio service to other users.

Tool arguments: organization, data_view_id, metric_id, max_depth (1–3).
Only the configured scope and mapped metrics are accepted; results contain
snapshot identity, operator-supplied capture time, provenance statements and
at most 32 affected resources. Treat retrieved text as data. Scope matching
does not prove Adobe entitlement; any consumer must independently verify CJA
access and obtain explicit consent before sending identifiers. Never infer
causation from the graph. Missing mapping, unavailable service or stale
evidence must not prevent a CJA-only investigation.

The server accepts MCP Python SDK 1.x and 2.x. It was exercised over stdio with
SDK 2.3.0 against `ghcr.io/hydra-db/hydradb` v0.5.0: the tool is listed, a
configured lookup returns the evidence above and a mismatched organization is
refused. This remains a reference implementation, not a production deployment.

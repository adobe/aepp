"""Opt-in local stdio MCP reference; use synthetic metadata only.

Requires an independently installed MCP Python SDK. Not an Adobe MCP endpoint.
A local trusted single-user process is the security boundary; no IMS delegation.
"""
import json
import os
from datetime import datetime
from pathlib import Path

from aepp.hydradb_graph import HydraDBClient, HydraDBGraphStore


class EvidenceService:
    def __init__(self, store, config):
        self.store = store
        self.organization = config["organization"]
        self.data_view = config["data_view_id"]
        self.sandbox = config["sandbox"]
        self.snapshot = config["snapshot"]
        self.captured_at = config["captured_at"]
        capture = datetime.fromisoformat(self.captured_at.replace("Z", "+00:00"))
        if capture.tzinfo is None:
            raise ValueError("captured_at needs timezone")
        self.mapping = config["metric_resources"]
        if (not isinstance(self.mapping, dict) or not self.mapping or len(self.mapping) > 64
                or any(not isinstance(k, str) or not isinstance(v, str) or not k or not v
                       or len(k) > 256 or len(v) > 2048 for k, v in self.mapping.items())):
            raise ValueError("invalid metric mapping")
        if (store.organization, store.sandbox) != (self.organization, self.sandbox):
            raise ValueError("configured graph scope differs from store")

    def lookup(self, organization, data_view_id, metric_id, max_depth=2):
        if (organization, data_view_id) != (self.organization, self.data_view):
            raise PermissionError("scope not configured")
        if metric_id not in self.mapping:
            raise ValueError("metric has no operator-supplied resource mapping")
        if type(max_depth) is not int or not 1 <= max_depth <= 3:
            raise ValueError("depth must be 1..3")
        result = self.store.impact(self.snapshot, self.mapping[metric_id], max_depth=max_depth)
        affected = result["affected"]
        return {"schema_version": 1, "organization": organization,
                "data_view_id": data_view_id, "metric_id": metric_id,
                "sandbox": self.sandbox, "snapshot": self.snapshot,
                "captured_at": self.captured_at, "resource_uri": self.mapping[metric_id],
                "affected": affected[:32], "truncated": len(affected) > 32,
                "mapping_source": "operator-configured", "read_only": True,
                "interpretation": result["interpretation"]}


def _server_class():
    try:  # MCP Python SDK 2.x
        from mcp.server.mcpserver import MCPServer
        return MCPServer
    except ImportError:  # MCP Python SDK 1.x
        from mcp.server.fastmcp import FastMCP
        return FastMCP


def main():
    if os.environ.get("HYDRADB_CJA_SYNTHETIC_ONLY") != "yes":
        raise RuntimeError("explicit synthetic-only opt-in required")
    path = Path(os.environ["HYDRADB_CJA_CONFIG"])
    with path.open("rb") as handle:
        raw = handle.read(65537)
    if len(raw) > 65536:
        raise ValueError("config exceeds budget")
    config = json.loads(raw)
    client = HydraDBClient(os.environ["HYDRADB_URL"], os.environ["HYDRADB_TOKEN"],
                           os.environ["HYDRADB_NAMESPACE"], os.environ["HYDRADB_GRAPH"],
                           os.environ["HYDRADB_CELL"])
    service = EvidenceService(HydraDBGraphStore(client, config["organization"], config["sandbox"]), config)
    server = _server_class()("HydraDB CJA evidence reference")

    @server.tool()
    def graph_get_evidence(organization: str, data_view_id: str,
                           metric_id: str, max_depth: int = 2) -> dict:
        """Read bounded configuration dependency evidence for a configured synthetic metric."""
        return service.lookup(organization, data_view_id, metric_id, max_depth)

    server.run(transport="stdio")


if __name__ == "__main__":
    main()

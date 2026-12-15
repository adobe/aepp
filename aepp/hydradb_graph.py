"""Dependency diff and impact reports over AEPP RDF metadata.

compare_graphs and graph_impact use SPARQL on RDFLib graphs alone. HydraDBGraphStore
optionally persists the same projection in HydraDB; use a dedicated graph and a
single writer. RDFLib remains the source of truth. No Adobe API calls or
credentials are handled here.
"""
import hashlib
import json
import re
from collections import deque
from urllib.parse import urlsplit

import requests
from rdflib import Dataset, Graph, Literal, URIRef
from rdflib.namespace import RDF, RDFS, DCTERMS
from rdflib.plugins.sparql import prepareQuery

MAX_TRIPLES = 512
MAX_BYTES = 8 * 1024 * 1024
BATCH = 64


def _canonical(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return hashlib.sha256(_canonical(value).encode()).hexdigest()


def _id(value):
    return int(_digest(value)[:16], 16) & ((1 << 63) - 1)


def _scope(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.@-]{1,128}", value):
        raise ValueError("invalid scope")
    return value


def _text(value):
    if len(value) > 2048:
        raise ValueError("RDF term exceeds size limit")
    return value


def dependency_predicates(sandbox):
    """Map actual AEPP predicates to dependent -> dependency orientation."""
    prefix = f"https://sandbox/{_scope(sandbox)}/"
    return {prefix + key: reverse for key, reverse in {
        "xdm/implements": False, "xdm/relationship": False,
        "xdm/usedIn": False, "identity/linked": False,
        "flows/loads": False, "profile/mergePolicyId": False,
        "audiences/mergePolicy": False, "audiences/usedIn": True,
        "flows/usedIn": True, "edges/primary_dataset": False,
        "edges/flowId": False,
    }.items()}


def _record(s, p, o):
    if not isinstance(s, URIRef) or not isinstance(o, (URIRef, Literal)):
        raise ValueError("blank nodes are not supported in the selected projection")
    return {"s": _text(str(s)), "p": _text(str(p)),
            "o": _text(str(o)), "kind": "uri" if isinstance(o, URIRef) else "literal",
            "datatype": _text(str(o.datatype)) if isinstance(o, Literal) and o.datatype else None,
            "language": _text(o.language) if isinstance(o, Literal) and o.language else None}


def _selected_triples(graph, sandbox, include_labels=False):
    if not isinstance(graph, Graph):
        raise TypeError("expected an RDFLib Graph")
    predicates = set(dependency_predicates(sandbox)) | {str(RDF.type)}
    if include_labels:
        predicates |= {str(RDFS.label), str(DCTERMS.title)}
    count = 0
    for s, p, o in graph:
        if str(p) not in predicates:
            continue
        record = _record(s, p, o)
        count += 1
        if count > MAX_TRIPLES:
            raise ValueError("projection exceeds snapshot triple budget")
        yield (s, p, o), record


def project(graph, sandbox, *, include_labels=False):
    """Select supported metadata, preserving RDF term types, not a full RDF store."""
    return sorted((record for _, record in _selected_triples(graph, sandbox, include_labels)),
                  key=_canonical)


class HydraDBError(RuntimeError):
    """A graph operation failed or returned incomplete evidence."""


class HydraDBClient:
    def __init__(self, origin, token, namespace, graph, cell, *, session=None):
        url = urlsplit(origin)
        if (url.scheme != "https" and not (url.scheme == "http" and
                url.hostname in ("localhost", "127.0.0.1", "::1"))):
            raise ValueError("HTTPS required outside loopback")
        if not url.hostname or url.username or url.password or url.path not in ("", "/") or url.query or url.fragment:
            raise ValueError("expected a server origin")
        if not token or not isinstance(token, str) or not token.isascii() or any(ord(c) <= 32 or ord(c) >= 127 for c in token):
            raise ValueError("invalid token")
        if not isinstance(graph, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", graph):
            raise ValueError("invalid graph name")
        self.url = origin.rstrip("/") + "/v1/graphs/" + graph + "/query"
        self.cell = _scope(cell)
        self.headers = {"Authorization": "Bearer " + token,
                        "X-Graph-Namespace": _scope(namespace)}
        self.session = session or requests.Session()
        self.bookmark = None

    def query(self, statement, parameters, columns):
        payload = {"cell_id": self.cell, "query": statement,
                   "parameters": parameters, "page_size": MAX_TRIPLES + 1}
        if self.bookmark:
            payload["bookmark"] = self.bookmark
        else:
            payload["consistency"] = "strong"
        try:
            with self.session.post(self.url, headers=self.headers, json=payload,
                                   timeout=(3, 5), stream=True, allow_redirects=False) as response:
                if response.status_code != 200:
                    raise HydraDBError(f"HydraDB HTTP {response.status_code}")
                raw = bytearray()
                for chunk in response.iter_content(65536):
                    raw.extend(chunk)
                    if len(raw) > MAX_BYTES:
                        raise HydraDBError("response byte budget exceeded")
                envelope = json.loads(raw)
        except (requests.RequestException, ValueError, RecursionError) as exc:
            raise HydraDBError("HydraDB request failed") from exc
        if (not isinstance(envelope, dict) or "error" in envelope or
                envelope.get("columns") != columns or "next_cursor" not in envelope or
                envelope["next_cursor"] is not None or not isinstance(envelope.get("bookmark"), str) or
                not envelope["bookmark"] or not isinstance(envelope.get("rows"), list) or
                len(envelope["rows"]) > MAX_TRIPLES + 1):
            raise HydraDBError("unexpected or paginated response")
        result = []
        for row in envelope["rows"]:
            if not isinstance(row, list) or len(row) != len(columns):
                raise HydraDBError("invalid row")
            values = []
            for cell in row:
                if not isinstance(cell, dict) or cell.get("type") not in ("string", "null"):
                    raise HydraDBError("unexpected cell type")
                if cell["type"] == "string" and not isinstance(cell.get("value"), str):
                    raise HydraDBError("invalid string cell")
                values.append(cell.get("value") if cell["type"] == "string" else None)
            result.append(values)
        if not columns and result:
            raise HydraDBError("unexpected mutation rows")
        self.bookmark = envelope["bookmark"]
        return result


class HydraDBGraphStore:
    """Immutable bounded snapshots; dedicated graph, single writer only."""

    def __init__(self, client, organization, sandbox):
        self.client = client
        self.organization, self.sandbox = _scope(organization), _scope(sandbox)

    def _manifest(self, records):
        return _digest([self.organization, self.sandbox, records])

    def _owner(self, snapshot, kind, record=None):
        return _canonical([self.organization, self.sandbox, snapshot, kind, record])

    def _root(self, snapshot):
        if not isinstance(snapshot, str) or not re.fullmatch(r"[0-9a-f]{64}", snapshot):
            raise ValueError("invalid snapshot identifier")
        owner = self._owner(snapshot, "root")
        return _id(owner), owner

    def _check(self, node_id, owner):
        rows = self.client.query("MATCH (n {id: $id}) RETURN n.owner AS owner, n.state AS state",
                                 {"id": node_id}, ["owner", "state"])
        if rows and (len(rows) != 1 or rows[0][0] != owner):
            raise HydraDBError("graph identity collision")
        return rows[0][1] if rows else None

    def _read(self, snapshot):
        root, _ = self._root(snapshot)
        rows = self.client.query(
            "MATCH (a {id: $id})-[:AEP_HAS_STATEMENT]->(b) RETURN b.owner AS owner, b.record AS record LIMIT 513",
            {"id": root}, ["owner", "record"])
        records = []
        for owner, raw in rows:
            try:
                record = json.loads(raw)
            except (TypeError, ValueError, RecursionError) as exc:
                raise HydraDBError("invalid snapshot record") from exc
            if owner != self._owner(snapshot, "statement", record) or raw != _canonical(record):
                raise HydraDBError("snapshot ownership mismatch")
            records.append(record)
        records.sort(key=_canonical)
        if len(records) > MAX_TRIPLES or self._manifest(records) != snapshot:
            raise HydraDBError("snapshot incomplete or modified")
        return records

    def ingest(self, graph, *, allow_export=False, complete=False, include_labels=False):
        if allow_export is not True or complete is not True:
            raise ValueError("explicit export consent and complete input attestation required")
        records = project(graph, self.sandbox, include_labels=include_labels)
        snapshot = self._manifest(records)
        root, owner = self._root(snapshot)
        state = self._check(root, owner)
        if state == "complete":
            self._read(snapshot)
            return snapshot
        if state not in (None, "building"):
            raise HydraDBError("unexpected snapshot state")
        nodes = []
        ids = {root: owner}
        for record in records:
            key = self._owner(snapshot, "statement", record)
            node_id = _id(key)
            if node_id in ids:
                raise HydraDBError("local graph identity collision")
            ids[node_id] = key
            self._check(node_id, key)
            nodes.append({"id": node_id, "owner": key, "record": _canonical(record)})
        root_query = ("UNWIND $rows AS row MERGE (n {id: row.id}) "
                      "SET n:AepSnapshot, n.owner = row.owner, n.state = row.state")
        def mark(state):
            self.client.query(root_query, {"rows": [{"id": root, "owner": owner, "state": state}]}, [])
        mark("building")
        for i in range(0, len(nodes), BATCH):
            batch = nodes[i:i+BATCH]
            self.client.query(
                "UNWIND $rows AS row MERGE (n {id: row.id}) SET n:AepStatement, n.owner = row.owner, n.record = row.record",
                {"rows": batch}, [])
            self.client.query(
                "UNWIND $rows AS row CREATE (a {id: row.src})-[:AEP_HAS_STATEMENT]->(b {id: row.dst})",
                {"rows": [{"src": root, "dst": item["id"]} for item in batch]}, [])
        self._read(snapshot)
        mark("complete")
        return snapshot

    def load(self, snapshot):
        root, owner = self._root(snapshot)
        if self._check(root, owner) != "complete":
            raise HydraDBError("snapshot is not complete")
        return self._read(snapshot)

    def compare(self, before, after):
        a, b = ({_canonical(r) for r in self.load(s)} for s in (before, after))
        return {"before": before, "after": after,
                "added": [json.loads(r) for r in sorted(b-a)],
                "removed": [json.loads(r) for r in sorted(a-b)]}

    def impact(self, snapshot, resource_uri, *, max_depth=3):
        return impact_report(self.load(snapshot), self.sandbox, snapshot, resource_uri, max_depth=max_depth)


def impact_report(records, sandbox, snapshot, resource_uri, *, max_depth=3):
    """Reverse traversal on the verified bounded persisted projection."""
    if type(max_depth) is not int or not 1 <= max_depth <= 5:
        raise ValueError("depth must be 1..5")
    if not isinstance(resource_uri, str) or not resource_uri:
        raise ValueError("resource URI required")
    predicates = dependency_predicates(sandbox)
    incoming = {}
    for r in records:
        if r["kind"] != "uri" or r["p"] not in predicates:
            continue
        dependent, dependency = (r["o"], r["s"]) if predicates[r["p"]] else (r["s"], r["o"])
        incoming.setdefault(dependency, []).append((dependent, r))
    return _walk_impact(sandbox, snapshot, resource_uri, max_depth,
                        lambda uri: incoming.get(uri, []))


def _walk_impact(sandbox, snapshot, resource_uri, max_depth, incoming):
    """Keep shortest evidence paths and deterministic tie-breaking for both backends."""
    queue = deque([(resource_uri, [])])
    seen = {resource_uri}
    affected = []
    while queue:
        uri, path = queue.popleft()
        if len(path) == max_depth:
            continue
        for dependent, record in sorted(incoming(uri), key=_canonical):
            if dependent in seen:
                continue
            seen.add(dependent)
            evidence = path + [record]
            affected.append({"resource_uri": dependent, "distance": len(evidence), "evidence": evidence})
            queue.append((dependent, evidence))
    return {"snapshot": snapshot, "sandbox": sandbox, "resource_uri": resource_uri,
            "max_depth": max_depth, "affected": affected,
            "interpretation": "Potential dependencies in the selected projection, not predicted failures."}


def compare_graphs(before, after, sandbox, *, include_labels=False):
    """Compare two projected RDF snapshots using SPARQL MINUS, without HydraDB."""
    dataset = Dataset()
    first, second = URIRef("urn:aepp:snapshot:before"), URIRef("urn:aepp:snapshot:after")
    for name, graph in ((first, before), (second, after)):
        context = dataset.graph(name)
        for triple, _ in _selected_triples(graph, sandbox, include_labels):
            context.add(triple)
    query = prepareQuery("""
        SELECT ?s ?p ?o WHERE {
            GRAPH ?source { ?s ?p ?o }
            MINUS { GRAPH ?other { ?s ?p ?o } }
        }
    """)

    def difference(source, other):
        rows = dataset.query(query, initBindings={"source": source, "other": other})
        return sorted((_record(s, p, o) for s, p, o in rows), key=_canonical)

    return {"added": difference(second, first), "removed": difference(first, second)}


def graph_impact(graph, sandbox, resource_uri, *, max_depth=3):
    """Use SPARQL for reverse dependency lookups; assemble shortest evidence paths."""
    if type(max_depth) is not int or not 1 <= max_depth <= 5:
        raise ValueError("depth must be 1..5")
    if not isinstance(resource_uri, str) or not resource_uri:
        raise ValueError("resource URI required")
    selected = Graph()
    for triple, _ in _selected_triples(graph, sandbox):
        selected.add(triple)
    predicates = dependency_predicates(sandbox)
    forward = " ".join(URIRef(p).n3() for p, reverse in sorted(predicates.items()) if not reverse)
    reverse = " ".join(URIRef(p).n3() for p, reverse in sorted(predicates.items()) if reverse)
    # Only known ontology IRIs are interpolated; user resource IRIs are bound as RDF terms.
    query = prepareQuery("""
        SELECT ?s ?p ?o ?dependent WHERE {
            { VALUES ?p { %s }
              ?s ?p ?target . BIND(?target AS ?o) BIND(?s AS ?dependent) }
            UNION
            { VALUES ?p { %s }
              ?target ?p ?o . BIND(?target AS ?s) BIND(?o AS ?dependent) }
            FILTER(isIRI(?s) && isIRI(?o))
        }
    """ % (forward, reverse))

    def incoming(uri):
        rows = selected.query(query, initBindings={"target": URIRef(uri)})
        return [(str(dependent), _record(s, p, o)) for s, p, o, dependent in rows]

    return _walk_impact(sandbox, None, resource_uri, max_depth, incoming)

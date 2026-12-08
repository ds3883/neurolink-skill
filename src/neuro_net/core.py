# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Transactional graph commands and read-only projections; source files are never edited."""

from __future__ import annotations

import copy
import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def now():
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class Permit:
    actor: str
    scopes: frozenset[str]
    human: bool = False

    def require(self, scope):
        if not self.actor or scope not in self.scopes:
            raise PermissionError(f"Explicit {scope} authorization required")
        if scope == "confirm" and not self.human:
            raise PermissionError("AI agents cannot confirm relationships")


def evidence_ok(evidence):
    if not isinstance(evidence, list) or not evidence:
        raise ValueError("Nonempty evidence required")
    for item in evidence:
        if (
            not isinstance(item, dict)
            or not item.get("ref")
            or item.get("basis") not in {"declared", "observed", "static"}
        ):
            raise ValueError("Evidence requires ref and basis: declared/observed/static")


class Graph:
    """SQLite single-writer transactions; each command reloads latest state inside BEGIN IMMEDIATE.

    Data includes metadata/references only. Permits are issued by a trusted host, not graph data.
    """

    def __init__(self, db, *, read_only=False):
        self.db = str(db)
        self.read_only = read_only
        if read_only:
            Path(self.db).resolve(strict=True)
            return
        with self.connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, body TEXT)")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS audit (id INTEGER PRIMARY KEY, at TEXT, actor TEXT, operation TEXT, detail TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS snapshots (id INTEGER PRIMARY KEY, node_id TEXT, revision INTEGER, body TEXT)"
            )
            conn.execute(
                "CREATE TABLE IF NOT EXISTS edge_snapshots (id INTEGER PRIMARY KEY, edge_id TEXT, version INTEGER, body TEXT)"
            )
            conn.execute(
                "INSERT OR IGNORE INTO state VALUES (1, ?)",
                (
                    json.dumps(
                        {
                            "schema_version": 1,
                            "projects": {},
                            "nodes": {},
                            "edges": {},
                            "incidents": [],
                        }
                    ),
                ),
            )

    @contextmanager
    def connect(self):
        conn = (
            sqlite3.connect(
                Path(self.db).resolve(strict=True).as_uri() + "?mode=ro", uri=True, timeout=10
            )
            if self.read_only
            else sqlite3.connect(self.db, timeout=10)
        )
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get(self):
        with self.connect() as conn:
            return json.loads(conn.execute("SELECT body FROM state WHERE id=1").fetchone()[0])

    def node_get(self, node_id):
        return self.get()["nodes"][node_id]

    def _command(self, permit, scope, operation, detail, fn):
        permit.require(scope)
        if self.read_only:
            raise PermissionError("Graph opened for read-only inspection")
        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            state = json.loads(conn.execute("SELECT body FROM state WHERE id=1").fetchone()[0])
            result = fn(state, conn)
            conn.execute("UPDATE state SET body=? WHERE id=1", (json.dumps(state),))
            conn.execute(
                "INSERT INTO audit(at,actor,operation,detail) VALUES(?,?,?,?)",
                (now(), permit.actor, operation, json.dumps(detail)),
            )
            return copy.deepcopy(result)

    def project_create(self, permit, project_id, root):
        root = Path(root).resolve(strict=True)
        if not root.is_dir():
            raise ValueError("Project root must be a directory")

        def change(s, _):
            if project_id in s["projects"]:
                raise ValueError("Duplicate project ID")
            s["projects"][project_id] = {"id": project_id, "root": str(root)}
            return s["projects"][project_id]

        return self._command(permit, "write", "project_create", {"id": project_id}, change)

    def node_propose(
        self,
        permit,
        node_id,
        project_id,
        kind,
        evidence,
        group=None,
        level=0,
        contract=None,
        end_node=False,
        scanner=None,
    ):
        evidence_ok(evidence)
        if contract is not None and not isinstance(contract, dict):
            raise ValueError("contract must be an object")
        if not isinstance(end_node, bool):
            raise TypeError("end_node must be boolean")
        if not node_id or not kind or not isinstance(level, int) or level < 0:
            raise ValueError("ID, kind and nonnegative hierarchy level required")

        return self._command(
            permit,
            "write",
            "node_propose",
            {"id": node_id},
            lambda s, _: self._insert_node(
                s, node_id, project_id, kind, evidence, group, level, contract, end_node, scanner
            ),
        )

    @staticmethod
    def _insert_node(
        s,
        node_id,
        project_id,
        kind,
        evidence,
        group=None,
        level=0,
        contract=None,
        end_node=False,
        scanner=None,
    ):
        if project_id not in s["projects"] or node_id in s["nodes"]:
            raise ValueError("Unknown project or duplicate node")
        if group is not None and (
            group not in s["nodes"] or s["nodes"][group]["project_id"] != project_id
        ):
            raise ValueError("Group must reference existing same-project parent")
        node = {
            "id": node_id,
            "project_id": project_id,
            "kind": kind,
            "evidence": evidence,
            "status": "candidate",
            "revision": 1,
            "group": group,
            "level": level,
            "contract": contract or {},
            "end_node": bool(end_node),
        }
        if scanner is not None:
            node["scanner"] = copy.deepcopy(scanner)
        s["nodes"][node_id] = node
        return node

    def connector_propose(
        self,
        permit,
        edge_id,
        source,
        target,
        kind,
        evidence,
        direction="source_to_target",
        scanner=None,
    ):
        evidence_ok(evidence)
        if (
            not edge_id
            or not kind
            or direction
            not in {
                "source_to_target",
                "target_to_source",
                "bidirectional",
                "unknown",
                "undirected",
            }
        ):
            raise ValueError("Invalid connector ID/type/direction")

        return self._command(
            permit,
            "write",
            "connector_propose",
            {"id": edge_id},
            lambda s, _: self._insert_edge(
                s, edge_id, source, target, kind, evidence, direction, scanner
            ),
        )

    @staticmethod
    def _insert_edge(s, edge_id, source, target, kind, evidence, direction, scanner=None):
        if edge_id in s["edges"] or source not in s["nodes"] or target not in s["nodes"]:
            raise ValueError("Duplicate connector or missing endpoint")
        edge = {
            "id": edge_id,
            "source": source,
            "target": target,
            "type": kind,
            "direction": direction,
            "evidence": evidence,
            "confidence_class": "inferred",
            "validation": "unvalidated",
            "health": "missing",
            "version": 1,
            "ever_confirmed": False,
            "contract_revisions": None,
            "contract": {},
            "failure_reason": None,
            "last_validated_at": None,
        }
        if scanner is not None:
            edge["scanner"] = copy.deepcopy(scanner)
        s["edges"][edge_id] = edge
        return edge

    def connector_confirm(self, permit, edge_id, evidence, confidence_class="declared"):
        evidence_ok(evidence)
        if confidence_class not in {"declared", "observed"} or not any(
            e["basis"] == confidence_class for e in evidence
        ):
            raise ValueError("Confirmation requires matching declaration/observation evidence")

        def change(s, _):
            e = s["edges"][edge_id]
            if e.get("scanner", {}).get("presence") == "missing":
                raise ValueError("Cannot confirm a relationship absent from its scan evidence")
            if "scanner" in e:
                e["scanner"]["review_required"] = False
            e.update(
                evidence=e["evidence"] + evidence,
                confidence_class=confidence_class,
                ever_confirmed=True,
                validation="valid",
                health="healthy",
                version=e["version"] + 1,
                last_validated_at=now(),
                contract_revisions=[s["nodes"][n]["contract"] for n in (e["source"], e["target"])],
            )
            e["contract"] = {
                "source": s["nodes"][e["source"]]["contract"],
                "target": s["nodes"][e["target"]]["contract"],
            }
            self._validate(s, e)
            return e

        return self._command(permit, "confirm", "connector_confirm", {"id": edge_id}, change)

    def connector_reject(self, permit, edge_id):
        def change(s, _):
            e = s["edges"][edge_id]
            e.update(
                confidence_class="rejected",
                validation="rejected",
                health="inactive",
                version=e["version"] + 1,
            )
            return e

        return self._command(permit, "write", "connector_reject", {"id": edge_id}, change)

    def node_update(self, permit, node_id, expected_revision, patch):
        if not patch or set(patch) - {"status", "contract", "end_node", "evidence"}:
            raise ValueError("Only status, contract, end_node and evidence are locally editable")
        if "status" in patch and patch["status"] not in {
            "candidate",
            "healthy",
            "broken",
            "missing",
        }:
            raise ValueError("Invalid node status")
        if "end_node" in patch and not isinstance(patch["end_node"], bool):
            raise ValueError("end_node must be boolean")
        if "contract" in patch and not isinstance(patch["contract"], dict):
            raise ValueError("contract must be an object")
        if "evidence" in patch:
            evidence_ok(patch["evidence"])

        def change(s, conn):
            node = s["nodes"][node_id]
            if expected_revision != node["revision"]:
                raise ValueError("Revision conflict")
            conn.execute(
                "INSERT INTO snapshots(node_id,revision,body) VALUES(?,?,?)",
                (node_id, node["revision"], json.dumps(node)),
            )
            contract_changed = "contract" in patch and patch["contract"] != node["contract"]
            node.update(copy.deepcopy(patch))
            node["revision"] += 1
            checked = []
            if contract_changed:
                for e in s["edges"].values():
                    if node_id in (e["source"], e["target"]) and self.confirmed(e):
                        self._validate(s, e)
                        checked.append(e["id"])
            if patch.get("status") == "broken":
                s["incidents"].append(
                    {"id": str(uuid4()), "root": node_id, "revision": node["revision"], "at": now()}
                )
            return {"node": node, "validated_edges": checked}

        return self._command(
            permit, "write", "node_update", {"id": node_id, "fields": sorted(patch)}, change
        )

    def mark_end_node(self, permit, node_id, expected_revision, end_node=True):
        return self.node_update(permit, node_id, expected_revision, {"end_node": end_node})

    @staticmethod
    def confirmed(e):
        return e["ever_confirmed"] and e["confidence_class"] in {"declared", "observed"}

    @staticmethod
    def arcs(e):
        if e["direction"] == "source_to_target":
            return [(e["source"], e["target"])]
        if e["direction"] == "target_to_source":
            return [(e["target"], e["source"])]
        if e["direction"] == "bidirectional":
            return [(e["source"], e["target"]), (e["target"], e["source"])]
        return []

    def _validate(self, s, e):
        if e["confidence_class"] == "rejected":
            e.update(validation="rejected", health="inactive")
        elif not self.confirmed(e):
            e.update(validation="unconfirmed", health="missing")
        elif e.get("scanner", {}).get("presence") == "missing":
            e.update(validation="invalid", health="broken")
        else:
            contracts = [s["nodes"][n]["contract"] for n in (e["source"], e["target"])]
            ok = contracts == e["contract_revisions"] and all(
                s["nodes"][n]["status"] not in {"missing", "broken"}
                for n in (e["source"], e["target"])
            )
            if not ok:
                e.update(validation="invalid", health="broken")
            elif e.get("scanner", {}).get("review_required"):
                e.update(validation="needs_review", health="unknown")
            else:
                e.update(validation="valid", health="healthy")
        e["failure_reason"] = None
        if e["health"] == "broken":
            e["failure_reason"] = (
                "Relationship absent from complete authorized scan"
                if e.get("scanner", {}).get("presence") == "missing"
                else "Endpoint missing/broken or interface contract changed"
            )
        e.update(last_validated_at=now(), version=e["version"] + 1)
        return e

    def edge_validate(self, permit, edge_id):
        return self._command(
            permit,
            "write",
            "edge_validate",
            {"id": edge_id},
            lambda s, _: self._validate(s, s["edges"][edge_id]),
        )

    def impact_analysis(self, permit, node_id):
        permit.require("impact")
        s = self.get()
        if node_id not in s["nodes"]:
            raise KeyError(node_id)
        neighbors = set()
        downstream = {node_id}
        edges = [e for e in s["edges"].values() if self.confirmed(e)]
        for e in edges:
            if node_id in (e["source"], e["target"]):
                neighbors.update({e["source"], e["target"]} - {node_id})
        changed = True
        while changed:
            before = len(downstream)
            for e in edges:
                for a, b in self.arcs(e):
                    if a in downstream:
                        downstream.add(b)
            changed = len(downstream) != before
        return {
            "root": node_id,
            "immediate": sorted(neighbors),
            "possible_downstream": sorted(downstream - {node_id}),
            "repairs_applied": False,
        }

    def notifications(self):
        return self.get()["incidents"]

    def audit(self):
        with self.connect() as conn:
            return [
                {
                    "id": r[0],
                    "at": r[1],
                    "actor": r[2],
                    "operation": r[3],
                    "detail": json.loads(r[4]),
                }
                for r in conn.execute("SELECT * FROM audit ORDER BY id")
            ]

    def snapshots(self, node_id):
        with self.connect() as conn:
            return [
                json.loads(r[0])
                for r in conn.execute(
                    "SELECT body FROM snapshots WHERE node_id=? ORDER BY id", (node_id,)
                )
            ]

    def edge_snapshots(self, edge_id):
        with self.connect() as conn:
            return [
                json.loads(r[0])
                for r in conn.execute(
                    "SELECT body FROM edge_snapshots WHERE edge_id=? ORDER BY id", (edge_id,)
                )
            ]

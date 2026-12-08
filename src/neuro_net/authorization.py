# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Operator-issued, short-lived, single-use approvals bound to exact tool arguments.

This is a local trusted-host boundary, not an Internet identity/auth service.
Only the operator CLI can issue approvals; no MCP tool exposes this function.
"""

import hashlib
import json
import secrets
import time

from .core import Permit, now


def digest(payload):
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def initialize(graph):
    with graph.connect() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, operation TEXT, digest TEXT, actor TEXT, expires REAL, used INTEGER DEFAULT 0)"
        )


def issue(graph, operation, payload, actor="operator", ttl=300):
    if not actor or not 0 < ttl <= 3600:
        raise ValueError("Actor and TTL 1..3600 required")
    initialize(graph)
    ticket = secrets.token_urlsafe(32)
    with graph.connect() as conn:
        conn.execute(
            "INSERT INTO approvals VALUES(?,?,?,?,?,0)",
            (ticket, operation, digest(payload), actor, time.time() + ttl),
        )
        conn.execute(
            "INSERT INTO audit(at,actor,operation,detail) VALUES(?,?,?,?)",
            (
                now(),
                actor,
                "approval_issue",
                json.dumps({"operation": operation, "payload_hash": digest(payload)}),
            ),
        )
    return ticket


def redeem(graph, ticket, operation, payload):
    initialize(graph)
    with graph.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT operation,digest,actor,expires,used FROM approvals WHERE id=?", (ticket,)
        ).fetchone()
        if (
            not row
            or row[0] != operation
            or row[1] != digest(payload)
            or row[3] < time.time()
            or row[4]
        ):
            raise PermissionError("Missing, expired, consumed or mismatched operator approval")
        conn.execute("UPDATE approvals SET used=1 WHERE id=?", (ticket,))
        conn.execute(
            "INSERT INTO audit(at,actor,operation,detail) VALUES(?,?,?,?)",
            (
                now(),
                row[2],
                "approval_redeem",
                json.dumps({"operation": operation, "payload_hash": digest(payload)}),
            ),
        )
    scope = (
        "confirm"
        if operation == "connector_confirm"
        else "impact"
        if operation == "impact_analysis"
        else "write"
    )
    return Permit(row[2], frozenset({scope}), human=scope == "confirm")

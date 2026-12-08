# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Read-only directional checks of confirmed connections using supplied schema evidence."""

import json

from .core import Graph
from .station_preview import _read_snapshot
from .station_scope import open_station


def _fields(schema, direction):
    value = schema.get(direction) if isinstance(schema, dict) else None
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        return None
    return set(value) if len(set(value)) == len(value) else None


def station_impact(state, station_id, contracts):
    """Compare required fields to outputs; missing evidence is not a failure.

    The trusted host supplies the schemas. Model-proposed schemas may be used
    for what-if preview only, not as evidence that an applied file changed.
    """
    if station_id not in state["nodes"]:
        raise KeyError("Unknown station")
    checks = []
    for edge_id, edge in sorted(state["edges"].items()):
        if station_id not in (edge["source"], edge["target"]) or not Graph.confirmed(edge):
            continue
        arcs = Graph.arcs(edge)
        if not arcs:
            checks.append({"edge_id": edge_id, "status": "unknown", "reason": "Unknown direction"})
            continue
        for source, target in arcs:
            output = _fields(contracts.get(source), "output")
            inputs = _fields(contracts.get(target), "input")
            missing = sorted(inputs - output) if inputs is not None and output is not None else []
            if inputs is None or output is None:
                status, reason = "unknown", "Missing declared input or output fields"
            elif missing:
                status, reason = "incompatible", "Required fields are not produced"
            else:
                status, reason = "compatible", "All required fields are produced"
            checks.append({
                "edge_id": edge_id, "source": source, "target": target,
                "status": status, "reason": reason, "missing_fields": missing,
            })
    return checks


def station_impact_view(checks, station_id, *, preview=False):
    """Presentation only: no canonical mutations or neighboring writes."""
    badges = {"compatible": ("🟢", "green"), "incompatible": ("🔴", "red"),
              "unknown": ("🟡", "amber")}
    rows = []
    for check in checks:
        status = check["status"]
        mark, color = badges[status]
        source, target = check.get("source"), check.get("target")
        label = f"{source} → {target}" if source and target else check["edge_id"]
        if preview and status == "incompatible":
            color, mark = "amber", "🟡"
            verb = "Would break"
        else:
            verb = {"compatible": "Compatible", "incompatible": "Broken", "unknown": "Unknown"}[
                status
            ]
        missing = check.get("missing_fields", [])
        details = ", ".join(repr(item) for item in missing)
        reason = f"{check['reason']}: {details}" if details else check["reason"]
        neighbor = target if source == station_id else source
        options = (
            ["revise_station_proposal", "leave_follow_up_open", "inspect_neighbor_read_only"]
            if status == "incompatible" else []
        )
        message = f"{mark} {label}: {verb}. {reason}."
        if options and neighbor:
            message += (
                f" Review {neighbor} separately, revise the current proposal, or leave a follow-up."
                " Any neighbor edit requires its own approval."
            )
        rows.append({
            **check, "color": color, "label": verb, "message": message,
            "neighbor": neighbor, "options": options,
        })
    return rows


def impact_from_station_files(
    graph, station_id, *, authorized_root, owned, references, contract_files, proposed=None,
):
    """Use only declared, validated contract files; never treat a preview as observed."""
    state = Graph(graph.db, read_only=True).get()
    open_station(
        graph, station_id, authorized_root=authorized_root, owned=owned, references=references,
    )
    affected = {station_id}
    for edge in state["edges"].values():
        endpoints = {edge["source"], edge["target"]}
        if station_id in endpoints and Graph.confirmed(edge):
            affected.update(endpoints)
    contracts = {}
    root = authorized_root.resolve(strict=True)
    focus_contract = contract_files.get(station_id)
    code_impact_unknown = proposed is not None and any(path != focus_contract for path in proposed)
    for node in sorted(affected):
        # A declared baseline schema is not evidence about the behavior of changed code.
        if node == station_id and code_impact_unknown:
            continue
        path = contract_files.get(node)
        if not path or path not in owned.get(node, ()):
            continue
        try:
            open_station(
                graph, node, authorized_root=root, owned=owned, references=references,
            )
            data = (
                proposed[path] if proposed is not None and node == station_id and path in proposed
                else _read_snapshot(root, path).decode("utf-8")
            )
            contracts[node] = json.loads(data)
        except (OSError, ValueError, KeyError):
            continue
    return station_impact_view(
        station_impact(state, station_id, contracts), station_id, preview=proposed is not None,
    )

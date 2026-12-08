# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Set up an allowlisted Copilot project workspace without modifying the source project."""

import argparse
import json
import re
import sys
from pathlib import Path

from neuro_net import Graph, Permit
from neuro_net.station_impact import impact_from_station_files
from neuro_net.station_scope import _file_key, _listed_file
from neuro_net.station_visual import project_map_html, project_visual


def load_plan(plan, root, *, allow_disconnected=False):
    with plan.open("rb") as stream:
        raw = stream.read(32_769)
    if len(raw) > 32_768:
        raise ValueError("The operator plan is too large")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != {"focus_station", "stations", "connectors"}:
        raise ValueError("Expected focus_station, stations and connectors")
    focus, stations, edges = data["focus_station"], data["stations"], data["connectors"]
    node_limit = 32
    if not isinstance(stations, dict) or not 1 <= len(stations) <= node_limit:
        raise ValueError(f"List between one and {node_limit} stations")
    if not allow_disconnected and (
        len(stations) < 2 or not isinstance(edges, list) or not edges
    ):
        raise ValueError(
            "No multi-station graph: declare at least two stations and one connection. "
            "A README-only plan renders one box. Use --allow-disconnected only if intentional."
        )
    if not isinstance(focus, str) or focus not in stations:
        raise ValueError("List the selected focus station in stations")
    owned, contracts, names = {}, {}, set()
    for key, station in stations.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", key):
            raise ValueError("Station IDs must be simple lowercase identifiers")
        if not isinstance(station, dict) or set(station) - {"files", "contract"}:
            raise ValueError("Each station needs files and an optional contract")
        paths = station.get("files")
        file_limit = 16
        if not isinstance(paths, list) or not 1 <= len(paths) <= file_limit:
            raise ValueError(f"Allowlist between one and {file_limit} exact files for {key}")
        for name in paths:
            if not isinstance(name, str) or not name or any(
                part.startswith(".") for part in name.split("/")
            ):
                raise ValueError("Use exact relative, non-hidden file paths")
            identity = _file_key(name)
            if identity in names:
                raise ValueError("Files must not be shared or aliased across stations")
            names.add(identity)
            _listed_file(root, name)
            if (root / name).stat().st_nlink != 1:
                raise PermissionError("Trial files must be exclusively linked")
        owned[key] = paths
        contract = station.get("contract")
        if contract is not None:
            if contract not in paths or not contract.endswith(".json"):
                raise ValueError("The schema contract must be one allowlisted JSON file")
            contracts[key] = contract
    edge_limit = 64
    if not isinstance(edges, list) or len(edges) > edge_limit:
        raise ValueError(f"Declare at most {edge_limit} connections")
    seen = set()
    for edge in edges:
        if not isinstance(edge, dict) or set(edge) != {"from", "to", "evidence"}:
            raise ValueError("Connections need from, to and operator evidence")
        start, end, evidence = edge["from"], edge["to"], edge["evidence"]
        if (not isinstance(start, str) or not isinstance(end, str)
            or start not in stations or end not in stations or start == end
            or (start, end) in seen
            or not isinstance(evidence, str) or not 1 <= len(evidence.strip()) <= 240):
            raise ValueError("Declare only unique explicit directional connections between planned stations")
        seen.add((start, end))
    return focus, owned, contracts, edges


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--destination", required=True, type=Path)
    parser.add_argument("--confirm-approved-source", action="store_true")
    parser.add_argument("--allow-disconnected", action="store_true",
                        help="Explicitly allow a one-node or no-connection graph")
    args = parser.parse_args()
    if not args.confirm_approved_source:
        parser.error("Confirm that you are authorized to expose the listed contents to your AI provider")
    root, plan, dest = (
        args.project.resolve(strict=True), args.plan.resolve(strict=True), args.destination.resolve()
    )
    if not root.is_dir() or plan.is_relative_to(root) or dest.is_relative_to(root):
        parser.error("Keep the plan and trial destination outside the source project")
    try:
        focus, owned, contracts, edges = load_plan(
            plan, root, allow_disconnected=args.allow_disconnected,
        )
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    dest.mkdir(mode=0o700)
    client = dest / "copilot-workspace"
    client.mkdir()
    db = dest / "graph.sqlite"
    db.touch(mode=0o600, exist_ok=False)
    graph = Graph(db)
    operator = Permit("project-operator", frozenset({"write", "confirm"}), human=True)
    graph.project_create(operator, "neurolink-project", root)
    for station, paths in owned.items():
        graph.node_propose(operator, station, "neurolink-project", "process",
                           [{"ref": paths[0], "basis": "declared"}])
    for index, edge in enumerate(edges):
        evidence = [{"ref": edge["evidence"], "basis": "declared"}]
        graph.connector_propose(operator, f"edge-{index}", edge["from"], edge["to"], "feeds", evidence)
        graph.connector_confirm(operator, f"edge-{index}", evidence)
    manifest = dest / "station-manifest.json"
    write_json(manifest, {"owned": owned, "references": {}, "contract_files": contracts})
    skill = client / ".github/skills/neuro-link/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes((Path(__file__).resolve().parents[1] / "skills/neuro-link/SKILL.md").read_bytes())
    tools = ["station_open", "station_read_file", "station_impact",
             "station_edit_preview", "project_graph"]
    write_json(client / ".mcp.json", {"mcpServers": {"neuroLink": {
        "type": "stdio", "command": sys.executable,
        "args": [
            "-m", "neuro_net.station_mcp", "--db", str(db), "--allow-root", str(root),
            "--manifest", str(manifest), "--project-visuals",
        ],
        "tools": tools,
    }}})
    checks = impact_from_station_files(
        graph, focus, authorized_root=root, owned=owned, references={}, contract_files=contracts,
    )
    diagram = project_visual(graph.get(), owned, selected=focus, checks=checks)
    report = dest / "project-map.html"
    report.write_text(project_map_html(diagram), encoding="utf-8")
    print(json.dumps({
        "open_in_vscode": str(client), "open_in_browser": str(report),
        "focus_station": focus, "stations": len(owned), "connections": len(edges),
    }))


if __name__ == "__main__":
    main()

# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Preview-only VS Code MCP endpoint. No edit or approval tool is registered."""

import argparse
import json
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from .core import Graph
from .station_impact import impact_from_station_files
from .station_preview import _read_snapshot, _text, preview_station_edit
from .station_scope import check_station_edit_scope, open_station
from .station_visual import project_visual

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False)


def create_preview_server(db, root, manifest, *, focus_station=None, project_visuals=False):
    root = Path(root).resolve(strict=True)
    db = Path(db).resolve(strict=True)
    manifest = Path(manifest).resolve(strict=True)
    if db.is_relative_to(root) or manifest.is_relative_to(root):
        raise ValueError("Keep the graph database and trusted manifest outside the project")
    graph = Graph(db, read_only=True)
    with manifest.open("rb") as source:
        raw = source.read(256 * 1024 + 1)
    if len(raw) > 256 * 1024:
        raise ValueError("Trusted manifest is too large")
    data = json.loads(raw)
    if set(data) != {"owned", "references", "contract_files"}:
        raise ValueError("Unexpected fields in the trusted station manifest")
    for key in ("owned", "references"):
        if not isinstance(data[key], dict) or any(
            not isinstance(paths, list) or not all(isinstance(p, str) for p in paths)
            for paths in data[key].values()
        ):
            raise ValueError("Manifest inventories must map stations to file lists")
    if not isinstance(data["contract_files"], dict) or not all(
        isinstance(path, str) for path in data["contract_files"].values()
    ):
        raise ValueError("Manifest contract_files must map stations to file names")
    scope = {"authorized_root": root, "owned": data["owned"], "references": data["references"]}
    if focus_station is not None and focus_station not in data["owned"]:
        raise ValueError("The operator must select a station listed in the manifest")

    def enforce_focus(station_id):
        if focus_station is not None and station_id != focus_station:
            raise PermissionError("Outside the operator-selected trial station")

    app = MCPServer(
        "NeuroLink Project",
        instructions="Open the requested station and preview changes only. Do not write files.",
    )

    @app.tool(annotations=READ)
    def station_open(station_id: str) -> dict:
        """List this station's owned files and read-only references."""
        enforce_focus(station_id)
        return open_station(graph, station_id, **scope)

    @app.tool(annotations=READ)
    def station_impact(station_id: str) -> dict:
        """Report confirmed directional compatibility using current declared schemas."""
        enforce_focus(station_id)
        return {
            "mode": "observed_schema",
            "connections": impact_from_station_files(
                graph, station_id, contract_files=data["contract_files"], **scope,
            ),
        }

    @app.tool(annotations=READ)
    def station_edit_preview(station_id: str, replacements: dict[str, str]) -> dict:
        """Preview changes to station-owned text files and their likely effects; never apply."""
        enforce_focus(station_id)
        result = preview_station_edit(graph, station_id, replacements, **scope)
        checks = impact_from_station_files(
            graph, station_id, contract_files=data["contract_files"], proposed=replacements, **scope,
        )
        payload = {"mode": "preview_only", "files": result["files"], "connections": checks}
        if project_visuals:
            payload["visual"] = project_visual(
                graph.get(), data["owned"], selected=station_id, checks=checks,
            )
        return payload

    if project_visuals:
        @app.tool(annotations=READ)
        def project_graph(station_id: str | None = None) -> dict:
            """Draw the approved station map, optionally checking one station's current links."""
            checks = ()
            if station_id is not None:
                enforce_focus(station_id)
                checks = impact_from_station_files(
                    graph, station_id, contract_files=data["contract_files"], **scope,
                )
            return project_visual(graph.get(), data["owned"], selected=station_id, checks=checks)

    if focus_station is not None or project_visuals:
        @app.tool(annotations=READ)
        def station_read_file(station_id: str, path: str) -> dict:
            """Read an exact, operator-allowlisted UTF-8 text file in the trial station."""
            enforce_focus(station_id)
            check_station_edit_scope(graph, station_id, [path], operation="edit", **scope)
            return {"path": path, "text": _text(_read_snapshot(root, path))}

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--allow-root", required=True)
    parser.add_argument("--manifest", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--focus-station", help="Operator-selected station for a local project trial")
    mode.add_argument("--project-visuals", action="store_true", help="Enable declared project map")
    args = parser.parse_args()
    create_preview_server(
        args.db, args.allow_root, args.manifest, focus_station=args.focus_station,
        project_visuals=args.project_visuals,
    ).run(transport="stdio")


if __name__ == "__main__":
    main()

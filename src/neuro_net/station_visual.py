# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Render operator-declared station IDs and directional status; no paths or code."""

import html
import math
import re

from .core import Graph

COLORS = {
    "Compatible": "#22834a", "Would break": "#b86200", "Broken": "#b72b40",
    "Unknown": "#946717", "Not checked": "#687587",
}


def project_visual(state, station_ids, *, selected=None, checks=()):
    """Return safe diagram text and structured rows for the same declared graph."""
    nodes = sorted(set(station_ids))
    if len(nodes) > 32 or any(not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", n) for n in nodes):
        raise ValueError("Project visualization requires up to 32 simple station IDs")
    ids = {station: f"n{i}" for i, station in enumerate(nodes)}
    statuses = {(r.get("source"), r.get("target"), r.get("edge_id")): r.get("label") for r in checks}
    rows = []
    lines = ["flowchart LR"]
    for station, node in ids.items():
        lines.append(f'  {node}["{station}"]')
    for edge_id, edge in sorted(state["edges"].items()):
        if not Graph.confirmed(edge):
            continue
        for source, target in Graph.arcs(edge):
            if source not in ids or target not in ids:
                continue
            label = statuses.get((source, target, edge_id), "Not checked")
            if label not in COLORS:
                label = "Unknown"
            index = len(rows)
            if index >= 64:
                raise ValueError("Project visualization supports up to 64 directional connections")
            rows.append({"from": source, "to": target, "status": label, "color": COLORS[label]})
            lines.append(f'  {ids[source]} -->|{label}| {ids[target]}')
            lines.append(f'  linkStyle {index} stroke:{COLORS[label]},stroke-width:3px')
    if selected in ids:
        lines.extend([
            "  classDef selected fill:#d9eafa,stroke:#225ea8,stroke-width:3px,color:#123458",
            f"  class {ids[selected]} selected",
        ])
    return {"stations": nodes, "selected": selected, "connections": rows,
            "mermaid": "\n".join(lines)}


def _layout(nodes, edges):
    """Lay out dependency chains left-to-right; use a ring for graphs with cycles."""
    successors = {node: set() for node in nodes}
    indegree = dict.fromkeys(nodes, 0)
    for edge in edges:
        start, end = edge["from"], edge["to"]
        if end not in successors[start]:
            successors[start].add(end)
            indegree[end] += 1
    depths = dict.fromkeys(nodes, 0)
    ready = sorted(node for node in nodes if not indegree[node])
    seen = 0
    while ready:
        node = ready.pop(0)
        seen += 1
        for target in sorted(successors[node]):
            depths[target] = max(depths[target], depths[node] + 1)
            indegree[target] -= 1
            if not indegree[target]:
                ready.append(target)
    if seen == len(nodes):
        columns = {}
        for node in nodes:
            columns.setdefault(depths[node], []).append(node)
        width = 200 * max(1, len(columns))
        height = 135 * max((len(column) for column in columns.values()), default=1) + 70
        return width, height, {
            node: (100 + level * 200, height / 2 + (i - (len(column)-1)/2) * 135)
            for level, column in columns.items() for i, node in enumerate(column)
        }
    radius = max(120, len(nodes) * 23)
    size = 2 * radius + 200
    mid = size / 2
    return size, size, {
        node: (mid + radius * math.cos(i * math.tau / len(nodes) - math.pi / 2),
               mid + radius * math.sin(i * math.tau / len(nodes) - math.pi / 2))
        for i, node in enumerate(nodes)
    }


def project_map_html(visual):
    """Offline topology view with station links and a text fallback."""
    nodes = visual["stations"]
    width, height, positions = _layout(nodes, visual["connections"])
    markers, arrows, vertices, details = [], [], [], []
    escape = html.escape
    for i, (label, color) in enumerate(COLORS.items()):
        markers.append(f'<marker id="arr{i}" viewBox="0 0 10 10" refX="9" refY="5" '
                       f'markerWidth="7" markerHeight="7" orient="auto"><path d="M0 0L10 5L0 10z" '
                       f'fill="{color}"/></marker>')
    status_index = {label: i for i, label in enumerate(COLORS)}
    for edge in visual["connections"]:
        start, end = edge["from"], edge["to"]
        if start == end:
            continue
        x1, y1 = positions[start]
        x2, y2 = positions[end]
        distance = math.hypot(x2 - x1, y2 - y1)
        # Stop outside the node, bring long links inward, offset reverse links.
        dx, dy = (x2 - x1) / distance, (y2 - y1) / distance
        color, idx = edge["color"], status_index[edge["status"]]
        arrows.append(
            f'<path d="M{x1 + dx*38:.1f} {y1 + dy*38:.1f} Q'
            f'{(x1+x2)/2 - dy*22:.1f} {(y1+y2)/2 + dx*22:.1f} '
            f'{x2 - dx*40:.1f} {y2 - dy*40:.1f}" fill="none" stroke="{color}" '
            f'stroke-width="3" marker-end="url(#arr{idx})"><title>'
            f'{escape(start)} to {escape(end)}: {escape(edge["status"])}</title></path>'
        )
    for station, (x, y) in positions.items():
        name = escape(station)
        short = escape(station if len(station) <= 10 else station[:8] + "…")
        fill = "#a9cdfb" if station == visual["selected"] else "#e0ecfc"
        vertices.append(f'<a href="#node-{name}"><circle cx="{x:.1f}" cy="{y:.1f}" r="38" '
                        f'fill="{fill}" stroke="#225ea8" stroke-width="2"/><title>{name}</title>'
                        f'<text x="{x:.1f}" y="{y + 5:.1f}" text-anchor="middle">{short}</text></a>')
        items = [
            f'<li>{escape(e["from"])} → {escape(e["to"])}: <strong>{escape(e["status"])}</strong></li>'
            for e in visual["connections"] if station in (e["from"], e["to"])
        ]
        listings = f'<ul>{"".join(items)}</ul>' if items else "<p>No declared connections.</p>"
        details.append(f'<section id="node-{name}"><h2>{name}</h2>{listings}</section>')
    legend = " · ".join(f'<span style="color:{color}">{label}</span>' for label, color in COLORS.items())
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>Neuro Net project map</title>'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<style>body{font:16px system-ui;margin:2rem auto;padding:0 1rem;max-width:75rem}'
        'svg{width:100%;height:auto;max-height:70vh;background:#f5f8fc;border:1px solid #ccd5df}'
        'svg text{fill:#123458;font-size:13px}section:target{background:#e0ecfc}a:hover circle'
        '{fill:#c7e0ff}section{padding:.25rem 1rem}h2{font-size:1.1rem}</style>'
        '<h1>Neuro Net project map</h1><p>Click a station to see its declared links. This offline '
        'map reflects checks supplied at export; live previews are in Copilot Chat.</p>'
        f'<p>{legend}</p><svg viewBox="0 0 {width} {height}" role="img" aria-label="Station dependencies">'
        f'<defs>{"".join(markers)}</defs>{"".join(arrows)}{"".join(vertices)}</svg>'
        f'{"".join(details)}</html>'
    )

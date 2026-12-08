---
name: neuro-link
description: Map a project into stations, navigate allowlisted files, visualize dependencies, and preview the impact of AI-proposed edits using the NeuroLink MCP server.
metadata:
  version: "0.2.0"
  author: Derrick Shen
  license: MPL-2.0
---

# NeuroLink Project Skill

**Current version: 0.2.0**

**Who we are:** NeuroLink is an independent project created and maintained by
Derrick Shen. The Skill works with your existing AI model; it is not a model
or an editor.

**Copyright © 2026 Derrick Shen. All rights not expressly granted under
the Mozilla Public License 2.0 are reserved.** The license applies to the
files distributed under it, not to your work projects or data.

## What it does

NeuroLink maps project stages to stations and connects them with directional,
evidence-backed dependencies. Open any approved station to see its inventory.
Read or preview changes only on the selected station's explicitly owned files.
Show the project graph, highlight the selected station, and distinguish a
predicted break from an observed mismatch in the declared schema.

## How to use it

1. Follow the repository README to install the MCP and generate a fresh
   VS Code workspace from your approved project plan. Enable only `neuroLink`.
2. Call `project_graph` for the declared project graph. Call `station_open`
   to inspect a station and `station_read_file` for its exact allowlisted
   file. Do not use the terminal or native file tools to fetch other files.
3. Your AI model proposes the replacement text. Preserve the source line
   endings. Call `station_edit_preview` with the selected station and only
   its owned files. Show the exact diff and the dependency assessment.
4. Render the exact `mermaid` or `visual.mermaid` returned by the tool, and
   show plain-text directional statuses alongside it. Use `station_impact`
   to check the existing declared contracts independently.

**Compatible** means checked and compatible; **Would break** means predicted
by the proposed change; **Broken** means a current declared mismatch, not a
verified runtime failure; **Unknown** means insufficient evidence; **Not
checked** means outside the selected check. Do not infer behavior from an
arbitrary code diff or invent nodes from a README. Offer a separate review
when another station is affected. Never edit neighboring files automatically.

NeuroLink's MCP tools do not apply file edits, issue approval, limit native
VS Code editing tools, or change the operator's plan. Follow organizational
policy for Copilot processing and do not send unauthorized code, plans or data.

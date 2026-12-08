# NeuroLink Project Skill

NeuroLink maps an existing project into stations, shows their directional
dependencies, and lets your AI assistant inspect a station and preview the
effect of a proposed change. It works with your existing Copilot model.
It does not edit your project files.

**Version:** 0.2.0

**Creator and maintainer:** Derrick Shen. NeuroLink is an independent project.

## Install

Use Git, VS Code with local Copilot and MCP enabled, and Python 3.11+. On
Windows run PowerShell on local NTFS. No WSL or admin commands are necessary
if the prerequisites are already approved. On macOS/Linux use
`python3` and `.venv/bin/python`.

```powershell
git clone https://github.com/ds3883/neurolink-skill.git
Set-Location neurolink-skill
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e '.[mcp]'
```

## Map your project

Create a local JSON plan *outside both repos*. Use only approved, low-risk
paths. Tool output may be processed by Copilot's model service even though the
MCP process is local. Do not include confidential files, credentials or
customer data unless specifically permitted for this workflow. Do not commit
your plan, generated workspace or company data to this repo.

List your actual stations and links. The optional `contract` must be one of
the station's owned files and a JSON object with `input` and/or `output`
arrays of field names. Replace these sample station paths with ones that
exist in your approved project copy:

```json
{
  "focus_station": "transform",
  "stations": {
    "extract": {"files": ["extract/output.json"], "contract": "extract/output.json"},
    "transform": {"files": ["transform/fields.json"], "contract": "transform/fields.json"},
    "report": {"files": ["report/input.json"], "contract": "report/input.json"}
  },
  "connectors": [
    {"from": "extract", "to": "transform", "evidence": "Transform consumes extract output"},
    {"from": "transform", "to": "report", "evidence": "Report consumes transform output"}
  ]
}
```

```powershell
$Project = 'C:\Path\To\ApprovedProjectCopy'
.\.venv\Scripts\python.exe scripts/setup_project.py --project "$Project" --plan "$HOME\neurolink-map.json" --destination "$HOME\neurolink-project-map" --confirm-approved-source
```

The command prints the graph counts and two paths. Use a fresh destination.
It rejects a one-README or no-connections map unless you explicitly pass
`--allow-disconnected`. It never guesses unlisted nodes or dependencies.

## See the graph and inspect a station

1. Open the printed `open_in_browser` HTML map. A linear pipeline appears
   left to right. Click a station to see its declared links. This file is an
   offline baseline, not a live editor.
2. In a separate local VS Code window, open only the printed
   `open_in_vscode` workspace. Start a clean Copilot Chat, turn off Allow all,
   and enable only the `neuroLink` MCP server.
3. Ask “Call project_graph for transform, show the map, and open that
   station. Preview a change to one output field without writing files.”
   Look for `project_graph` and `station_edit_preview` in the activity.
4. The live diagram shows **Would break** for proposed mismatches and
   **Broken** for current declared mismatches. **Unknown** means evidence is
   missing. A neighbor warning is a prompt to review, not permission to edit.
   Actual file writes are outside this MCP server's scope.

Copilot reads the [Skill instructions](skills/neuro-link/SKILL.md) from the
generated workspace. Your project contents, paths and outputs stay separate
from this GitHub repository.

## Rights and license

Copyright © 2026 Derrick Shen. All rights not expressly granted by the
[Mozilla Public License 2.0](LICENSE) are reserved.

# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Read-only station inventory. Only a trusted host supplies the file manifest."""

import os
import stat
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from unicodedata import normalize

from .core import Graph


def _listed_file(root: Path, name: str) -> str:
    path = PurePosixPath(name)
    if (
        not path.parts
        or path.is_absolute()
        or path.as_posix() != name
        or ".." in path.parts
        or any(c in name for c in ("\\", ":", "\0"))
    ):
        raise ValueError("Station files must use canonical project-relative paths")
    if os.name == "nt" and any(
        part.endswith((".", " ")) or PureWindowsPath(part).is_reserved()
        or any(ord(char) < 32 or char in '<>"|?*' for char in part)
        for part in path.parts
    ):
        raise ValueError("Station file names must be valid unaliased Windows names")
    current = root
    for part in path.parts:
        current = current / part
        metadata = current.lstat()
        if stat.S_ISLNK(metadata.st_mode) or (
            getattr(metadata, "st_file_attributes", 0)
            & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        ):
            raise PermissionError("Station inventory does not follow symlinks or reparse points")
    if not current.resolve(strict=True).is_relative_to(root) or not current.is_file():
        raise PermissionError("Station inventory requires a file in the project root")
    return name


def open_station(
    graph: Graph,
    station_id: str,
    *,
    authorized_root: Path,
    owned: Mapping[str, Sequence[str]],
    references: Mapping[str, Sequence[str]],
) -> dict[str, object]:
    """List exact station files, without reading file contents or authorizing writes.

    Do not accept the root or manifest from model input. A future content reader
    must recheck the chosen path when opening it; this inventory is not a permit.
    """
    if station_id not in owned:
        raise KeyError("Station has no trusted file inventory")
    state = Graph(graph.db, read_only=True).get()
    node = state["nodes"][station_id]
    project = state["projects"][node["project_id"]]
    root = authorized_root.resolve(strict=True)
    if not root.is_dir() or Path(project["root"]) != root:
        raise PermissionError("Station project is outside the authorized project root")

    station_owned = tuple(owned[station_id])
    station_refs = tuple(references.get(station_id, ()))
    if len(set(station_owned + station_refs)) != len(station_owned) + len(station_refs):
        raise ValueError("Station file inventory has duplicate or conflicting entries")
    other_owned = {name for station, names in owned.items() if station != station_id for name in names}
    if other_owned.intersection(station_owned):
        raise ValueError("Station file ownership is ambiguous")

    return {
        "station_id": station_id,
        "project_id": project["id"],
        "mode": "read_only",
        "owned_files": sorted(_listed_file(root, name) for name in station_owned),
        "reference_files": sorted(_listed_file(root, name) for name in station_refs),
    }



def _file_key(name: str) -> str:
    # Fail closed across host filesystems that alias case or Unicode spellings.
    return normalize("NFC", normalize("NFC", name).casefold())


def check_station_edit_scope(
    graph: Graph,
    station_id: str,
    paths: Sequence[str],
    *,
    operation: str,
    authorized_root: Path,
    owned: Mapping[str, Sequence[str]],
    references: Mapping[str, Sequence[str]],
) -> tuple[str, ...]:
    """Preflight exact existing owned paths; success is neither approval nor a write permit."""
    if operation != "edit":
        raise ValueError("Only proposed edits to existing files are supported")
    if isinstance(paths, (str, bytes)) or not paths:
        raise ValueError("Provide a non-empty sequence of proposed file paths")
    requested = tuple(paths)
    if not all(isinstance(name, str) for name in requested):
        raise ValueError("Each proposed path must be a string")
    if len(set(requested)) != len(requested):
        raise ValueError("Proposed paths must be unique")

    inventory = open_station(
        graph, station_id, authorized_root=authorized_root, owned=owned, references=references,
    )
    permitted = set(inventory["owned_files"])
    shared = {_file_key(name) for names in references.values() for name in names}
    other_owned = {
        _file_key(name) for station, names in owned.items() if station != station_id
        for name in names
    }
    keys = [_file_key(name) for name in permitted]
    ambiguous = {key for key in keys if keys.count(key) > 1}
    root = authorized_root.resolve(strict=True)
    for name in requested:
        # Reject unknown input before doing any filesystem lookup on that input.
        if name not in permitted or _file_key(name) in shared | other_owned | ambiguous:
            raise PermissionError("Proposed file is not exclusively owned by this station")
        if (root / name).stat().st_nlink != 1:
            raise PermissionError("Proposed file has more than one filesystem link")
    return requested

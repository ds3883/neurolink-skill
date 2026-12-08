# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Bounded, read-only review of AI-proposed station changes; no patch is applied."""

import hashlib
import os
import stat
from collections.abc import Mapping, Sequence
from contextlib import ExitStack
from difflib import unified_diff
from pathlib import Path

from .authorization import digest, redeem
from .core import Graph
from .station_scope import check_station_edit_scope

OPERATION = "station_file_edit"
MAX_FILES = 8
MAX_BYTES = 64 * 1024


def _read_snapshot(root: Path, path: str) -> bytes:
    """Use the checked relative name without following symlinks during the open."""
    if os.name == "nt":
        from ._windows_snapshot import read_snapshot

        return read_snapshot(root, path, MAX_BYTES)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    with ExitStack() as cleanup:
        parent = os.open(root, directory_flags)
        cleanup.callback(os.close, parent)
        parts = path.split("/")
        for part in parts[:-1]:
            parent = os.open(part, directory_flags, dir_fd=parent)
            cleanup.callback(os.close, parent)
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        fd = os.open(parts[-1], flags, dir_fd=parent)
        cleanup.callback(os.close, fd)
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise PermissionError("Preview requires a regular, exclusively linked file")
        if before.st_size > MAX_BYTES:
            raise ValueError("File is too large for this preview")
        with os.fdopen(fd, "rb", closefd=False) as source:
            content = source.read(MAX_BYTES + 1)
        after = os.fstat(fd)
        if len(content) > MAX_BYTES:
            raise ValueError("File is too large for this preview")
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns, before.st_nlink) != (
            after.st_size, after.st_mtime_ns, after.st_ctime_ns, after.st_nlink
        ):
            raise ValueError("File changed while being read; request a new preview")
        return content


def _text(content: bytes) -> str:
    if b"\0" in content:
        raise ValueError("Preview supports UTF-8 text only")
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("Preview supports UTF-8 text only") from exc


def preview_station_edit(
    graph: Graph,
    station_id: str,
    replacements: Mapping[str, str],
    *,
    authorized_root: Path,
    owned: Mapping[str, Sequence[str]],
    references: Mapping[str, Sequence[str]],
) -> dict:
    """The model supplies proposed text, never the root, manifest, or approval."""
    if not 1 <= len(replacements) <= MAX_FILES:
        raise ValueError("Provide between one and eight file proposals")
    paths = check_station_edit_scope(
        graph, station_id, tuple(replacements), operation="edit",
        authorized_root=authorized_root, owned=owned, references=references,
    )
    root = authorized_root.resolve(strict=True)
    identity = Graph(graph.db, read_only=True).node_get(station_id)["project_id"]
    files, changes = [], []
    for path in sorted(paths):
        proposed = replacements[path]
        if not isinstance(proposed, str) or len(proposed) > MAX_BYTES:
            raise ValueError("Replacement must be small UTF-8 text")
        after = proposed.encode("utf-8")
        if len(after) > MAX_BYTES:
            raise ValueError("Replacement is too large for this preview")
        to_text = _text(after)
        before = _read_snapshot(root, path)
        if before == after:
            raise ValueError("Proposal includes an unchanged file")
        from_text = _text(before)
        change = {
            "path": path,
            "before_sha256": hashlib.sha256(before).hexdigest(),
            "after_sha256": hashlib.sha256(after).hexdigest(),
        }
        lines = unified_diff(
            from_text.splitlines(keepends=True), to_text.splitlines(keepends=True),
            fromfile=f"a/{path}", tofile=f"b/{path}",
        )
        diff = "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in lines
        )
        changes.append(change)
        files.append({**change, "diff": diff})
    return {
        "mode": "preview_only",
        "files": files,
        "approval_operation": OPERATION,
        "approval_payload": {
            "project_id": identity,
            "root_fingerprint": digest({"root": str(root)}),
            "station_id": station_id,
            "changes": changes,
        },
    }


def redeem_station_preview(graph, approval_id, station_id, replacements, **trusted_scope) -> None:
    """Consume an exact operator approval against fresh bytes; never modify project files."""
    preview = preview_station_edit(graph, station_id, replacements, **trusted_scope)
    redeem(graph, approval_id, OPERATION, preview["approval_payload"])

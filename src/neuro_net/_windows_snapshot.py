# SPDX-FileCopyrightText: 2026 Derrick Shen
# SPDX-License-Identifier: MPL-2.0

"""Read bounded snapshots from a local NTFS workspace without following links."""

import ctypes as c
import re
from contextlib import ExitStack
from ctypes import wintypes as w


class FileInfo(c.Structure):
    _fields_ = [
        ("attributes", w.DWORD), ("created", w.FILETIME), ("accessed", w.FILETIME),
        ("written", w.FILETIME), ("volume", w.DWORD), ("size_high", w.DWORD),
        ("size_low", w.DWORD), ("links", w.DWORD), ("index_high", w.DWORD),
        ("index_low", w.DWORD),
    ]


class FileAttributeTagInfo(c.Structure):
    _fields_ = [("attributes", w.DWORD), ("reparse_tag", w.DWORD)]


def _bind(name, result, *args):
    func = getattr(c.WinDLL("kernel32", use_last_error=True), name)
    func.restype, func.argtypes = result, args
    return func


_create = _bind(
    "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, c.c_void_p,
    w.DWORD, w.DWORD, w.HANDLE,
)
_close = _bind("CloseHandle", w.BOOL, w.HANDLE)
_file_info = _bind("GetFileInformationByHandle", w.BOOL, w.HANDLE, c.POINTER(FileInfo))
_tag_info = _bind("GetFileInformationByHandleEx", w.BOOL, w.HANDLE, c.c_int, c.c_void_p, w.DWORD)
_final_path = _bind("GetFinalPathNameByHandleW", w.DWORD, w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD)
_drive_type = _bind("GetDriveTypeW", w.UINT, w.LPCWSTR)
_volume = _bind(
    "GetVolumeInformationW", w.BOOL, w.LPCWSTR, w.LPWSTR, w.DWORD,
    c.POINTER(w.DWORD), c.POINTER(w.DWORD), c.POINTER(w.DWORD), w.LPWSTR, w.DWORD,
)
_read = _bind(
    "ReadFile", w.BOOL, w.HANDLE, c.c_void_p, w.DWORD, c.POINTER(w.DWORD), c.c_void_p,
)

INVALID_HANDLE = c.c_void_p(-1).value
READ_ATTRIBUTES, READ_DATA = 0x80, 0x80000000
SHARE_READ, SHARE_WRITE = 1, 2
OPEN_EXISTING = 3
BACKUP_SEMANTICS, OPEN_REPARSE_POINT = 0x02000000, 0x00200000
DIRECTORY, REPARSE_POINT = 0x10, 0x400
FILE_ATTRIBUTE_TAG_INFO = 9
DRIVE_FIXED = 3
EXTENDED = "\\\\?\\"


def _info(handle):
    tag, data = FileAttributeTagInfo(), FileInfo()
    # Inspect the open object, not another path lookup. Check the tag first:
    # GetFileInformationByHandle can report the target for some reparse points.
    if not _tag_info(handle, FILE_ATTRIBUTE_TAG_INFO, c.byref(tag), c.sizeof(tag)):
        raise c.WinError(c.get_last_error())
    if tag.attributes & REPARSE_POINT:
        raise PermissionError("Station preview does not follow Windows reparse points")
    if not _file_info(handle, c.byref(data)):
        raise c.WinError(c.get_last_error())
    return data


def _hold(cleanup, path, *, directory):
    access = READ_ATTRIBUTES if directory else READ_DATA
    share = (SHARE_READ | SHARE_WRITE) if directory else SHARE_READ
    # Do not share deletion: hold the path components in place through the read.
    expected = EXTENDED + str(path)
    handle = _create(
        expected, access, share, None, OPEN_EXISTING,
        OPEN_REPARSE_POINT | (BACKUP_SEMANTICS if directory else 0), None,
    )
    if handle == INVALID_HANDLE:
        raise c.WinError(c.get_last_error())
    cleanup.callback(_close, handle)
    info = _info(handle)
    if bool(info.attributes & DIRECTORY) != directory:
        raise PermissionError("Unexpected Windows file type")
    actual = c.create_unicode_buffer(32768)
    length = _final_path(handle, actual, len(actual), 0)
    if not length or length >= len(actual):
        raise PermissionError("Could not verify the opened Windows path")
    # Exact spelling is intentional. Windows can host case-sensitive directories;
    # casefolding here could conflate two different paths.
    if actual.value != expected:
        raise PermissionError("Windows path differs from the exact approved path")
    return handle, info


def read_snapshot(root, name, max_bytes):
    if not re.fullmatch(r"[A-Za-z]:", root.drive):
        raise PermissionError("Windows pilot requires a local drive path")
    volume_root = root.anchor
    filesystem = c.create_unicode_buffer(64)
    if _drive_type(volume_root) != DRIVE_FIXED or not _volume(
        volume_root, None, 0, None, None, None, filesystem, len(filesystem)
    ) or filesystem.value != "NTFS":
        raise PermissionError("Windows pilot requires a local fixed NTFS drive")
    parts = name.split("/")
    with ExitStack() as cleanup:
        base = type(root)(volume_root)
        # Lock each directory from the volume root down, including the workspace
        # itself. No directory is opened through an unchecked descendant.
        _, parent = _hold(cleanup, base, directory=True)
        for part in (*root.parts[1:], *parts[:-1]):
            base /= part
            _, child = _hold(cleanup, base, directory=True)
            if child.volume != parent.volume:
                raise PermissionError("Station preview may not cross Windows volumes")
            parent = child
        handle, before = _hold(cleanup, base / parts[-1], directory=False)
        if before.volume != parent.volume or before.links != 1:
            raise PermissionError("Preview requires a regular, exclusively linked file")
        if (before.size_high << 32 | before.size_low) > max_bytes:
            raise ValueError("File is too large for this preview")
        buffer = c.create_string_buffer(max_bytes + 1)
        count = w.DWORD()
        if not _read(handle, buffer, len(buffer), c.byref(count), None):
            raise c.WinError(c.get_last_error())
        after = _info(handle)
        if count.value > max_bytes:
            raise ValueError("File is too large for this preview")
        if (
            before.size_high != after.size_high or before.size_low != after.size_low
            or before.written.dwHighDateTime != after.written.dwHighDateTime
            or before.written.dwLowDateTime != after.written.dwLowDateTime
            or count.value != before.size_low or after.links != 1
        ):
            raise ValueError("File changed while being read; request a new preview")
        return buffer.raw[:count.value]

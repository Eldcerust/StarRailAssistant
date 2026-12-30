# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
"""Find Windows programs that run under Wine / Proton.

A Wine process is ``wine64-preloader`` on disk. Its Windows executable shows up
as ``argv[0]`` (``Z:\\games\\StarRail\\...\\StarRail.exe``) and, truncated to 15
characters, as the process name.
"""

from __future__ import annotations

import os
import re

import psutil

_COMM_LENGTH = 15
_SEPARATORS = re.compile(r"[\\/]")


def _basename(path: str) -> str:
    return _SEPARATORS.split(path.strip().strip('"'))[-1]


def windows_exe_name(name: str, cmdline) -> str:
    """Return the Windows executable name of a process, or its Linux name."""
    # Only argv[0] counts: the Proton, Steam and reaper wrappers all carry the
    # game path as a later argument.
    if cmdline:
        first = _basename(cmdline[0])
        if first.lower().endswith(".exe"):
            return first
    return name or ""


def windows_exe_path(cmdline) -> str:
    """Best effort Linux path for the executable named in ``argv[0]``."""
    if not cmdline:
        return ""
    path = cmdline[0].strip().strip('"')
    if not path.lower().endswith(".exe"):
        return ""
    if path[:2].lower() == "z:":
        # Wine maps Z: to the filesystem root.
        path = path[2:]
    return path.replace("\\", "/")


def matches(name: str, cmdline, targets: set[str]) -> str:
    """Return the matching executable name for ``targets`` (casefolded), or ``""``."""
    exe = windows_exe_name(name, cmdline)
    if exe.casefold() in targets:
        return exe
    # Wine may leave only the truncated process name behind.
    if name and len(name) == _COMM_LENGTH:
        for target in targets:
            if target.startswith(name.casefold()):
                return target
    return ""


def find_processes(names) -> list[dict]:
    """Return processes running one of ``names``, earlier names first."""
    if isinstance(names, str):
        names = [names]
    order = {str(name).casefold(): index for index, name in enumerate(names or []) if name}
    if not order:
        return []
    targets = set(order)
    found = []
    uid = os.getuid()
    for process in psutil.process_iter(["pid", "name", "cmdline", "uids", "status"]):
        info = process.info
        uids = info.get("uids")
        if uids is None or uids.real != uid or info["status"] == psutil.STATUS_ZOMBIE:
            continue
        cmdline = info.get("cmdline") or []
        matched = matches(info.get("name") or "", cmdline, targets)
        if matched:
            found.append(
                {
                    "pid": info["pid"],
                    "name": matched,
                    "exe": windows_exe_path(cmdline) or matched,
                }
            )
    found.sort(key=lambda item: (order.get(item["name"].casefold(), len(order)), item["pid"]))
    return found


def environ(pid: int) -> dict[str, str]:
    try:
        return psutil.Process(pid).environ()
    except (psutil.Error, OSError):
        return {}

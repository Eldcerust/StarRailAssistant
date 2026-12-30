# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
import os
from dataclasses import dataclass

from . import processes, x11

DISPLAY_ENV = "SRA_DISPLAY"
_MIN_WINDOW_SIDE = 200


@dataclass(frozen=True)
class GameTarget:
    """A located game process and, when it is an X client, its window."""

    wid: int
    pid: int
    name: str
    exe: str
    display: str | None
    # True when the game has an X server to itself (gamescope), so focus cannot
    # be taken by another application.
    isolated: bool = False
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    viewable: bool = False
    title: str = ""


def game_display(env: dict[str, str]) -> tuple[str | None, bool]:
    """Return the X display the game uses and whether it is private to the game."""
    host = os.environ.get("DISPLAY")
    display = os.environ.get(DISPLAY_ENV) or env.get("DISPLAY") or host
    # gamescope 的私有显示器不可回退到宿主桌面。
    isolated = bool(env.get("GAMESCOPE_WAYLAND_DISPLAY")) and _display_number(
        display
    ) != _display_number(host)
    return display, isolated


def _display_number(display: str | None) -> str:
    """``:0``, ``:0.0`` and ``unix:0`` are the same server."""
    return str(display or "").rpartition(":")[2].partition(".")[0]


def _as_list(names) -> list[str]:
    if not names:
        return []
    return [names] if isinstance(names, str) else [str(name) for name in names if name]


def window_classes(name: str, app_id: str = "") -> set[str]:
    """Window classes a Proton window of program ``name`` can have."""
    classes = {name.casefold()}
    if app_id and app_id != "0":
        classes.add(f"steam_app_{app_id}")
    return classes


def pick_window(
    windows, pid: int, name: str, selected: int = 0, app_id: str = ""
) -> x11.XWindowInfo | None:
    """Choose the game's window: by owning process, else by window class."""
    usable = [w for w in windows if min(w.width, w.height) >= _MIN_WINDOW_SIDE]
    owned = [w for w in usable if pid and w.pid == pid]
    if not owned:
        # Flatpak Steam runs in its own PID namespace, so _NET_WM_PID will not
        # match. Wine names the window class after the executable, and Proton
        # started by Steam uses steam_app_<id>.
        classes = window_classes(name, app_id)
        owned = [w for w in usable if classes & {part.casefold() for part in w.wm_class}]
    if not owned:
        return None
    for window in owned:
        if window.wid == selected:
            return window
    return max(owned, key=lambda w: (w.viewable, bool(w.title), w.width * w.height))


def find_game_target(exe_names, selected_wid: int = 0):
    """Locate the first running program in ``exe_names`` and its window."""
    for process in processes.find_processes(_as_list(exe_names)):
        env = processes.environ(process["pid"])
        display, isolated = game_display(env)
        server = x11.server(display)
        host = os.environ.get("DISPLAY")
        if server is None and not isolated and host and display != host:
            display, server = host, x11.server(host)
        if server is not None:
            try:
                windows = server.client_windows()
                window = pick_window(
                    windows,
                    process["pid"],
                    process["name"],
                    selected_wid,
                    env.get("SteamAppId", ""),
                )
            except x11.X_ERRORS:
                x11.drop_server(display)
                window = None
            if window is not None:
                return GameTarget(
                    wid=window.wid,
                    pid=process["pid"],
                    name=process["name"],
                    exe=process["exe"],
                    display=display,
                    isolated=isolated,
                    x=window.x,
                    y=window.y,
                    width=window.width,
                    height=window.height,
                    viewable=window.viewable,
                    title=window.title,
                )
    return None

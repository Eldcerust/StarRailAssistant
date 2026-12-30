# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
"""Window management and synthetic input on an X server.

Proton runs games as X11 clients by default, so on Wayland desktops the game
window lives on XWayland (or on the private XWayland of gamescope). This module
talks to that server with the core protocol, EWMH and the XTEST extension.
"""

from __future__ import annotations

import os
import threading
from contextlib import suppress
from dataclasses import dataclass

from loguru import logger
from Xlib import XK, X
from Xlib import display as xdisplay
from Xlib.error import ConnectionClosedError, DisplayError, XError
from Xlib.ext import xtest
from Xlib.protocol import event as xevent


# ISO_Level3_Shift (AltGr) is not in the default keysym groups.
XK.load_keysym_group("xkb")

_MAX_TREE_DEPTH = 4
# X errors raised by racing a window that is closing, plus a lost connection.
X_ERRORS = (XError, DisplayError, ConnectionClosedError, OSError, AttributeError)


@dataclass(frozen=True)
class XWindowInfo:
    wid: int
    pid: int
    wm_class: tuple[str, str]
    title: str
    viewable: bool
    x: int
    y: int
    width: int
    height: int


class XServer:
    """One connection to an X server, safe to share between threads."""

    def __init__(self, name: str):
        self.name = name
        self.lock = threading.RLock()
        self.display = xdisplay.Display(name)
        self.display.set_error_handler(self._on_error)
        self.root = self.display.screen().root
        self._atoms: dict[str, int] = {}
        self.has_xtest = self.display.has_extension("XTEST")

    def _on_error(self, error, request=None):
        logger.debug(f"X error on {self.name}: {error}")

    def close(self):
        with self.lock, suppress(*X_ERRORS):
            self.display.close()

    def atom(self, name: str) -> int:
        atom = self._atoms.get(name)
        if atom is None:
            atom = self._atoms[name] = self.display.intern_atom(name)
        return atom

    def window(self, wid: int):
        return self.display.create_resource_object("window", wid)

    def screen_size(self) -> tuple[int, int]:
        screen = self.display.screen()
        return screen.width_in_pixels, screen.height_in_pixels

    # -- discovery ---------------------------------------------------------

    def _cardinals(self, window, name: str) -> list[int]:
        prop = window.get_full_property(self.atom(name), X.AnyPropertyType)
        return list(prop.value) if prop is not None and prop.format == 32 else []

    def _title(self, window) -> str:
        prop = window.get_full_property(self.atom("_NET_WM_NAME"), self.atom("UTF8_STRING"))
        if prop is not None:
            value = prop.value
            return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        name = window.get_wm_name()
        if isinstance(name, bytes):
            return name.decode("utf-8", "replace")
        return name or ""

    def info(self, wid: int) -> XWindowInfo | None:
        with self.lock:
            try:
                window = self.window(wid)
                geometry = window.get_geometry()
                attributes = window.get_attributes()
                origin = self.root.translate_coords(window, 0, 0)
                pid = self._cardinals(window, "_NET_WM_PID")
                return XWindowInfo(
                    wid=wid,
                    pid=pid[0] if pid else 0,
                    wm_class=window.get_wm_class() or ("", ""),
                    title=self._title(window),
                    viewable=attributes.map_state == X.IsViewable,
                    x=origin.x,
                    y=origin.y,
                    width=geometry.width,
                    height=geometry.height,
                )
            except X_ERRORS:
                return None

    def client_windows(self) -> list[XWindowInfo]:
        """Return application windows. Window managers reparent them, so walk the tree."""
        found: list[int] = []
        with self.lock:
            # A failure of the root query means the connection is unusable, so
            # it is allowed to propagate. Other windows may close while walking.
            pending = [(child, 1) for child in self.root.query_tree().children]
            while pending:
                window, depth = pending.pop()
                try:
                    if window.get_wm_class() or window.get_full_property(
                        self.atom("_NET_WM_PID"), X.AnyPropertyType
                    ):
                        found.append(window.id)
                    if depth < _MAX_TREE_DEPTH:
                        pending.extend((c, depth + 1) for c in window.query_tree().children)
                except X_ERRORS:
                    continue
            infos = (self.info(wid) for wid in found)
            return [info for info in infos if info is not None]

    # -- focus -------------------------------------------------------------

    def active_window(self) -> int:
        with self.lock:
            try:
                value = self._cardinals(self.root, "_NET_ACTIVE_WINDOW")
            except X_ERRORS:
                return 0
            return value[0] if value else 0

    def focus_window(self) -> int:
        with self.lock:
            try:
                focus = self.display.get_input_focus().focus
            except X_ERRORS:
                return 0
            return getattr(focus, "id", 0)

    def supports_active_window(self) -> bool:
        with self.lock:
            try:
                return self.atom("_NET_ACTIVE_WINDOW") in self._cardinals(
                    self.root, "_NET_SUPPORTED"
                )
            except X_ERRORS:
                return False

    def is_descendant(self, wid: int, ancestor: int) -> bool:
        with self.lock:
            try:
                window = self.window(wid)
                for _ in range(_MAX_TREE_DEPTH * 2):
                    if window.id == ancestor:
                        return True
                    window = window.query_tree().parent
                    if not window or window.id == self.root.id:
                        return False
            except X_ERRORS:
                return False
        return False

    def is_active(self, wid: int) -> bool:
        """Whether keyboard input would currently reach ``wid``."""
        if not wid:
            return False
        if self.supports_active_window():
            # Wayland compositors clear this while a Wayland native window has focus.
            return self.active_window() == wid
        focus = self.focus_window()
        return focus > 1 and self.is_descendant(focus, wid)

    def activate(self, wid: int) -> None:
        with self.lock, suppress(*X_ERRORS):
            window = self.window(wid)
            window.map()
            if self.supports_active_window():
                message = xevent.ClientMessage(
                    window=window,
                    client_type=self.atom("_NET_ACTIVE_WINDOW"),
                    # Source 2 is "pager", which window managers do not refuse.
                    data=(32, [2, X.CurrentTime, 0, 0, 0]),
                )
                self.root.send_event(
                    message,
                    event_mask=X.SubstructureRedirectMask | X.SubstructureNotifyMask,
                )
            else:
                window.configure(stack_mode=X.Above)
                window.set_input_focus(X.RevertToPointerRoot, X.CurrentTime)
            self.display.sync()

    def resize(self, wid: int, width: int, height: int) -> None:
        with self.lock, suppress(*X_ERRORS):
            self.window(wid).configure(width=width, height=height)
            self.display.sync()

    # -- input ---------------------------------------------------------------

    def keycode_for_keysym_name(self, name: str) -> int:
        keysym = XK.string_to_keysym(name)
        if not keysym:
            return 0
        with self.lock:
            return self.display.keysym_to_keycode(keysym)

    def fake_key(self, keycode: int, pressed: bool) -> None:
        with self.lock:
            xtest.fake_input(self.display, X.KeyPress if pressed else X.KeyRelease, keycode)
            self.display.sync()

    def fake_button(self, button: int, pressed: bool) -> None:
        with self.lock:
            xtest.fake_input(self.display, X.ButtonPress if pressed else X.ButtonRelease, button)
            self.display.sync()

    def fake_motion(self, x: int, y: int) -> None:
        with self.lock:
            xtest.fake_input(self.display, X.MotionNotify, 0, x=int(x), y=int(y), root=self.root)
            self.display.sync()

    def fake_relative_motion(self, dx: int, dy: int) -> None:
        with self.lock:
            # detail=1 makes the coordinates relative.
            xtest.fake_input(self.display, X.MotionNotify, 1, x=int(dx), y=int(dy))
            self.display.sync()

    def pointer_position(self) -> tuple[int, int]:
        with self.lock:
            pointer = self.root.query_pointer()
            return pointer.root_x, pointer.root_y

    def pressed_keycodes(self) -> set[int]:
        with self.lock:
            keymap = self.display.query_keymap()
        return {
            byte_index * 8 + bit
            for byte_index, byte in enumerate(keymap)
            for bit in range(8)
            if byte & (1 << bit)
        }


_servers: dict[str, XServer] = {}
# Displays already reported as unreachable: they are retried on every poll.
_failed: set[str] = set()
_servers_lock = threading.Lock()


def server(name: str | None = None) -> XServer | None:
    """Return a shared connection to the X server ``name`` (default: ``$DISPLAY``)."""
    name = name or os.environ.get("DISPLAY")
    if not name:
        return None
    with _servers_lock:
        current = _servers.get(name)
        if current is None:
            try:
                current = _servers[name] = XServer(name)
            except Exception as error:
                if name not in _failed:
                    _failed.add(name)
                    logger.error(f"Cannot connect to X display {name}: {error}")
                return None
        return current


def drop_server(name: str) -> None:
    """Forget a connection that died, for example because gamescope exited."""
    with _servers_lock:
        current = _servers.pop(name, None)
    if current is not None:
        current.close()

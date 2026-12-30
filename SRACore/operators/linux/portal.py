# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
"""xdg-desktop-portal client for native Wayland capture and input.

Used when the game is not an X client (``PROTON_ENABLE_WAYLAND=1``) or XWayland
capture does not work. ScreenCast provides a PipeWire stream of the window the
user picks. RemoteDesktop, where the desktop offers it (GNOME, KDE Plasma),
sends keyboard and pointer input to the focused window.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import subprocess
import threading
from collections import deque
from contextlib import suppress

import numpy as np
from loguru import logger

from SRACore.util.const import AppDataDir as USER_DATA_DIR
from time import monotonic


_BUS_NAME = "org.freedesktop.portal.Desktop"
_PATH = "/org/freedesktop/portal/desktop"
_SCREENCAST = "org.freedesktop.portal.ScreenCast"
_REMOTE_DESKTOP = "org.freedesktop.portal.RemoteDesktop"
_DIALOG_TIMEOUT = 180
_CALL_TIMEOUT = 10
_DEVICE_KEYBOARD_AND_POINTER = 1 | 2
_SOURCE_WINDOW = 2
_SOURCE_MONITOR_AND_WINDOW = 1 | 2
_PERSIST_UNTIL_REVOKED = 2
_CURSOR_HIDDEN = 1
_MAX_FRAME_RATE = 30
_RETRY_SECONDS = 5
_TOKEN_FILE = USER_DATA_DIR / "linux_portal.json"

IDLE, STARTING, READY, FAILED = "idle", "starting", "ready", "failed"


class PortalError(RuntimeError):
    pass


class PortalCancelled(PortalError):
    """The user dismissed a system dialog, so do not ask again by itself."""


def _load_token() -> str:
    try:
        return str(json.loads(_TOKEN_FILE.read_text(encoding="utf-8"))["restore_token"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def _save_token(token: str) -> None:
    try:
        _TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        _TOKEN_FILE.write_text(json.dumps({"restore_token": token}), encoding="utf-8")
        _TOKEN_FILE.chmod(0o600)
    except OSError as error:
        logger.warning(f"Could not store the portal restore token: {error}")


def read_pnm_frame(stream) -> np.ndarray | None:
    """Read one binary PPM frame and return it as BGR, or None at end of stream."""

    def token() -> bytes:
        result = bytearray()
        while True:
            char = stream.read(1)
            if not char:
                return b""
            if char.isspace():
                if result:
                    return bytes(result)
                continue
            result += char

    magic = token()
    if not magic:
        return None
    if magic != b"P6":
        raise PortalError(f"Unexpected frame header {magic[:8]!r}")
    width, height, maximum = token(), token(), token()
    if maximum != b"255":
        raise PortalError("Unexpected frame format")
    width, height = int(width), int(height)
    size = width * height * 3
    data = bytearray(size)
    view = memoryview(data)
    received = 0
    while received < size:
        count = stream.readinto(view[received:])
        if not count:
            return None
        received += count
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)[:, :, ::-1].copy()


class PortalSession:
    """One shared portal session: a PipeWire video stream plus optional input."""

    def __init__(self):
        self._state_lock = threading.RLock()
        self._bus_lock = threading.RLock()
        self._state = IDLE
        # Incremented by close(), so a start that was abandoned changes nothing.
        self._generation = 0
        self._retry_at = None
        self.cancelled = False
        self._reset()

    def _reset(self):
        self._bus = None
        self._session = ""
        self._process: subprocess.Popen | None = None
        self._frame: np.ndarray | None = None
        self.node_id = 0
        self.stream_size = (0, 0)
        self.has_input = False
        self.error = ""

    @property
    def state(self) -> str:
        return self._state

    # -- lifecycle -----------------------------------------------------------

    def start(self, *, need_input: bool = True) -> None:
        """Start in the background; the user may need to answer a system dialog.

        A failed session is retried after a pause, unless the user cancelled it;
        ``close()`` (or selecting the capture method again) clears that.
        """
        with self._state_lock:
            if self._state == FAILED:
                if self.cancelled or monotonic() < self._retry_at:
                    return
            elif self._state != IDLE:
                return
            self._state = STARTING
            generation = self._generation
        threading.Thread(
            target=self._run_start,
            args=(generation, need_input),
            name="portal_session",
            daemon=True,
        ).start()

    def _run_start(self, generation: int, need_input: bool):
        try:
            self._open(generation, need_input=need_input)
        except Exception as error:
            self._fail(generation, str(error), cancelled=isinstance(error, PortalCancelled))

    def _fail(self, generation: int, error: str, cancelled: bool = False) -> None:
        with self._state_lock:
            if generation != self._generation:
                return
            logger.error(f"Screen sharing failed: {error}")
            self.close()
            self.error = error
            self.cancelled = cancelled
            self._retry_at = monotonic() + _RETRY_SECONDS
            self._state = FAILED

    def close(self) -> None:
        with self._state_lock:
            process, bus = self._process, self._bus
            self._generation += 1
            self.cancelled = False
            self._reset()
            self._state = IDLE
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
        if bus is not None:
            # The portal closes the session when the connection goes away.
            with suppress(OSError):
                bus.close()

    # -- D-Bus ---------------------------------------------------------------

    @staticmethod
    def _call(bus, interface: str, method: str, signature: str, body: tuple):
        from jeepney import DBusAddress, new_method_call
        from jeepney.low_level import MessageType

        address = DBusAddress(_PATH, bus_name=_BUS_NAME, interface=interface)
        message = new_method_call(address, method, signature, body)
        reply = bus.send_and_get_reply(message, timeout=_CALL_TIMEOUT)
        if reply.header.message_type == MessageType.error:
            raise PortalError(f"{method}: {reply.body}")
        return reply.body

    def _request(self, bus, interface, method, signature, args: tuple, options: dict) -> dict:
        """Call a portal method and wait for the Response signal of its request."""
        from jeepney import MatchRule
        from jeepney.bus_messages import message_bus

        token = "sra" + secrets.token_hex(8)
        sender = bus.unique_name.lstrip(":").replace(".", "_")
        rule = MatchRule(
            type="signal",
            interface="org.freedesktop.portal.Request",
            member="Response",
            path=f"{_PATH}/request/{sender}/{token}",
        )
        options = {**options, "handle_token": ("s", token)}
        bus.send_and_get_reply(message_bus.AddMatch(rule), timeout=_CALL_TIMEOUT)
        with bus.filter(rule, queue=deque()) as responses:
            self._call(bus, interface, method, signature, (*args, options))
            response = bus.recv_until_filtered(responses, timeout=_DIALOG_TIMEOUT)
        code, results = response.body
        if code == 1:
            raise PortalCancelled(f"{method} was cancelled by the user")
        if code:
            raise PortalError(f"{method} was rejected")
        return results

    def _open(self, generation: int, *, need_input: bool = True):
        from jeepney.io.blocking import open_dbus_connection

        if shutil.which("gst-launch-1.0") is None:
            raise PortalError(
                "gst-launch-1.0 not found; install GStreamer with the PipeWire and "
                "'bad' plugin sets (pipewiresrc, pnmenc)"
            )
        bus = open_dbus_connection(bus="SESSION", enable_fds=True)
        with self._state_lock:
            if generation != self._generation:
                bus.close()
                return
            self._bus = bus
        if need_input:
            try:
                handle = self._create_session(bus, _REMOTE_DESKTOP)
                remote = True
            except PortalCancelled:
                raise
            except PortalError as error:
                logger.warning(f"RemoteDesktop portal unavailable, capture only: {error}")
                handle = self._create_session(bus, _SCREENCAST)
                remote = False
        else:
            # Capture-only ScreenCast allows selecting a single window on KDE Plasma
            # (RemoteDesktop restricts selection to whole monitors).
            handle = self._create_session(bus, _SCREENCAST)
            remote = False

        token = _load_token()
        persist = {"persist_mode": ("u", _PERSIST_UNTIL_REVOKED)}
        if token:
            persist["restore_token"] = ("s", token)
        source = {
            "types": ("u", _SOURCE_MONITOR_AND_WINDOW if remote else _SOURCE_WINDOW),
            "multiple": ("b", False),
            "cursor_mode": ("u", _CURSOR_HIDDEN),
        }
        if remote:
            self._request(
                bus,
                _REMOTE_DESKTOP,
                "SelectDevices",
                "oa{sv}",
                (handle,),
                {"types": ("u", _DEVICE_KEYBOARD_AND_POINTER), **persist},
            )
        else:
            source.update(persist)
        self._request(bus, _SCREENCAST, "SelectSources", "oa{sv}", (handle,), source)
        starter = _REMOTE_DESKTOP if remote else _SCREENCAST
        results = self._request(bus, starter, "Start", "osa{sv}", (handle, ""), {})

        streams = results.get("streams", ("a(ua{sv})", []))[1]
        if not streams:
            raise PortalError("No window or screen was shared")
        node_id, properties = streams[0]
        if new_token := results.get("restore_token", ("s", ""))[1]:
            _save_token(new_token)

        (fd,) = self._call(bus, _SCREENCAST, "OpenPipeWireRemote", "oa{sv}", (handle, {}))
        fd = fd.to_raw_fd()
        with self._state_lock:
            if generation != self._generation:
                os.close(fd)
                return
            self._session = handle
            self.node_id = node_id
            self.stream_size = tuple(properties.get("size", ("(ii)", (0, 0)))[1])
            self.has_input = remote and bool(results.get("devices", ("u", 0))[1] & 3)
        self._start_pipeline(fd, generation)

    def _create_session(self, bus, interface) -> str:
        results = self._request(
            bus,
            interface,
            "CreateSession",
            "a{sv}",
            (),
            {"session_handle_token": ("s", "sra" + secrets.token_hex(8))},
        )
        return results["session_handle"][1]

    # -- video ---------------------------------------------------------------

    def _start_pipeline(self, fd: int, generation: int):
        command = [
            "gst-launch-1.0",
            "-q",
            "pipewiresrc",
            f"fd={fd}",
            f"path={self.node_id}",
            "always-copy=true",
            "!",
            "videorate",
            "drop-only=true",
            f"max-rate={_MAX_FRAME_RATE}",
            "!",
            "videoconvert",
            "!",
            "video/x-raw,format=RGB",
            "!",
            "pnmenc",
            "!",
            "fdsink",
            "fd=1",
        ]
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, pass_fds=(fd,))
        finally:
            os.close(fd)
        with self._state_lock:
            if generation != self._generation:
                process.kill()
                return
            self._process = process
            self._state = READY
        threading.Thread(
            target=self._read_frames,
            args=(process, generation),
            name="portal_frames",
            daemon=True,
        ).start()

    def _read_frames(self, process, generation: int):
        error = "the video pipeline stopped"
        try:
            while True:
                frame = read_pnm_frame(process.stdout)
                if frame is None:
                    break
                if generation != self._generation:
                    return
                self._frame = frame
        except Exception as exception:
            error = str(exception)
        self._fail(generation, f"Screen capture ended: {error}")

    def latest_frame(self) -> np.ndarray | None:
        # PipeWire sends frames only when the window changes, so keep returning
        # the newest one.
        return self._frame

    def wait_for_frame(self, timeout: float) -> np.ndarray | None:
        deadline = monotonic() + timeout
        while monotonic() < deadline and self._state in (STARTING, READY):
            if self._frame is not None:
                break
            threading.Event().wait(0.02)
        return self._frame

    # -- input ---------------------------------------------------------------

    def _notify(self, method: str, signature: str, *args) -> bool:
        with self._bus_lock:
            if self._state != READY or not self.has_input:
                return False
            try:
                self._call(
                    self._bus,
                    _REMOTE_DESKTOP,
                    method,
                    "oa{sv}" + signature,
                    (self._session, {}, *args),
                )
            except Exception as error:
                logger.error(f"Portal input failed: {error}")
                return False
            return True

    def key(self, evdev_code: int, pressed: bool) -> bool:
        return self._notify("NotifyKeyboardKeycode", "iu", evdev_code, int(pressed))

    def keysym(self, keysym: int, pressed: bool) -> bool:
        return self._notify("NotifyKeyboardKeysym", "iu", keysym, int(pressed))

    def button(self, evdev_button: int, pressed: bool) -> bool:
        return self._notify("NotifyPointerButton", "iu", evdev_button, int(pressed))

    def motion_to(self, frame_x: float, frame_y: float) -> bool:
        """Move the pointer to a position given in captured frame pixels."""
        frame = self._frame
        width, height = self.stream_size
        if frame is not None and width and height:
            frame_x *= width / frame.shape[1]
            frame_y *= height / frame.shape[0]
        return self._notify(
            "NotifyPointerMotionAbsolute", "udd", self.node_id, float(frame_x), float(frame_y)
        )

    def motion_by(self, dx: float, dy: float) -> bool:
        return self._notify("NotifyPointerMotion", "dd", float(dx), float(dy))

    def scroll(self, steps: int) -> bool:
        """Positive ``steps`` scroll down, matching libinput."""
        return self._notify("NotifyPointerAxisDiscrete", "ui", 0, int(steps))


session = PortalSession()

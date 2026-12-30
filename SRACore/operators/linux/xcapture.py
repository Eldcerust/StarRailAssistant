# SPDX-License-Identifier: GPL-3.0-only
# Adapted from krusli/ok-nte (Kenneth, Eldcerust), d279584, 2026-12-30.
"""Grab the pixels of one X window through XComposite and MIT-SHM.

Reading the composite pixmap returns the window contents even when it is covered
by other windows. ctypes is used because pulling full frames through a pure
Python X client is far too slow.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import threading
from ctypes import POINTER, c_char_p, c_int, c_uint, c_ulong, c_void_p

import numpy as np
from loguru import logger


_ZPIXMAP = 2
_ALL_PLANES = ~0 & 0xFFFFFFFFFFFFFFFF
_IS_VIEWABLE = 2
_COMPOSITE_REDIRECT_AUTOMATIC = 0
_IPC_PRIVATE = 0
_IPC_CREAT = 0o1000
_IPC_RMID = 0


class _XImage(ctypes.Structure):
    # Leading members of XImage; the trailing function table is never touched.
    _fields_ = [
        ("width", c_int),
        ("height", c_int),
        ("xoffset", c_int),
        ("format", c_int),
        ("data", c_void_p),
        ("byte_order", c_int),
        ("bitmap_unit", c_int),
        ("bitmap_bit_order", c_int),
        ("bitmap_pad", c_int),
        ("depth", c_int),
        ("bytes_per_line", c_int),
        ("bits_per_pixel", c_int),
    ]


class _XShmSegmentInfo(ctypes.Structure):
    _fields_ = [
        ("shmseg", c_ulong),
        ("shmid", c_int),
        ("shmaddr", c_void_p),
        ("readOnly", c_int),
    ]


class _XWindowAttributes(ctypes.Structure):
    _fields_ = [
        ("x", c_int),
        ("y", c_int),
        ("width", c_int),
        ("height", c_int),
        ("border_width", c_int),
        ("depth", c_int),
        ("visual", c_void_p),
        ("root", c_ulong),
        ("window_class", c_int),
        ("bit_gravity", c_int),
        ("win_gravity", c_int),
        ("backing_store", c_int),
        ("backing_planes", c_ulong),
        ("backing_pixel", c_ulong),
        ("save_under", c_int),
        ("colormap", c_ulong),
        ("map_installed", c_int),
        ("map_state", c_int),
        ("all_event_masks", ctypes.c_long),
        ("your_event_mask", ctypes.c_long),
        ("do_not_propagate_mask", ctypes.c_long),
        ("override_redirect", c_int),
        ("screen", c_void_p),
    ]


class _XErrorEvent(ctypes.Structure):
    _fields_ = [
        ("type", c_int),
        ("display", c_void_p),
        ("resourceid", c_ulong),
        ("serial", c_ulong),
        ("error_code", ctypes.c_ubyte),
        ("request_code", ctypes.c_ubyte),
        ("minor_code", ctypes.c_ubyte),
    ]


_ERROR_HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p, POINTER(_XErrorEvent))
_IO_ERROR_HANDLER = ctypes.CFUNCTYPE(c_int, c_void_p)
_IO_ERROR_EXIT_HANDLER = ctypes.CFUNCTYPE(None, c_void_p, c_void_p)


class XCaptureError(RuntimeError):
    pass


def _load(name: str, fallback: str):
    return ctypes.CDLL(ctypes.util.find_library(name) or fallback)


class _Libraries:
    _instance = None
    _lock = threading.Lock()

    def __init__(self):
        self.x11 = _load("X11", "libX11.so.6")
        self.xext = _load("Xext", "libXext.so.6")
        try:
            self.composite = _load("Xcomposite", "libXcomposite.so.1")
        except OSError:
            self.composite = None
            logger.warning("libXcomposite is missing; covered windows cannot be captured")
        self.libc = ctypes.CDLL(None, use_errno=True)
        self._declare()
        self.last_error = 0
        # Xlib's default error handler terminates the process.
        self._handler = _ERROR_HANDLER(self._on_error)
        self.x11.XSetErrorHandler(self._handler)
        # A lost connection (gamescope exiting) also terminates the process: the
        # default I/O error handler calls exit(), so replace it with one that
        # returns, and (libX11 1.7) replace the exit that follows per display.
        self._io_handler = _IO_ERROR_HANDLER(lambda _display: 0)
        self.x11.XSetIOErrorHandler.restype = c_void_p
        self.x11.XSetIOErrorHandler.argtypes = (_IO_ERROR_HANDLER,)
        if getattr(self.x11, "XSetIOErrorExitHandler", None) is not None:
            self.x11.XSetIOErrorHandler(self._io_handler)
        self.exit_handler = _IO_ERROR_EXIT_HANDLER(self._on_connection_lost)
        self.set_exit_handler = getattr(self.x11, "XSetIOErrorExitHandler", None)
        if self.set_exit_handler is not None:
            self.set_exit_handler.restype = None
            self.set_exit_handler.argtypes = (c_void_p, _IO_ERROR_EXIT_HANDLER, c_void_p)
        self.lost: set[int] = set()

    @classmethod
    def get(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def _on_error(self, _display, event):
        self.last_error = event.contents.error_code
        return 0

    def _on_connection_lost(self, display, _data):
        self.lost.add(display)

    def _declare(self):
        def declare(library, name, restype, *argtypes):
            function = getattr(library, name)
            function.restype = restype
            function.argtypes = argtypes

        x11, xext, libc = self.x11, self.xext, self.libc
        declare(x11, "XOpenDisplay", c_void_p, c_char_p)
        declare(x11, "XCloseDisplay", c_int, c_void_p)
        declare(x11, "XSetErrorHandler", c_void_p, _ERROR_HANDLER)
        declare(x11, "XSync", c_int, c_void_p, c_int)
        declare(x11, "XFree", c_int, c_void_p)
        declare(x11, "XFreePixmap", c_int, c_void_p, c_ulong)
        declare(
            x11,
            "XGetWindowAttributes",
            c_int,
            c_void_p,
            c_ulong,
            POINTER(_XWindowAttributes),
        )
        declare(xext, "XShmQueryExtension", c_int, c_void_p)
        declare(
            xext,
            "XShmCreateImage",
            POINTER(_XImage),
            c_void_p,
            c_void_p,
            c_uint,
            c_int,
            c_char_p,
            POINTER(_XShmSegmentInfo),
            c_uint,
            c_uint,
        )
        declare(xext, "XShmAttach", c_int, c_void_p, POINTER(_XShmSegmentInfo))
        declare(xext, "XShmDetach", c_int, c_void_p, POINTER(_XShmSegmentInfo))
        declare(
            xext,
            "XShmGetImage",
            c_int,
            c_void_p,
            c_ulong,
            POINTER(_XImage),
            c_int,
            c_int,
            c_ulong,
        )
        declare(libc, "shmget", c_int, c_int, ctypes.c_size_t, c_int)
        declare(libc, "shmat", c_void_p, c_int, c_void_p, c_int)
        declare(libc, "shmdt", c_int, c_void_p)
        declare(libc, "shmctl", c_int, c_int, c_int, c_void_p)
        if self.composite is not None:
            declare(self.composite, "XCompositeRedirectWindow", None, c_void_p, c_ulong, c_int)
            declare(self.composite, "XCompositeNameWindowPixmap", c_ulong, c_void_p, c_ulong)


class XWindowGrabber:
    """Reusable shared memory buffer for grabbing windows of one X display."""

    def __init__(self, display_name: str):
        self._lib = _Libraries.get()
        self._lock = threading.Lock()
        self._display = self._lib.x11.XOpenDisplay(display_name.encode())
        if not self._display:
            raise XCaptureError(f"Cannot open X display {display_name}")
        if not self._lib.xext.XShmQueryExtension(self._display):
            self._lib.x11.XCloseDisplay(self._display)
            self._display = None
            raise XCaptureError(f"X display {display_name} has no MIT-SHM extension")
        self._image = None
        self._segment = None
        self._shape = None
        self._redirected: set[int] = set()
        self._lib.lost.discard(self._display)
        if self._lib.set_exit_handler is not None:
            self._lib.set_exit_handler(self._display, self._lib.exit_handler, None)

    @property
    def dead(self) -> bool:
        return self._display in self._lib.lost

    def grab(self, wid: int) -> np.ndarray | None:
        """Return the window as a BGR array, or None while it cannot be read."""
        with self._lock:
            if not self._display or self.dead:
                return None
            x11, composite = self._lib.x11, self._lib.composite
            attributes = _XWindowAttributes()
            if not x11.XGetWindowAttributes(self._display, wid, ctypes.byref(attributes)):
                self._redirected.discard(wid)
                return None
            if attributes.map_state != _IS_VIEWABLE:
                return None
            self._ensure_buffer(attributes)

            drawable, pixmap = wid, 0
            if composite is not None:
                if wid not in self._redirected:
                    composite.XCompositeRedirectWindow(
                        self._display, wid, _COMPOSITE_REDIRECT_AUTOMATIC
                    )
                    self._redirected.add(wid)
                pixmap = composite.XCompositeNameWindowPixmap(self._display, wid)
                x11.XSync(self._display, False)
                drawable = pixmap or wid
            try:
                ok = self._read(drawable)
                if not ok and pixmap:
                    ok = self._read(wid)
            finally:
                if pixmap:
                    x11.XFreePixmap(self._display, pixmap)
            if not ok:
                return None
            return self._to_bgr()

    def _read(self, drawable: int) -> bool:
        self._lib.last_error = 0
        ok = self._lib.xext.XShmGetImage(self._display, drawable, self._image, 0, 0, _ALL_PLANES)
        return bool(ok) and not self._lib.last_error

    def _to_bgr(self) -> np.ndarray:
        image = self._image.contents
        height, width, stride = image.height, image.width, image.bytes_per_line
        buffer = (ctypes.c_ubyte * (stride * height)).from_address(self._segment.shmaddr)
        pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, stride // 4, 4)
        # The shared buffer is overwritten by the next grab, so copy out of it.
        return pixels[:, :width, :3].copy()

    def _ensure_buffer(self, attributes: _XWindowAttributes) -> None:
        shape = (attributes.width, attributes.height, attributes.depth)
        if shape == self._shape:
            return
        self._release_buffer()
        lib = self._lib
        segment = _XShmSegmentInfo()
        image = lib.xext.XShmCreateImage(
            self._display,
            attributes.visual,
            attributes.depth,
            _ZPIXMAP,
            None,
            ctypes.byref(segment),
            attributes.width,
            attributes.height,
        )
        if not image:
            raise XCaptureError("XShmCreateImage failed")
        if image.contents.bits_per_pixel != 32:
            lib.x11.XFree(image)
            raise XCaptureError(f"Unsupported window depth {attributes.depth}")
        size = image.contents.bytes_per_line * image.contents.height
        segment.shmid = lib.libc.shmget(_IPC_PRIVATE, size, _IPC_CREAT | 0o600)
        if segment.shmid < 0:
            lib.x11.XFree(image)
            raise XCaptureError(f"shmget failed: errno {ctypes.get_errno()}")
        address = lib.libc.shmat(segment.shmid, None, 0)
        if address in (None, c_void_p(-1).value):
            lib.libc.shmctl(segment.shmid, _IPC_RMID, None)
            lib.x11.XFree(image)
            raise XCaptureError(f"shmat failed: errno {ctypes.get_errno()}")
        segment.shmaddr = address
        segment.readOnly = 0
        image.contents.data = address
        lib.last_error = 0
        attached = lib.xext.XShmAttach(self._display, ctypes.byref(segment))
        lib.x11.XSync(self._display, False)
        # Mark for removal now, so the segment cannot outlive a crashed process.
        lib.libc.shmctl(segment.shmid, _IPC_RMID, None)
        if not attached or lib.last_error:
            lib.libc.shmdt(address)
            lib.x11.XFree(image)
            raise XCaptureError("The X server refused shared memory (remote display?)")
        self._image, self._segment, self._shape = image, segment, shape

    def _release_buffer(self) -> None:
        if self._image is None:
            return
        lib = self._lib
        lib.xext.XShmDetach(self._display, ctypes.byref(self._segment))
        lib.x11.XSync(self._display, False)
        lib.libc.shmdt(self._segment.shmaddr)
        lib.x11.XFree(self._image)
        self._image = self._segment = self._shape = None

    def close(self) -> None:
        with self._lock:
            if not self._display:
                return
            self._release_buffer()
            self._lib.x11.XCloseDisplay(self._display)
            self._display = None

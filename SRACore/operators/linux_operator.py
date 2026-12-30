"""Linux 本地操作器。游戏由外部启动器管理，按进程定位 Wine 窗口。"""
import atexit
import os
import shlex
import subprocess
import time
import weakref
from contextlib import ExitStack
from pathlib import Path

import cv2
from loguru import logger
from PIL import Image

from SRACore.operators.ioperator import IOperator
from SRACore.operators.linux import keys, portal, window, x11
from SRACore.operators.linux.xcapture import XWindowGrabber
from SRACore.operators.model import Region
from SRACore.util import sys_util
from SRACore.util.errors import ErrorCode, SRAError, ThreadStoppedError

atexit.register(portal.session.close)
_BUTTONS = {"left": (1, 272), "middle": (2, 274), "right": (3, 273)}


def _launcher_env():
    # 避免 OpenCV 自带的 Qt 插件覆盖外部启动器的 Qt 配置。
    env = os.environ.copy()
    qt = Path(cv2.__file__).resolve().parent / "qt"
    for key in ("QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_FONTDIR"):
        if env.get(key) and Path(env[key]).resolve().is_relative_to(qt):
            del env[key]
    return env


class LinuxOperator(IOperator):
    supports_external_launcher = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        capture = os.getenv("SRA_CAPTURE", "x11").lower()
        if capture not in {"x11", "portal", "portal-x11"}:
            raise ValueError("SRA_CAPTURE 必须为 x11、portal 或 portal-x11")
        self._portal = capture == "portal"
        self._portal_capture = capture != "x11"
        self._allow_input = os.getenv("SRA_WAYLAND_INPUT") == "1"
        self._target = None
        self._server = None
        self._grabber = None
        self._close_grabber = None
        self._held = {}
        self._last_point = None

    def launch(self, channel, path):
        if sys_util.is_process_running(self.window_context.executable):
            return True
        # 只从本机环境读取命令，不把 WebUI 提交的游戏路径解释成 shell 命令。
        command = shlex.split(os.getenv("SRA_LAUNCH_COMMAND", ""))
        if not command:
            exe = Path(path).expanduser()
            if not exe.is_file() or exe.name.casefold() != self.window_context.executable.casefold():
                raise ValueError("请先启动游戏，设置 SRA_LAUNCH_COMMAND 或指定 StarRail.exe 路径")
            command = ["umu-run", str(exe.resolve())]
            if self.settings.General.isGameArgsPopupWindow:
                command.append("-popupwindow")
            command.extend(shlex.split(self.settings.General.gameArgsAdvanced))
        subprocess.Popen(command, env=_launcher_env(), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        return True

    def kill(self):
        self.dispose()
        sys_util.task_kill(self.window_context.executable)
        self._target = None

    def _check_stop(self):
        if self.stop_event is not None and self.stop_event.is_set():
            self._release_all()
            raise ThreadStoppedError("操作中断", "线程已停止")

    def _refresh(self):
        ctx = self.window_context
        if self._portal:
            frame = portal.session.latest_frame()
            if frame is None:
                return False
            ctx.left = ctx.top = 0
            ctx.height, ctx.width = frame.shape[:2]
            return True
        target = self._target
        info = None
        if target and target.name.casefold() == ctx.executable.casefold():
            try:
                info = self._server.info(target.wid)
            except x11.X_ERRORS:
                x11.drop_server(target.display)
            if info and info.pid and info.pid != target.pid and not any(
                part.casefold() == ctx.executable.casefold() for part in info.wm_class
            ):
                info = None
        if info is None:
            self._release_all()
            self._target = target = window.find_game_target(ctx.executable)
            if not target:
                return False
            server = x11.server(target.display)
            if server is None:
                self._target = None
                return False
            if server is not self._server:
                self._close_capture()
                self._server = server
            info = target
        ctx.left, ctx.top = info.x, info.y
        ctx.width, ctx.height = info.width, info.height
        return info.viewable

    @property
    def hwnd(self):
        return self._target.wid if self._refresh() and not self._portal else 0

    def is_window_active(self):
        if not self._refresh():
            return False
        if self._portal:
            return self._allow_input and portal.session.has_input
        return self._server.has_xtest and self._server.is_active(self._target.wid)

    def active_window(self):
        if not self._portal and self._refresh():
            self._server.activate(self._target.wid)
        return self.is_window_active()

    def get_win_region(self, active_window=True):
        if self._portal_capture:
            portal.session.start(need_input=self._portal and self._allow_input)
            portal.session.wait_for_frame(60)
        self._check_stop()
        if not self._refresh():
            reason = portal.session.error if self._portal else self.window_context.executable
            raise RuntimeError(f"无法获取游戏窗口，请确认游戏已启动且可见：{reason}")
        ctx = self.window_context
        return Region(ctx.left, ctx.top, ctx.width, ctx.height)

    def _close_capture(self):
        if self._close_grabber:
            self._close_grabber()
            self._close_grabber = self._grabber = None

    def screenshot(self, *, from_x=None, from_y=None, to_x=None, to_y=None,
                   background=False, resize=None, save_path=None, jpeg_quality=None):
        self._check_stop()
        self.get_win_region(active_window=False)
        if self._portal_capture:
            frame = portal.session.latest_frame()
            ctx = self.window_context
            if frame is not None and frame.shape[:2] != (ctx.height, ctx.width):
                raise RuntimeError("共享画面与游戏窗口尺寸不一致，请仅共享游戏窗口")
        else:
            if self._grabber is None or self._grabber.dead:
                self._close_capture()
                self._grabber = XWindowGrabber(self._server.name)
                self._close_grabber = weakref.finalize(self, self._grabber.close)
            frame = self._grabber.grab(self._target.wid)
        if frame is None:
            raise SRAError(ErrorCode.SCREENSHOT_FAILED, "无法截取游戏窗口")
        image = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        if None not in (from_x, from_y, to_x, to_y):
            w, h = image.size
            image = image.crop((from_x*w, from_y*h, to_x*w, to_y*h))
        if resize:
            image = image.resize(resize, Image.Resampling.LANCZOS)
        if save_path:
            options = {} if jpeg_quality is None else dict(format="JPEG", quality=jpeg_quality)
            image.save(save_path, **options)
        return image

    def _ready(self):
        self._check_stop()
        if self.is_window_active():
            return True
        self._release_all()
        logger.warning("游戏未聚焦或未获输入权限，已取消输入")
        return False

    def _down(self, name, send, code):
        if name in self._held or not code:
            return False
        if send(code, True) is False:
            return False
        # 保存原连接，失焦或中断后也必须在原显示器上释放。
        self._held[name] = (send, code)
        return True

    def _up(self, name):
        event = self._held.pop(name, None)
        if event is None:
            return True
        send, code = event
        return send(code, False) is not False

    def _release_all(self):
        for name in reversed(list(self._held)):
            try:
                self._up(name)
            except Exception as error:
                logger.warning(f"释放输入失败：{error}")

    def dispose(self):
        self._release_all()
        self._close_capture()

    def key_down(self, key, trace=True):
        if not self._ready():
            return False
        _, code = keys.lookup(key)
        if not code:
            return False
        if self._portal:
            return self._down(key, portal.session.key, code)
        return self._down(key, self._server.fake_key, code + keys.X_KEYCODE_OFFSET)

    def key_up(self, key, trace=True):
        return self._up(key)

    def hold_key(self, key, duration=0, trace=True):
        with ExitStack() as stack:
            for part in key.split("+"):
                if not self.key_down(part):
                    return False
                stack.callback(self.key_up, part)
            deadline = time.monotonic() + duration
            while (remaining := deadline - time.monotonic()) > 0:
                self.sleep(min(remaining, 0.05))
                if not self._ready():
                    return False
        return True

    def press_key(self, key, presses=1, interval=0, wait=0, trace=True):
        self.sleep(wait)
        for _ in range(presses):
            if not self.hold_key(key, 0.05, trace):
                return False
            self.sleep(interval)
        return True

    def copy(self, text):
        if self._portal:
            if not self._ready():
                raise RuntimeError("未启用 Wayland 输入")
            command = ["wl-copy"]
        else:
            if not self._ready():
                raise RuntimeError("游戏窗口未聚焦")
            command = ["xclip", "-display", self._server.name, "-selection", "clipboard"]
        subprocess.run(command, input=text.encode(), check=True)

    def paste(self):
        return self.press_key("ctrl+v")

    @staticmethod
    def _pixel(value, size):
        return int(value * size) if isinstance(value, float) else int(value)

    def move_to(self, x, y, duration=0, trace=True):
        if not self._ready():
            return False
        ctx = self.window_context
        x, y = self._pixel(x, ctx.width), self._pixel(y, ctx.height)
        if not (0 <= x < ctx.width and 0 <= y < ctx.height):
            return False
        start = self._last_point
        if duration and not self._portal:
            px, py = self._server.pointer_position()
            start = px - ctx.left, py - ctx.top
        steps = max(1, round(duration * 60)) if start else 1
        sx, sy = start or (x, y)
        for i in range(1, steps + 1):
            if duration:
                self.sleep(duration / steps)
                if not self._ready():
                    return False
            px, py = round(sx + (x-sx)*i/steps), round(sy + (y-sy)*i/steps)
            if self._portal:
                if not portal.session.motion_to(px, py):
                    return False
            else:
                self._server.fake_motion(ctx.left + px, ctx.top + py)
            self._last_point = px, py
        return True

    def move_rel(self, x_offset, y_offset, trace=True):
        if not self._ready():
            return False
        if self._portal:
            return portal.session.motion_by(x_offset, y_offset)
        self._server.fake_relative_motion(x_offset, y_offset)
        return True

    def mouse_down(self, x, y, trace=True, button="left"):
        if button not in _BUTTONS or not self.move_to(x, y) or not self._ready():
            return False
        xcode, evdev = _BUTTONS[button]
        if self._portal:
            return self._down(("mouse", button), portal.session.button, evdev)
        return self._down(("mouse", button), self._server.fake_button, xcode)

    def mouse_up(self, x=None, y=None, trace=True, button="left"):
        return self._up(("mouse", button))

    def drag_to(self, from_x, from_y, to_x, to_y, duration=0.5, trace=True):
        if not self.mouse_down(from_x, from_y):
            return False
        try:
            return self.move_to(to_x, to_y, duration)
        finally:
            self.mouse_up()

    def click_point(self, x, y, x_offset=0, y_offset=0, after_sleep=0, tag="", trace=True, mode="auto"):
        if mode == "abs":
            x, y = int(x), int(y)
        elif mode == "rel":
            x, y = float(x), float(y)
        elif mode != "auto":
            raise ValueError(mode)
        if not self._ready():
            return False
        w, h = self.window_context.width, self.window_context.height
        if not self.mouse_down(self._pixel(x, w) + self._pixel(x_offset, w),
                               self._pixel(y, h) + self._pixel(y_offset, h)):
            return False
        try:
            self.sleep(0.05)
        finally:
            released = self.mouse_up()
        self.sleep(after_sleep)
        return released

    def scroll(self, clicks, x=None, y=None, trace=True):
        if x is not None and y is not None and not self.move_to(x, y):
            return False
        if not self._ready():
            return False
        if self._portal:
            return portal.session.scroll(-clicks)
        for _ in range(abs(clicks)):
            if not self._ready():
                return False
            code = 4 if clicks > 0 else 5
            self._server.fake_button(code, True)
            self._server.fake_button(code, False)
        return True

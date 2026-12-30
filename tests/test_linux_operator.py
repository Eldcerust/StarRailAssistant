# Portal selection test adapted from krusli/ok-nte d279584 (GPL-3.0-only).
import io
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

if sys.platform != "linux":
    pytest.skip("仅适用于 Linux", allow_module_level=True)

from SRACore.operators.factory import OperatorFactory
from SRACore.operators.linux import portal, processes, window, x11
from SRACore.operators.linux_operator import LinuxOperator, _launcher_env
from SRACore.util.errors import ThreadStoppedError


@pytest.fixture
def operator(monkeypatch):
    monkeypatch.delenv("SRA_CAPTURE", raising=False)
    monkeypatch.delenv("SRA_WAYLAND_INPUT", raising=False)
    monkeypatch.setattr(OperatorFactory, "get_ocr_instance", lambda: None)
    op = OperatorFactory.get_operator(stop_event=threading.Event())
    assert isinstance(op, LinuxOperator)
    yield op
    op.dispose()


def test_process_match():
    targets = {"starrail.exe"}
    assert processes.matches("wine", [r"Z:\Games\StarRail.exe"], targets)
    assert not processes.matches("proton", ["proton", "run", "StarRail.exe"], targets)


def test_gamescope(monkeypatch):
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("SRA_DISPLAY", ":2")
    assert window.game_display({"GAMESCOPE_WAYLAND_DISPLAY": "gamescope-0"}) == (":2", True)
    assert window.game_display({}) == (":2", False)


def test_launch(operator, monkeypatch):
    import cv2
    from pathlib import Path
    monkeypatch.setenv("QT_QPA_FONTDIR", str(Path(cv2.__file__).parent / "qt/fonts"))
    monkeypatch.setenv("QT_QPA_PLATFORM_PLUGIN_PATH", "/custom/qt")
    assert _launcher_env()["QT_QPA_PLATFORM_PLUGIN_PATH"] == "/custom/qt"
    assert "QT_QPA_FONTDIR" not in _launcher_env()
    monkeypatch.setenv("SRA_LAUNCH_COMMAND", 'umu-run "/game path/StarRail.exe"')
    with patch("SRACore.util.sys_util.is_process_running", return_value=False), patch(
        "subprocess.Popen"
    ) as popen:
        operator.launch(2, "")
        assert popen.call_args.args[0] == ["umu-run", "/game path/StarRail.exe"]
        assert not popen.call_args.kwargs.get("shell")


def test_release_on_stop_and_focus_loss(operator, monkeypatch):
    server = MagicMock()
    monkeypatch.setattr(operator, "_server", server)
    monkeypatch.setattr(operator, "is_window_active", lambda: True)
    assert operator.key_down("f")
    monkeypatch.setattr(operator, "is_window_active", lambda: False)
    assert not operator.key_down("d")
    server.fake_key.assert_called_with(41, False)
    monkeypatch.setattr(operator, "is_window_active", lambda: True)
    assert operator.key_down("d")
    operator.stop_event.set()
    with pytest.raises(ThreadStoppedError):
        operator.press_key("w")
    server.fake_key.assert_called_with(40, False)


def test_portal_capture_only(monkeypatch, operator):
    frame = portal.read_pnm_frame(io.BytesIO(b"P6\n2 1\n255\nabcdef"))
    monkeypatch.setattr(operator, "_portal", True)
    monkeypatch.setattr(operator, "_portal_capture", True)
    with patch.object(portal, "session") as session:
        session.latest_frame.return_value = frame
        assert operator.screenshot().getpixel((0, 0)) == (97, 98, 99)
        session.start.assert_called_once_with(need_input=False)
        assert not operator.press_key("w")
        session.key.assert_not_called()


@pytest.mark.skipif(os.getenv("SRA_TEST_XVFB") != "1", reason="只在隔离的 Xvfb 显示器上运行")
def test_x11(operator, monkeypatch):
    from Xlib import X, Xatom
    monkeypatch.delenv("SRA_DISPLAY", raising=False)
    server = x11.server()
    w = server.root.create_window(20, 30, 640, 360, 0, X.CopyFromParent,
                                  background_pixel=0x224466,
                                  event_mask=X.ButtonPressMask | X.KeyPressMask)
    w.set_wm_class("StarRail.exe", "StarRail.exe")
    w.change_property(server.atom("_NET_WM_PID"), Xatom.CARDINAL, 32, [os.getpid()])
    w.map()
    server.display.sync()
    monkeypatch.setattr(processes, "find_processes", lambda names: [
        dict(pid=os.getpid(), name="StarRail.exe", exe="StarRail.exe")
    ])
    try:
        assert operator.active_window()
        frame = operator.screenshot(from_x=0, from_y=0, to_x=0.5, to_y=1)
        assert frame.size == (320, 360)
        assert frame.getpixel((1, 1)) == (34, 68, 102)
        assert operator.click_point(0.5, 0.5, x_offset=10)
        assert server.pointer_position() == (350, 210)
        assert operator.press_key("ctrl+v")
        assert operator.move_rel(5, -5)
        assert server.pointer_position() == (355, 205)
        assert operator.drag_to(10, 10, 20, 20, duration=0.05)
        assert server.pointer_position() == (40, 50)
        server.root.set_input_focus(X.RevertToParent, X.CurrentTime)
        server.display.sync()
        assert not operator.press_key("d")
    finally:
        w.destroy()
        server.display.sync()


class TestPortalSelection(unittest.TestCase):
    def test_capture_only_skips_remote_desktop_and_requests_window(self):
        from SRACore.operators.linux import portal

        session = portal.PortalSession()
        calls = []

        def fake_request(bus, interface, method, signature, args, options):
            calls.append((interface, method, options))
            if method == "CreateSession":
                return {"session_handle": ("s", "/session/1")}
            if method == "Start":
                return {"streams": ("a(ua{sv})", [(42, {"size": ("(ii)", (1920, 1080))})])}
            return {}

        fake_fd = SimpleNamespace(to_raw_fd=lambda: 99)
        with (
            patch("SRACore.operators.linux.portal.shutil.which", return_value="/usr/bin/gst-launch-1.0"),
            patch("jeepney.io.blocking.open_dbus_connection", return_value=SimpleNamespace(close=lambda: None)),
            patch.object(session, "_request", side_effect=fake_request),
            patch.object(session, "_call", return_value=(fake_fd,)),
            patch.object(session, "_start_pipeline"),
            patch("SRACore.operators.linux.portal._load_token", return_value=""),
        ):
            session._open(0, need_input=False)

        interfaces = [iface for iface, _, _ in calls]
        self.assertNotIn(portal._REMOTE_DESKTOP, interfaces)
        select_sources = [opts for _, method, opts in calls if method == "SelectSources"][0]
        self.assertEqual(select_sources["types"], ("u", portal._SOURCE_WINDOW))

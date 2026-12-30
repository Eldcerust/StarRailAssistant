"""从源码运行 Linux 桌面端。优先复用本机服务端及其 Wayland 授权。"""
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from http.client import HTTPConnection
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = ROOT / "SRAFrontend" / "SRAFrontend.Desktop"
DESKTOP = PROJECT / "bin" / "Release" / "net10.0" / "SRA"


def server_running():
    # 仅连接被拒时允许启动独立后端。鉴权失败、端口冲突或超时均不能重复启动。
    client = HTTPConnection("127.0.0.1", 5073, timeout=5)
    try:
        try:
            client.connect()
        except ConnectionRefusedError:
            return False
        client.request("GET", "/api/task/status")
        response = client.getresponse()
        if response.status != 200 or "status" not in (json.load(response).get("data") or {}):
            raise RuntimeError("无法连接本机 SRA 服务，请检查端口 5073 与访问权限")
        return True
    finally:
        client.close()


def cache_stages():
    # 服务端没有 tpconfig 路由，复用本地任务的翻译逻辑，不启动 CLI 和快捷键监听。
    from SRACore.localization import Resources
    from SRACore.util.const import CacheDir, SettingsJson
    from tasks.taskcli import localize_subtasks

    settings = json.loads(SettingsJson.read_text("utf-8")) if SettingsJson.exists() else {}
    Resources.set_language(settings.get("display", {}).get("language", 1))
    with (ROOT / "tasks/config/trailblaze_power.toml").open("rb") as stream:
        stages = localize_subtasks(tomllib.load(stream)["subtasks"])
    CacheDir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=CacheDir, delete=False) as out:
        json.dump(list(stages.values()), out)
    os.replace(out.name, CacheDir / "desktop-stages.json")


def main():
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if not DESKTOP.is_file() or "--build" in sys.argv:
        subprocess.run(["dotnet", "build", str(PROJECT), "-c", "Release"], check=True)
    attach = server_running()
    if attach:
        cache_stages()
    os.environ["SRA_SOURCE_ROOT"] = str(ROOT)
    os.environ["SRA_ATTACH_LOCAL"] = "1" if attach else "0"
    os.execv(DESKTOP, [str(DESKTOP)])


if __name__ == "__main__":
    main()

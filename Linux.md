# Linux / DW-Proton（实验性）

[English](#english)

SRA 在 Linux 原生运行。游戏可由原有的启动器、Steam、umu 或 DW-Proton 管理。支持 Python 3.12、Avalonia 桌面端、CLI 和 WebUI。Windows 注册表设置和账号解密不可用。自动化可能违反游戏规则，存在账号风险。请勿在 Linux 配置中保存密码，非 Windows 后端的 Base64 不提供保密性。

## 安装与运行

安装 uv、Node.js 24、pnpm 12.4.2、libX11、libXext、libXcomposite、libGL 和 xclip。X 服务器需支持 XTEST 和 MIT-SHM。建议安装 Noto CJK 字体。以运行游戏的普通用户执行以下命令。

```bash
git clone -b linux-port https://github.com/Eldcerust/StarRailAssistant.git
cd StarRailAssistant
uv venv --python 3.12
uv pip install -e '.[standard,server]'
(cd SRAFrontend/srafrontend-webui && pnpm install --frozen-lockfile && pnpm build)
.venv/bin/python -m SRAServer --no-admin
```

1. 通过原有启动器启动 StarRail.exe，设置 1920×1080 客户区。建议使用简体中文游戏界面，识图和 OCR 依赖相应素材。
2. 浏览器访问 http://127.0.0.1:5073 ，关闭云游戏和云直连，先检查实时预览。请保持本机监听，服务有截图和输入权限。
3. 先手动登录，关闭不需要的任务和失败重启，保持游戏聚焦。已启动游戏时路径可留空。可使用 CLI（`.venv/bin/python main.py --no-admin`）代替 WebUI。

| 环境 | 设置 |
| --- | --- |
| X11 / XWayland | 默认按进程查找游戏，按窗口截图。失焦时拒绝新输入。 |
| gamescope | 自动跟随游戏进程的 DISPLAY。可用 SRA_DISPLAY=:2 覆盖，仍需游戏在该显示器内聚焦。 |
| XWayland 黑屏 | SRA_CAPTURE=portal-x11 仅请求共享窗口，输入仍走 XTEST。选择原尺寸游戏窗口。 |
| 原生 Wayland | SRA_CAPTURE=portal 默认仅截图。额外设置 SRA_WAYLAND_INPUT=1 才请求远程桌面权限。无法确认焦点，切换应用可能导致误输入。 |

环境变量须在启动 SRA 前设置。门户模式还需桌面门户、PipeWire、GStreamer 的 gst-launch-1.0、pipewiresrc、videorate、videoconvert、pnmenc，剪贴板需 wl-copy。若需重新选择窗口，请关闭 SRA 并移除 ~/.config/SRA/linux_portal.json。Linux 始终使用游戏窗口或共享画面，忽略整屏开关。全局快捷键仅在监听器能收到按键时有效。

## 原生桌面端

另装 .NET 10 SDK，在仓库根目录运行 `.venv/bin/python scripts/linux_desktop.py`。首次运行自动构建，更新源码后加 `--build` 重新构建。仅使用桌面端时无需构建 WebUI。新配置默认英文。桌面窗口使用 X11 或 XWayland，游戏可使用 Wayland 门户。

启动器优先连接 127.0.0.1:5073 上的本机 SRA，复用已有任务、日志和门户授权。关闭桌面窗口不会停止该服务。附加模式下请通过保存按钮保存任务配置，避免同时在 WebUI 中编辑同一配置。无服务时启动独立 Python 后端。扩展市场和任意 CLI 命令仅在独立模式可用。自动化运行期间不要让其他窗口抢占游戏焦点。

## 启动器

优先沿用现有启动器。可在本机设置 SRA_LAUNCH_COMMAND 为完整启动命令（如 `steam steam://rungameid/12345`，替换为实际 ID）。按 shell 引号拆分参数，不解释管道、重定向或变量。未指定时，可在设置中填写 StarRail.exe 的绝对路径，SRA 会通过 umu-run 启动，请预先配置 PROTONPATH 与 WINEPREFIX。服务器、渠道和分辨率由启动器或游戏管理。不要用其他运行器直接打开已有前缀。

## English

Use the install block above from a normal user account with Python 3.12, uv, Node 24, pnpm 12.4.2, libX11, libXext, libXcomposite, libGL and xclip. Start StarRail.exe with your existing launcher at 1920×1080. Open http://127.0.0.1:5073 and disable both cloud modes. Check the live preview first. Sign in manually, disable automatic restart while testing, and keep the game focused. Most recognition assets expect Simplified Chinese. Automation may violate game rules. Avoid saving credentials on Linux because the fallback storage uses Base64.

- X11 and XWayland use XTEST and MIT-SHM. Gamescope discovery uses the game process's DISPLAY, with an optional SRA_DISPLAY override. Input requires focus on that display. Capture stays scoped to the game window even in full-screen mode.
- For black frames use SRA_CAPTURE=portal-x11 and share just the unscaled game window. XTEST still handles input. For native Wayland use SRA_CAPTURE=portal for capture only. SRA_WAYLAND_INPUT=1 additionally requests RemoteDesktop access. Native Wayland cannot verify focus, so input can reach other apps. Portal support requires PipeWire, a desktop portal, GStreamer with pipewiresrc, videorate, videoconvert and pnmenc, plus wl-copy for clipboard use.
- Leave the game path blank to attach. For automatic startup set SRA_LAUNCH_COMMAND in the server environment to your complete launcher command. Quoted arguments work, shell expansion is disabled. Alternatively configure the absolute StarRail.exe path for umu-run with PROTONPATH and WINEPREFIX already set. Manage channel and resolution in the launcher. Keep the server on loopback.
- Tested with a Windows fixture on an isolated X server using DW-Proton 11.0-17. Live game automation, gamescope and desktop portal behavior still need validation. Windows registry controls, the overlay and Windows account decryption are unavailable.

### Native desktop

Install the .NET 10 SDK and use the Python environment above. The WebUI build is optional. From the repository root run `.venv/bin/python scripts/linux_desktop.py`. The first launch builds the app. Add `--build` after source changes. The desktop uses X11 or XWayland independently of game capture. New settings default to English.

The launcher attaches to the existing local SRA server at 127.0.0.1:5073 and retains its portal session. Closing the attached desktop leaves the server running. Choose **Save Only** to save task edits without running them. Avoid editing the same profile in both clients. Server settings may require a later restart. When the port is closed, the launcher starts its own Python backend. The extension marketplace and arbitrary CLI commands require standalone mode.

Open **Extension → Currency Wars Plus → Configs** to review the strategy and Trailblazer name. Confirm before starting the extension. This is separate from **Task → Cosmic Strife**. The attached client disables extension launches during an active task. Keep the game focused while automation runs.

## 来源 / Credits

SRACore/operators/linux 下的进程、窗口、按键、截图和门户模块以及门户测试改编自 [krusli/ok-nte](https://github.com/krusli/ok-nte) 的 linux-port 分支（Kenneth、Eldcerust，d279584）。这些文件保留 [GPLv3](SRACore/operators/linux/LICENSE)。其余 SRA 代码沿用项目许可。

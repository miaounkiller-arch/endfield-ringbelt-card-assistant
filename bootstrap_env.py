"""明日方舟终末地环带斗牌辅助工具 · 跨平台运行环境引导与统一启动器（仅使用标准库）。

在任意设备上首次运行都会自动：
    1. 若便携包自带 Windows 内置运行环境（runtime/，无需系统 Python），直接使用它
    2. 否则创建项目专用虚拟环境（.venv；若该目录来自其它平台则自动改用 .venv-<平台>）
       并安装 requirements.txt 中的运行依赖（离线设备可提前拷入同平台 .venv）
    3. 启动对应工具（牌局助手 / 游戏配置工具 / 视频校准工具）或运行环境自检

用法：
    python bootstrap_env.py                 显示交互菜单（start.bat / start.sh 默认进入）
    python bootstrap_env.py assistant       启动环带斗牌牌局助手（默认 8765，占用时自动 +1）
    python bootstrap_env.py config          启动游戏配置工具（默认 8770）
    python bootstrap_env.py calibrate       浏览器打开视频校准工具（本地静态页面）
    python bootstrap_env.py check           运行环境自检
    python bootstrap_env.py install         仅创建虚拟环境并安装/修复依赖
    python bootstrap_env.py test            运行全部单元测试

选项：
    --no-browser        启动服务时不自动打开浏览器
    --index-url URL     pip 安装所使用的镜像源，例如 https://pypi.tuna.tsinghua.edu.cn/simple
    --no-menu           无子命令时只显示帮助、不进入交互菜单
"""
from __future__ import annotations

import os
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNTIME_DIR = ROOT / "runtime"
EMBEDDED_MARKER = "EMBEDDED.txt"
VENV_BASE = ROOT / ".venv"
REQUIREMENTS = ROOT / "requirements.txt"
APP_SCRIPT = ROOT / "app.py"
CONFIG_SCRIPT = ROOT / "游戏配置工具" / "游戏配置工具.py"
CALIBRATOR_HTML = ROOT / "视频校准工具" / "视频校准工具.html"
SELF_CHECK_SCRIPT = ROOT / "环境自检.py"

DEFAULT_APP_PORT = 8765
DEFAULT_CONFIG_PORT = 8770
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MIN_PYTHON = (3, 9)


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------

def setup_console() -> None:
    """尽量让控制台以 UTF-8 逐行输出中文（Windows 控制台默认代码页可能不是 UTF-8）。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except Exception:
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def in_venv() -> bool:
    """当前解释器是否运行在虚拟环境（含项目 venv 或用户自己激活的 venv）中。"""
    return sys.prefix != sys.base_prefix


def is_embedded_runtime(python: Path | str | None = None) -> bool:
    """当前解释器是否来自便携包内置的 Windows 嵌入式运行时（runtime/）。

    判定依据：解释器位于 runtime/ 之下，且 runtime/EMBEDDED.txt 存在
    （由 tools/build_runtime.py 生成）。该解释器不支持 venv，依赖已直接装在
    runtime/Lib/site-packages 中，启动器应直接复用它而不是再建 .venv。
    """
    exe = Path(sys.executable if python is None else python).resolve()
    runtime = RUNTIME_DIR.resolve()
    try:
        exe.relative_to(runtime)
    except ValueError:
        return False
    return (runtime / EMBEDDED_MARKER).is_file()


def venv_python(venv_dir: Path, platform_name: str | None = None) -> Path:
    """返回虚拟环境内该平台的 Python 解释器路径（不检查是否存在）。"""
    platform_name = platform_name or sys.platform
    if platform_name.startswith("win"):
        return Path(venv_dir) / "Scripts" / "python.exe"
    return Path(venv_dir) / "bin" / "python"


def pick_venv_dir(base: Path | None = None, platform_name: str | None = None) -> Path:
    """选出当前平台可用的虚拟环境目录。

    - `.venv` 不存在：使用 `.venv`（稍后创建）；
    - `.venv` 里已有本平台解释器：使用 `.venv`；
    - `.venv` 存在但没有本平台解释器（例如从 Windows 拷贝到 macOS，或创建中断）：
      改用 `.venv-<平台>`，不破坏原有目录，也避免跨平台路径失效。
    """
    platform_name = platform_name or sys.platform
    base = Path(base) if base is not None else VENV_BASE
    if venv_python(base, platform_name).is_file():
        return base
    if not base.exists():
        return base
    suffix = "win32" if platform_name.startswith("win") else platform_name
    return base.with_name(f"{base.name}-{suffix}")


def port_available(port: int, host: str = "127.0.0.1") -> bool:
    """探测本机端口是否可以绑定（不设置 SO_REUSEADDR，避免 Windows 上误判）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind((host, int(port)))
            return True
        except OSError:
            return False


def find_free_port(preferred: int, host: str = "127.0.0.1", attempts: int = 20) -> int:
    """从 preferred 开始找第一个可用端口，避免多设备/多实例时端口冲突。"""
    for port in range(int(preferred), int(preferred) + attempts):
        if port_available(port, host):
            return port
    raise RuntimeError(
        f"端口 {preferred}~{preferred + attempts - 1} 均被占用，请关闭占用程序后重试。")


def normalize_ollama_url(raw: str | None) -> str:
    """把 OLLAMA_URL / OLLAMA_HOST 规范成 http(s)://host:port 形式（带默认值）。"""
    value = (raw or "").strip()
    if not value:
        return DEFAULT_OLLAMA_URL
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


def _env_for_child() -> dict:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def python_has_deps(python: Path | str, timeout: int = 60) -> tuple[bool, str]:
    """用指定解释器检查运行依赖是否可导入，返回 (是否就绪, 版本摘要或错误摘要)。"""
    code = (
        "import numpy, cv2, PIL; "
        "print('numpy', numpy.__version__, '| opencv', cv2.__version__, '| Pillow', PIL.__version__)"
    )
    try:
        proc = subprocess.run(
            [str(python), "-c", code],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=_env_for_child(),
        )
    except Exception as error:  # 解释器不存在 / 启动超时
        return False, str(error)
    if proc.returncode == 0:
        return True, proc.stdout.strip()
    detail = (proc.stderr or proc.stdout or "").strip()
    return False, detail[-400:]


# --------------------------------------------------------------------------
# 环境创建与依赖安装
# --------------------------------------------------------------------------

def create_venv(venv_dir: Path) -> Path:
    """创建项目虚拟环境并返回其 Python 路径。"""
    py = venv_python(venv_dir)
    if py.is_file():
        return py
    if not REQUIREMENTS.is_file():
        raise RuntimeError(f"找不到依赖清单：{REQUIREMENTS}")
    print(f"[环境] 首次运行：正在创建虚拟环境 {venv_dir.name} …")
    proc = subprocess.run([sys.executable, "-m", "venv", str(venv_dir)], env=_env_for_child())
    if proc.returncode != 0 or not py.is_file():
        hint = ""
        if sys.platform.startswith("linux"):
            hint = "Linux（Debian/Ubuntu）可能需要先安装：sudo apt install python3-venv；"
        raise RuntimeError(f"创建虚拟环境失败。{hint}也可手动执行：{sys.executable} -m venv {venv_dir}")
    return py


def install_dependencies(python: Path, index_url: str | None = None) -> bool:
    """在指定解释器里安装 requirements.txt 依赖；失败时给出可操作的提示。"""
    cmd = [str(python), "-m", "pip", "install", "-r", str(REQUIREMENTS)]
    if index_url:
        cmd += ["-i", index_url]
    print("[环境] 正在安装运行依赖（首次需要联网，约几十 MB，请稍等）…")
    proc = subprocess.run(cmd, env=_env_for_child())
    if proc.returncode == 0:
        return True
    print("[环境] 依赖安装失败。可尝试：")
    print("    1) 使用国内镜像：python 启动.py install --index-url https://pypi.tuna.tsinghua.edu.cn/simple")
    print("    2) 检查网络/代理后重试；Linux 若缺 pip：python3 -m ensurepip --upgrade")
    return False


def ensure_environment(index_url: str | None = None) -> Path:
    """返回可运行本工具的 Python 解释器；必要时自动创建 venv 并安装依赖。"""
    if not REQUIREMENTS.is_file():
        raise RuntimeError(f"找不到依赖清单：{REQUIREMENTS}")

    # 便携包内置的 Windows 运行时：依赖已预装在 runtime/Lib/site-packages，直接复用，无需系统 Python。
    if is_embedded_runtime():
        py = Path(sys.executable)
        ok, detail = python_has_deps(py)
        if not ok:
            raise RuntimeError(
                "内置 Python 运行环境不完整或已损坏（缺少运行依赖）。"
                "请重新解压完整便携包；或删除 runtime 目录并安装 Python 3.9+ 后再运行 start.bat。"
                f"（{detail.strip().splitlines()[-1] if detail.strip() else '导入失败'}）")
        print(f"[环境] 使用内置 Python 运行环境（免安装，无需系统 Python）：{detail}")
        return py

    # 已在虚拟环境（项目 .venv 或用户自己激活的 venv）中：直接复用，缺依赖就补装。
    if in_venv():
        py = Path(sys.executable)
        ok, detail = python_has_deps(py)
        if not ok:
            print(f"[环境] 当前虚拟环境缺少依赖，正在安装…")
            if not install_dependencies(py, index_url) or not python_has_deps(py)[0]:
                raise RuntimeError("依赖安装未完成，请检查网络后重试。")
            ok, detail = python_has_deps(py)
        if ok:
            print(f"[环境] 运行环境就绪：{detail}")
        return py

    venv_dir = pick_venv_dir()
    if venv_dir != VENV_BASE:
        print(f"[环境] {VENV_BASE.name} 来自其它平台或创建不完整，改用 {venv_dir.name}。")
    py = venv_python(venv_dir)
    if not py.is_file():
        py = create_venv(venv_dir)

    ok, detail = python_has_deps(py)
    if not ok:
        print("[环境] 依赖尚未安装，开始安装…")
        if not install_dependencies(py, index_url):
            raise RuntimeError("依赖安装失败，无法继续启动。")
        ok, detail = python_has_deps(py)
        if not ok:
            raise RuntimeError("依赖安装后仍无法导入，请检查 pip 版本或网络环境。")
    print(f"[环境] 运行环境就绪：{detail}")
    return py


# --------------------------------------------------------------------------
# 启动各工具
# --------------------------------------------------------------------------

def launch_server(script: Path, title: str, preferred_port: int,
                  no_browser: bool = False, index_url: str | None = None) -> int:
    """在项目环境里启动 HTTP 服务（自动选空闲端口），阻塞直到停止。"""
    if not Path(script).is_file():
        raise RuntimeError(f"找不到程序入口：{script}")
    py = ensure_environment(index_url)
    port = find_free_port(preferred_port)
    if port != preferred_port:
        print(f"[启动] 端口 {preferred_port} 已被占用，自动改用 {port}。")
    cmd = [str(py), "-u", str(script), "--host", "127.0.0.1", "--port", str(port)]
    if no_browser:
        cmd.append("--no-browser")
    print(f"[启动] {title}  →  http://127.0.0.1:{port}   （按 Ctrl+C 停止）")
    proc = subprocess.Popen(cmd, cwd=str(ROOT), env=_env_for_child())
    try:
        return proc.wait()
    except KeyboardInterrupt:
        print(f"\n[停止] 正在关闭{title}…")
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 0


def open_calibrator() -> int:
    """用默认浏览器打开视频校准工具（纯静态页面，无需后端服务）。"""
    if not CALIBRATOR_HTML.is_file():
        raise RuntimeError(f"找不到视频校准工具：{CALIBRATOR_HTML}")
    print(f"[启动] 视频校准工具  →  {CALIBRATOR_HTML}")
    print("       这是本地静态页面，直接在浏览器中使用；AI 辅助识别需另装并启动 Ollama（可选）。")
    try:
        if not webbrowser.open(CALIBRATOR_HTML.as_uri()):
            print(f"未能自动打开浏览器，请手动双击打开：{CALIBRATOR_HTML}")
    except Exception as error:
        print(f"未能自动打开浏览器（{error}），请手动双击打开：{CALIBRATOR_HTML}")
    return 0


def run_self_check() -> int:
    """运行 环境自检.py：优先在项目环境中检查；环境未就绪时用当前解释器先体检。"""
    if not SELF_CHECK_SCRIPT.is_file():
        print(f"[自检] 找不到：{SELF_CHECK_SCRIPT}")
        return 1
    try:
        py = ensure_environment()
        return subprocess.run([str(py), str(SELF_CHECK_SCRIPT)], cwd=str(ROOT),
                              env=_env_for_child()).returncode
    except Exception as error:
        print(f"[自检] 项目运行环境尚未就绪（{error}）；先用当前 Python 检查基础项…")
        return subprocess.run([sys.executable, str(SELF_CHECK_SCRIPT)], cwd=str(ROOT),
                              env=_env_for_child()).returncode


def run_tests(index_url: str | None = None) -> int:
    py = ensure_environment(index_url)
    cmd = [str(py), "-m", "unittest", "discover", "-s", "tests"]
    print("[测试] python -m unittest discover -s tests")
    return subprocess.run(cmd, cwd=str(ROOT), env=_env_for_child()).returncode


def _pause() -> None:
    try:
        input("\n按回车返回菜单…")
    except EOFError:
        pass


def show_menu(no_browser: bool = False, index_url: str | None = None) -> int:
    """交互式菜单：让不熟悉命令行的用户双击即可选择工具。"""
    try:
        while True:
            print()
            print("=" * 62)
            print("  明日方舟终末地环带斗牌辅助工具 · 启动菜单")
            print("=" * 62)
            print("  1  牌局助手（截图导入 / 实时监控 / 手动校准）    默认 8765")
            print("  2  游戏配置工具（切换 / 编辑游戏布局）            默认 8770")
            print("  3  视频校准工具（浏览器打开 · 逐帧手动标注）")
            print("  4  环境自检（Python / 依赖 / 模板 / Ollama）")
            print("  5  仅安装或修复运行环境")
            print("  0  退出")
            try:
                choice = input("请输入序号（直接回车 = 启动 1 牌局助手）：").strip().lower()
            except EOFError:
                print()
                return 0
            if choice in ("0", "q", "quit", "exit", "退出"):
                return 0
            if choice == "":
                choice = "1"
            try:
                if choice in ("1", "助手", "assistant", "app"):
                    launch_server(APP_SCRIPT, "环带斗牌牌局助手", DEFAULT_APP_PORT, no_browser, index_url)
                    _pause()
                elif choice in ("2", "配置", "配置工具", "config"):
                    launch_server(CONFIG_SCRIPT, "游戏配置工具", DEFAULT_CONFIG_PORT, no_browser, index_url)
                    _pause()
                elif choice in ("3", "校准", "校准工具", "calibrate"):
                    open_calibrator()
                    _pause()
                elif choice in ("4", "自检", "check"):
                    run_self_check()
                    _pause()
                elif choice in ("5", "安装", "install"):
                    py = ensure_environment(index_url)
                    print(f"[完成] 运行环境已就绪：{py}")
                    _pause()
                else:
                    print("无效选项，请输入 0~5。")
            except KeyboardInterrupt:
                print("\n已中断，返回菜单。")
                continue
            except Exception as error:
                print(f"[失败] {error}")
                _pause()
    except KeyboardInterrupt:
        print("\n已退出。")
        return 0


def usage() -> None:
    print(__doc__.strip())


def main(argv: list[str] | None = None) -> int:
    setup_console()
    raw = list(sys.argv[1:] if argv is None else argv)
    no_browser = False
    no_menu = False
    index_url: str | None = None
    positional: list[str] = []
    index = 0
    while index < len(raw):
        arg = raw[index]
        if arg == "--no-browser":
            no_browser = True
        elif arg == "--no-menu":
            no_menu = True
        elif arg in ("-h", "--help", "help", "帮助"):
            usage()
            return 0
        elif arg == "--index-url":
            if index + 1 >= len(raw):
                print("--index-url 需要一个地址，例如：--index-url https://pypi.tuna.tsinghua.edu.cn/simple")
                return 2
            index_url = raw[index + 1]
            index += 1
        elif arg.startswith("-"):
            print(f"未知选项：{arg}")
            usage()
            return 2
        else:
            positional.append(arg)
        index += 1

    command = positional[0].lower() if positional else None
    try:
        if command is None:
            if no_menu or not sys.stdin.isatty():
                usage()
                return 0 if no_menu else 2
            return show_menu(no_browser=no_browser, index_url=index_url)

        if command in ("assistant", "app", "main", "助手", "主程序", "1"):
            return launch_server(APP_SCRIPT, "环带斗牌牌局助手", DEFAULT_APP_PORT, no_browser, index_url)
        if command in ("config", "configtool", "配置", "配置工具", "2"):
            return launch_server(CONFIG_SCRIPT, "游戏配置工具", DEFAULT_CONFIG_PORT, no_browser, index_url)
        if command in ("calibrate", "calibration", "校准", "校准工具", "3"):
            return open_calibrator()
        if command in ("check", "selfcheck", "自检", "4"):
            return run_self_check()
        if command in ("install", "setup", "安装", "5"):
            py = ensure_environment(index_url)
            print(f"[完成] 运行环境已就绪：{py}")
            return 0
        if command in ("test", "tests", "测试"):
            return run_tests(index_url)

        print(f"未知命令：{positional[0]}")
        print()
        usage()
        return 2
    except KeyboardInterrupt:
        print("\n已取消。")
        return 0
    except Exception as error:
        print(f"[失败] {error}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

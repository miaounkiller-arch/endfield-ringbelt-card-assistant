"""可移植性 / 运行环境封装回归测试。

覆盖：跨平台窗口捕获降级、Ollama 地址可配置、启动器环境逻辑与端口选择、
环境自检结构、助手接口的平台字段、跨平台入口文件。
"""
import contextlib
import importlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bootstrap_env as be  # noqa: E402
import window_capture as wc  # noqa: E402
import 环境自检 as selfcheck  # noqa: E402


class VenvSelectionTests(unittest.TestCase):
    """venv 目录/解释器选择：保证跨平台拷贝后能重建对应平台的环境。"""

    def test_venv_python_paths(self):
        self.assertEqual(be.venv_python(Path("v"), "win32"), Path("v") / "Scripts" / "python.exe")
        self.assertEqual(be.venv_python(Path("v"), "linux"), Path("v") / "bin" / "python")
        self.assertEqual(be.venv_python(Path("v"), "darwin"), Path("v") / "bin" / "python")

    def test_pick_reuses_matching_platform_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / ".venv"
            (base / "bin").mkdir(parents=True)
            (base / "bin" / "python").write_text("", encoding="utf-8")
            self.assertEqual(be.pick_venv_dir(base, "linux"), base)
            self.assertEqual(be.pick_venv_dir(base, "darwin"), base)
            # Windows 视角看不到 Scripts/python.exe -> 改用 .venv-win32，不破坏原目录
            self.assertEqual(be.pick_venv_dir(base, "win32"), base.with_name(".venv-win32"))

    def test_pick_isolates_foreign_venv(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / ".venv"
            (base / "Scripts").mkdir(parents=True)
            (base / "Scripts" / "python.exe").write_text("", encoding="utf-8")
            # 从 Windows 拷来的 .venv 在 Linux 上 -> .venv-linux
            self.assertEqual(be.pick_venv_dir(base, "linux"), base.with_name(".venv-linux"))
            self.assertEqual(be.pick_venv_dir(base, "win32"), base)

    def test_pick_creates_base_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / ".venv"
            self.assertEqual(be.pick_venv_dir(base, "linux"), base)
            self.assertEqual(be.pick_venv_dir(base, "win32"), base)

    def test_pick_existing_empty_base_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / ".venv"
            base.mkdir()
            self.assertEqual(be.pick_venv_dir(base, "linux"), base.with_name(".venv-linux"))
            self.assertEqual(be.pick_venv_dir(base, "win32"), base.with_name(".venv-win32"))


class PortTests(unittest.TestCase):
    def test_find_free_port_skips_occupied(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        occupied = sock.getsockname()[1]
        try:
            self.assertFalse(be.port_available(occupied))
            picked = be.find_free_port(occupied, attempts=50)
            self.assertNotEqual(picked, occupied)
            self.assertTrue(be.port_available(picked))
        finally:
            sock.close()

    def test_find_free_port_returns_preferred_when_available(self):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
        probe.close()
        if be.port_available(port):
            self.assertEqual(be.find_free_port(port, attempts=1), port)


class OllamaUrlTests(unittest.TestCase):
    def test_normalize_ollama_url(self):
        self.assertEqual(be.normalize_ollama_url(None), "http://127.0.0.1:11434")
        self.assertEqual(be.normalize_ollama_url("   "), "http://127.0.0.1:11434")
        self.assertEqual(be.normalize_ollama_url("192.168.1.5:11434"), "http://192.168.1.5:11434")
        self.assertEqual(be.normalize_ollama_url("http://10.0.0.2:11434/"), "http://10.0.0.2:11434")
        self.assertEqual(be.normalize_ollama_url("https://gpu.lan:11434///"), "https://gpu.lan:11434")

    def test_ai_module_follows_env(self):
        import AI牌面识别 as ai

        self.assertEqual(ai.normalize_ollama_url("10.0.0.2:11434"), "http://10.0.0.2:11434")
        saved = {key: os.environ.get(key) for key in ("OLLAMA_URL", "OLLAMA_HOST")}
        try:
            os.environ.pop("OLLAMA_URL", None)
            os.environ.pop("OLLAMA_HOST", None)
            base_url = ai.OllamaVision().url
            self.assertTrue(base_url.startswith(("http://", "https://")), base_url)
            os.environ["OLLAMA_URL"] = "192.168.9.9:11435/"
            self.assertEqual(ai.OllamaVision().url, "http://192.168.9.9:11435")
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_config_tool_normalize(self):
        tool_dir = str(ROOT / "游戏配置工具")
        sys.path.insert(0, tool_dir)
        try:
            module = importlib.import_module("游戏配置工具")
            self.assertEqual(module.normalize_ollama_url("10.0.0.2:11434/"),
                             "http://10.0.0.2:11434")
            self.assertEqual(module.normalize_ollama_url(""), "http://127.0.0.1:11434")
        finally:
            if tool_dir in sys.path:
                sys.path.remove(tool_dir)


class FrontendTests(unittest.TestCase):
    def test_calibrator_ollama_url_configurable(self):
        html = (ROOT / "视频校准工具" / "视频校准工具.html").read_text(encoding="utf-8")
        self.assertIn('id="ollamaUrl"', html)
        self.assertIn("ollamaBase()", html)
        self.assertIn("localStorage", html)
        self.assertIn("ollamaBase() + '/api/generate'", html)
        self.assertNotIn("fetch('http://127.0.0.1:11434", html)

    def test_assistant_ui_handles_unsupported_platform(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("data.supported === false", js)


class WindowCaptureFallbackTests(unittest.TestCase):
    def test_platform_info_matches_platform(self):
        info = wc.platform_info()
        self.assertEqual(info["window_capture"], sys.platform == "win32")
        self.assertTrue(info["demo_available"])
        if sys.platform != "win32":
            self.assertTrue(info["message"])

    def test_non_windows_fallback(self):
        original = wc.IS_WINDOWS
        wc.IS_WINDOWS = False
        try:
            self.assertEqual(wc.list_windows(), [])
            self.assertFalse(wc.window_exists(123))
            self.assertEqual(wc.window_title(123), "")
            with self.assertRaises(ValueError) as ctx:
                wc.capture(123)
            self.assertIn("Windows", str(ctx.exception))
            # 演示模式不依赖 Win32，降级后仍可用
            frame = wc.demo_frame(0)
            self.assertEqual(frame.shape[:2], (1080, 1920))
        finally:
            wc.IS_WINDOWS = original

    def test_monitor_rejects_real_window_on_non_windows(self):
        from monitor import WindowMonitor

        original = wc.IS_WINDOWS
        wc.IS_WINDOWS = False
        try:
            monitor = WindowMonitor(lambda image: {})
            with self.assertRaises(ValueError) as ctx:
                monitor._validate({"hwnd": 12345})
            self.assertIn("Windows", str(ctx.exception))
            clean = monitor._validate({"hwnd": wc.DEMO_HWND})
            self.assertEqual(clean["hwnd"], wc.DEMO_HWND)
        finally:
            wc.IS_WINDOWS = original

    def test_list_windows_on_windows(self):
        if sys.platform != "win32":
            self.skipTest("仅在 Windows 下检查真实窗口枚举")
        self.assertIsInstance(wc.list_windows(), list)


class AssistantApiTests(unittest.TestCase):
    """用内嵌 HTTP 服务验证：非 Windows 平台下接口给出明确提示而不崩溃。"""

    @classmethod
    def setUpClass(cls):
        from app import Handler

        cls._orig_windows = wc.IS_WINDOWS
        wc.IS_WINDOWS = False
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        wc.IS_WINDOWS = cls._orig_windows

    def _get(self, path):
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=10) as response:
            return json.loads(response.read().decode("utf-8"))

    def test_windows_endpoint_reports_unsupported(self):
        data = self._get("/api/windows")
        self.assertFalse(data["supported"])
        self.assertEqual(data["windows"], [])
        self.assertEqual(data["platform"], "other")
        self.assertTrue(data["message"])
        self.assertEqual(data["demo_hwnd"], wc.DEMO_HWND)

    def test_monitor_start_rejects_real_window_clearly(self):
        payload = json.dumps({"config": {"hwnd": 4321, "interval": 1.0}}).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/monitor/start", data=payload,
            headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=10)
        self.assertEqual(ctx.exception.code, 400)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn("Windows", body.get("error", ""))


class LauncherCliTests(unittest.TestCase):
    def test_help_and_error_paths(self):
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            self.assertEqual(be.main(["--no-menu"]), 0)
        self.assertIn("跨平台", buffer.getvalue())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(be.main(["assistant", "--bad-option"]), 2)
            self.assertEqual(be.main(["unknown-command"]), 2)
            self.assertEqual(be.main(["--index-url"]), 2)
            self.assertEqual(be.main(["help"]), 0)

    def test_wrapper_entry_runs(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "启动.py"), "--no-menu"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(ROOT), timeout=60)
        self.assertEqual(proc.returncode, 0)
        self.assertIn("跨平台", proc.stdout)

    def test_dependency_probe(self):
        ok, detail = be.python_has_deps(sys.executable)
        self.assertTrue(ok, detail)
        self.assertIn("opencv", detail)

    def test_portable_entry_files(self):
        bat = (ROOT / "start.bat").read_text(encoding="utf-8")
        self.assertIn("bootstrap_env.py", bat)
        self.assertIn("chcp 65001", bat)
        sh = (ROOT / "start.sh").read_text(encoding="utf-8")
        self.assertIn("bootstrap_env.py", sh)
        self.assertIn("python3", sh)
        req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        for name in ("numpy", "opencv-python-headless", "Pillow"):
            self.assertIn(name, req)
        self.assertTrue((ROOT / "使用说明.md").is_file())
        self.assertTrue((ROOT / "README.md").is_file())

    def test_mit_license(self):
        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertTrue(license_text.startswith("MIT License"))
        self.assertIn("Permission is hereby granted", license_text)
        self.assertIn("MIT", (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertIn("LICENSE", (ROOT / "THIRD_PARTY_NOTICES.txt").read_text(encoding="utf-8"))


class UnicodePathIoTests(unittest.TestCase):
    """中文目录/用户名下的图片读写（Windows 下 cv2.imread/write 无法直接读非 ASCII 路径）。"""

    def test_image_io_handles_chinese_paths(self):
        import numpy as np
        import image_io

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "中文目录测试"
            folder.mkdir()
            target = folder / "示例图.png"
            image = np.zeros((20, 30, 3), dtype=np.uint8)
            image[:, :] = (10, 200, 30)
            self.assertTrue(image_io.imwrite(target, image))
            back = image_io.imread(target)
            self.assertIsNotNone(back)
            self.assertEqual(back.shape, (20, 30, 3))

    def test_project_files_readable_with_absolute_paths(self):
        import image_io

        root = Path(__file__).resolve().parent.parent
        image = image_io.imread(root / "calibration" / "cal1_120s.jpg")
        self.assertIsNotNone(image)
        self.assertEqual(image.shape[:2], (1080, 1920))


class EnvironmentCheckTests(unittest.TestCase):
    def test_run_checks_structure(self):
        checks = selfcheck.run_checks()
        self.assertTrue(checks)
        names = {item["name"]: item for item in checks}
        for item in checks:
            self.assertIn(item["level"], ("ok", "warn", "fail"))
            self.assertTrue(item["detail"])
        for expected in ("Python 版本", "运行依赖", "牌面模板库", "游戏配置",
                         "项目目录写权限", "本地 AI（Ollama）"):
            self.assertIn(expected, names)
        if sys.version_info >= be.MIN_PYTHON:
            self.assertEqual(names["Python 版本"]["level"], "ok")
        self.assertEqual(names["牌面模板库"]["level"], "ok", names["牌面模板库"])
        self.assertIn("个模板", names["牌面模板库"]["detail"])

    def test_cli_output(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "环境自检.py")],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            cwd=str(ROOT), timeout=120)
        self.assertIn(proc.returncode, (0, 1))
        self.assertIn("环境自检", proc.stdout)
        self.assertIn("结果：", proc.stdout)


if __name__ == "__main__":
    unittest.main()

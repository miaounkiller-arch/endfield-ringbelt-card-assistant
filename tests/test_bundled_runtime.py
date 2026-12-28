"""免安装（目标设备没有 Python）回归测试。

覆盖：嵌入式 ._pth 生成规则、内置运行时识别、runtime 打包目录保留规则、
环境自检对内置运行时的报告，以及 Windows 下 start.bat 在“无系统 Python”环境中的真实启动。
"""
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

import bootstrap_env as be  # noqa: E402
import build_runtime as br  # noqa: E402
import package_portable as pp  # noqa: E402

RUNTIME_PY = ROOT / "runtime" / "python.exe"
HAS_RUNTIME = RUNTIME_PY.is_file() and (ROOT / "runtime" / "EMBEDDED.txt").is_file()


def _run_runtime(*args, timeout=180):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [str(RUNTIME_PY), "-X", "utf8", *args], cwd=str(ROOT), env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


class EmbeddedRuntimeConfigTests(unittest.TestCase):
    def test_pth_lists_project_root_and_site_packages(self):
        text = br.build_pth_content()
        lines = text.splitlines()
        self.assertEqual(lines[0], "python313.zip")
        self.assertIn(".", lines)
        self.assertIn("..", lines)  # 项目根目录：否则 app.py 无法 import recognizer
        self.assertIn("import site", lines)
        self.assertIn("Lib\\site-packages", lines)
        self.assertIn("\r\n", text)

    def test_embed_url_default_and_mirror(self):
        self.assertTrue(br.embed_url().startswith("https://www.python.org/ftp/python/"))
        self.assertTrue(br.embed_url().endswith("python-3.13.14-embed-amd64.zip"))
        self.assertEqual(
            br.embed_url("https://npmmirror.com/mirrors/python/"),
            "https://npmmirror.com/mirrors/python/3.13.14/python-3.13.14-embed-amd64.zip")

    def test_required_runtime_files_match_package_list(self):
        self.assertEqual(tuple(pp.RUNTIME_REQUIRED_FILES), br.REQUIRED_RUNTIME_FILES)

    def test_is_embedded_runtime_checks_location_and_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "runtime"
            (runtime / "Lib" / "site-packages").mkdir(parents=True)
            fake_python = runtime / "python.exe"
            fake_python.write_bytes(b"")
            saved = be.RUNTIME_DIR
            be.RUNTIME_DIR = runtime
            try:
                self.assertFalse(be.is_embedded_runtime(fake_python))  # 还没有 EMBEDDED.txt
                (runtime / "EMBEDDED.txt").write_text("built", encoding="utf-8")
                self.assertTrue(be.is_embedded_runtime(fake_python))
                outside = Path(tmp) / ".venv" / "Scripts" / "python.exe"
                outside.parent.mkdir(parents=True)
                outside.write_bytes(b"")
                self.assertFalse(be.is_embedded_runtime(outside))
            finally:
                be.RUNTIME_DIR = saved


class RuntimePackagingRulesTests(unittest.TestCase):
    def test_underscore_dirs_kept_inside_runtime_only(self):
        self.assertTrue(pp._excluded_dir("_shots", top_level=True))
        self.assertFalse(pp._excluded_dir("_core", top_level=False))
        self.assertFalse(pp._excluded_dir("_utils", top_level=False))
        self.assertTrue(pp._excluded_dir("__pycache__", top_level=False))
        self.assertTrue(pp._excluded_dir(".git", top_level=False))
        self.assertTrue(pp._excluded_dir(".venv", top_level=True))

    def test_collect_keeps_nested_runtime_underscore_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keep = root / "runtime" / "Lib" / "site-packages" / "numpy" / "_core" / "__init__.py"
            keep.parent.mkdir(parents=True)
            keep.write_text("x", encoding="utf-8")
            dropped = [
                root / "_shots" / "shot.png",
                root / ".runtime-cache" / "embed.zip",
                root / "runtime" / "Lib" / "site-packages" / "numpy" / "__pycache__" / "x.pyc",
            ]
            for path in dropped:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("x", encoding="utf-8")
            files, _ = pp.collect(root)
            relative = {path.relative_to(root).as_posix() for path in files}
            self.assertIn("runtime/Lib/site-packages/numpy/_core/__init__.py", relative)
            self.assertNotIn("_shots/shot.png", relative)
            self.assertNotIn(".runtime-cache/embed.zip", relative)
            self.assertNotIn("runtime/Lib/site-packages/numpy/__pycache__/x.pyc", relative)

    def test_collect_splits_base_and_oneclick(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "start.bat").write_text("x", encoding="utf-8")
            script = root / pp.ONECLICK_DIR / "install.bat"
            script.parent.mkdir()
            script.write_text("x", encoding="utf-8")
            base_files, _ = pp.collect(root, edition="base")
            oneclick_files, _ = pp.collect(root, edition="oneclick")
            base_relative = {path.relative_to(root).as_posix() for path in base_files}
            oneclick_relative = {path.relative_to(root).as_posix() for path in oneclick_files}
            self.assertIn("start.bat", base_relative)
            self.assertNotIn(f"{pp.ONECLICK_DIR}/install.bat", base_relative)
            self.assertIn(f"{pp.ONECLICK_DIR}/install.bat", oneclick_relative)

    def test_convenience_and_license_files_are_required(self):
        for name in ("快速开始.txt", "一键自检.bat", "THIRD_PARTY_NOTICES.txt", "LICENSE",
                     "licenses/Python-LICENSE.txt", "licenses/OpenCV-LICENSE.txt"):
            self.assertIn(name, pp.REQUIRED_FILES)
        if not (ROOT / pp.ONECLICK_DIR).is_dir():
            self.skipTest("基础包不含可选AI/（oneclick 专属脚本）")
        for name in pp.ONECLICK_REQUIRED_FILES:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_version_text_identifies_edition(self):
        self.assertIn("基础包", pp.version_text("base"))
        self.assertIn("一键包", pp.version_text("oneclick"))
        self.assertIn(pp.PACKAGE_VERSION, pp.version_text("base"))

    def test_verify_requires_runtime_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "incomplete.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("demo/start.bat", "")
            with self.assertRaises(RuntimeError) as ctx:
                pp.verify(archive, "demo", require_runtime=True)
            self.assertIn("runtime/python.exe", str(ctx.exception))
            with self.assertRaises(RuntimeError) as ctx2:
                pp.verify(archive, "demo", require_runtime=False)
            self.assertNotIn("runtime/python.exe", str(ctx2.exception))

    @unittest.skipUnless(HAS_RUNTIME, "尚未构建 runtime/（python tools/build_runtime.py）")
    def test_collect_includes_real_runtime_and_excludes_venv(self):
        files, _ = pp.collect(ROOT)
        relative = {path.relative_to(ROOT).as_posix() for path in files}
        for name in pp.RUNTIME_REQUIRED_FILES:
            self.assertIn(f"runtime/{name}", relative)
        self.assertIn("runtime/Lib/site-packages/numpy/_core/__init__.py", relative)
        self.assertFalse(any(rel.startswith(".venv/") for rel in relative))
        self.assertFalse(any(rel.startswith(".runtime-") for rel in relative))


class StartScriptTests(unittest.TestCase):
    def test_start_bat_prefers_runtime_ascii_crlf(self):
        raw = (ROOT / "start.bat").read_bytes()
        self.assertTrue(all(byte < 128 for byte in raw), "start.bat 必须保持纯 ASCII")
        self.assertIn(b"\r\n", raw)
        self.assertEqual(raw.count(b"\n"), raw.count(b"\r\n"), "start.bat 必须全部为 CRLF")
        text = raw.decode("ascii")
        runtime_pos = text.index("runtime\\python.exe")
        venv_pos = text.index(".venv\\Scripts\\python.exe")
        self.assertLess(runtime_pos, venv_pos, "start.bat 中内置运行时必须优先于 .venv 检测")
        self.assertIn("bootstrap_env.py", text)
        self.assertIn("chcp 65001", text)

    def test_start_sh_bootstraps_python_when_missing(self):
        raw = (ROOT / "start.sh").read_bytes()
        self.assertNotIn(b"\r", raw, "start.sh 必须使用 LF 换行，否则 Linux/macOS 无法执行")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("#!/usr/bin/env sh"))
        self.assertIn("runtime/bin/python3", text)
        self.assertIn("python-build-standalone", text)
        self.assertIn("DOUDIZHU_RUNTIME_URL", text)
        self.assertIn('bootstrap_env.py "$@"', text)

    def test_start_sh_syntax_when_sh_available(self):
        import shutil
        sh = shutil.which("sh")
        if not sh:
            self.skipTest("当前环境没有 sh")
        proc = subprocess.run([sh, "-n", str(ROOT / "start.sh")],
                              capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr)


class InstalledRuntimeIntegrationTests(unittest.TestCase):
    @unittest.skipUnless(HAS_RUNTIME, "尚未构建 runtime/（python tools/build_runtime.py）")
    def test_runtime_imports_all_dependencies(self):
        summary = br.verify_runtime(ROOT / "runtime")
        self.assertIn("Python 3.13", summary)
        self.assertIn("numpy", summary)
        self.assertIn("opencv", summary)
        self.assertIn("Pillow", summary)

    @unittest.skipUnless(HAS_RUNTIME, "尚未构建 runtime/（python tools/build_runtime.py）")
    def test_embedded_runtime_is_detected_and_reused(self):
        proc = _run_runtime("bootstrap_env.py", "install")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("内置 Python 运行环境", proc.stdout)
        self.assertNotIn(".venv", proc.stdout)

    @unittest.skipUnless(HAS_RUNTIME, "尚未构建 runtime/（python tools/build_runtime.py）")
    def test_selfcheck_reports_bundled_runtime(self):
        proc = _run_runtime("环境自检.py")
        self.assertIn(proc.returncode, (0, 1), proc.stdout + proc.stderr)
        self.assertIn("内置 Python 运行环境", proc.stdout)
        self.assertNotIn("尚未创建", proc.stdout)

    @unittest.skipUnless(sys.platform == "win32" and HAS_RUNTIME,
                         "仅在 Windows 且已构建 runtime/ 时实跑 start.bat")
    def test_start_bat_runs_without_system_python(self):
        """清空 PATH / 用户目录中的 Python，验证 start.bat 只用 runtime/ 就能通过环境自检。"""
        with tempfile.TemporaryDirectory() as home:
            env = os.environ.copy()
            env["PATH"] = r"C:\Windows\System32;C:\Windows"
            env["LOCALAPPDATA"] = str(Path(home) / "LocalAppData")
            env["APPDATA"] = str(Path(home) / "AppData")
            env["USERPROFILE"] = home
            for name in ("PYTHONHOME", "PYTHONPATH"):
                env.pop(name, None)
            proc = subprocess.run(
                ["cmd.exe", "/d", "/c", "start.bat", "check"], cwd=str(ROOT), env=env,
                capture_output=True, timeout=180)
            output = proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
            self.assertEqual(proc.returncode, 0, output[-1200:])
            self.assertIn("内置 Python 运行环境", output)
            self.assertIn(str(RUNTIME_PY), output)


if __name__ == "__main__":
    unittest.main()

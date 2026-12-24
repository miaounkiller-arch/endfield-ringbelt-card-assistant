"""构建 Windows 免安装运行环境 runtime/（仅标准库；需要联网下载一次）。

产物：项目根目录下的 runtime/，包含：
    - 官方 Python 3.13 嵌入式发行版（python.org，解压即用，可随目录整体拷贝）
    - requirements.txt 中的全部运行依赖（numpy / opencv-python-headless / Pillow）
    - EMBEDDED.txt 标记与版本信息

有了 runtime/ 后，Windows 目标设备即使没有安装 Python，双击 start.bat 也能直接运行；
tools/package_portable.py 会把它一起打进便携 zip（约 80 MB）。

用法：
    python tools/build_runtime.py
    python tools/build_runtime.py --mirror https://npmmirror.com/mirrors/python --index-url https://mirrors.aliyun.com/pypi/simple/
    python tools/build_runtime.py --force        # 忽略缓存，重新下载并重建

注意：runtime/ 是构建产物，已被 .gitignore 忽略，不提交到源码仓库。
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNTIME_DIR = ROOT / "runtime"
CACHE_DIR = ROOT / ".runtime-cache"
REQUIREMENTS = ROOT / "requirements.txt"

PYTHON_VERSION = "3.13.14"
PYTHON_MAJOR_MINOR = "3.13"
PYTHON_TAG = "313"
EMBED_FILENAME = f"python-{PYTHON_VERSION}-embed-amd64.zip"
EMBED_URL = f"https://www.python.org/ftp/python/{PYTHON_VERSION}/{EMBED_FILENAME}"
EMBED_SHA256 = "90b4e5b9898b72d744650524bff92377c367f44bd5fbd09e3148656c080ad907"
PTH_FILENAME = f"python{PYTHON_TAG}._pth"
ZIP_FILENAME = f"python{PYTHON_TAG}.zip"
DLL_FILENAME = f"python{PYTHON_TAG}.dll"
MARKER_FILENAME = "EMBEDDED.txt"
DEFAULT_MIRROR = "https://www.python.org/ftp/python"

# 构建后必须存在的文件（相对 runtime/）
REQUIRED_RUNTIME_FILES = (
    "python.exe",
    PTH_FILENAME,
    ZIP_FILENAME,
    DLL_FILENAME,
    MARKER_FILENAME,
    "Lib/site-packages/numpy/__init__.py",
    "Lib/site-packages/cv2/__init__.py",
    "Lib/site-packages/PIL/__init__.py",
)

PROBE_CODE = (
    "import sys, ssl, sqlite3, numpy, cv2, PIL, image_io, bootstrap_env; "
    "print('Python', sys.version.split()[0], '| numpy', numpy.__version__, "
    "'| opencv', cv2.__version__, '| Pillow', PIL.__version__)"
)


def setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_pth_content() -> str:
    """返回 python313._pth 的完整文本（CRLF 换行）。

    条目相对 ._pth 所在目录（runtime/）解析：
      python313.zip      标准库
      .                  runtime/
      ..                 项目根目录（app.py / recognizer.py 等）
      Lib\\site-packages 预装依赖
    启用 ._pth 后 Python 进入 isolated 模式（忽略 PYTHONPATH），
    所以项目根目录必须显式写进来，脚本目录不会自动加入 sys.path。
    """
    lines = [
        ZIP_FILENAME,
        ".",
        "..",
        "",
        "# Uncomment to run site.main() automatically",
        "import site",
        "Lib\\site-packages",
    ]
    return "\r\n".join(lines) + "\r\n"


def embed_url(mirror: str | None = None) -> str:
    """按镜像前缀拼出嵌入式 Python 下载地址（前缀默认 python.org）。"""
    base = (mirror or DEFAULT_MIRROR).rstrip("/")
    return f"{base}/{PYTHON_VERSION}/{EMBED_FILENAME}"


def download_embed(mirror: str | None = None, force: bool = False) -> Path:
    """下载官方嵌入式 Python 到缓存目录并校验 SHA-256，返回缓存路径。"""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cached = CACHE_DIR / EMBED_FILENAME
    if not force and cached.is_file() and sha256_file(cached) == EMBED_SHA256:
        print(f"[运行时] 使用已缓存的嵌入式 Python：{cached.name}")
        return cached

    url = embed_url(mirror)
    part = cached.with_name(cached.name + ".part")
    if part.exists():
        part.unlink()
    print(f"[运行时] 正在下载嵌入式 Python {PYTHON_VERSION}（约 10 MB）：{url}")
    request = urllib.request.Request(url, headers={"User-Agent": "endfield-ringbelt-card-assistant"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response, part.open("wb") as out:
            shutil.copyfileobj(response, out, length=1024 * 256)
    except Exception as error:
        if part.exists():
            part.unlink()
        raise RuntimeError(
            f"下载嵌入式 Python 失败：{error}\n"
            "    可尝试国内镜像重试：python tools/build_runtime.py "
            "--mirror https://npmmirror.com/mirrors/python"
        ) from error

    digest = sha256_file(part)
    if digest != EMBED_SHA256:
        part.unlink()
        raise RuntimeError(
            f"嵌入式 Python 校验失败（SHA-256 不匹配）：期望 {EMBED_SHA256}，实际 {digest}。"
            "下载可能被篡改或镜像未同步，已删除临时文件。")
    os.replace(part, cached)
    return cached


def install_dependencies(target: Path, index_url: str | None = None) -> None:
    """用当前项目的 pip 把 requirements.txt 装进 runtime/Lib/site-packages。

    显式指定 win_amd64 / CPython 3.13 标签，避免在非 Windows 或其它 Python 版本下解析错 wheel。
    """
    if not REQUIREMENTS.is_file():
        raise RuntimeError(f"找不到依赖清单：{REQUIREMENTS}")
    target.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "pip", "install",
        "--disable-pip-version-check", "--no-compile",
        "--only-binary=:all:",
        "--platform", "win_amd64",
        "--python-version", PYTHON_MAJOR_MINOR,
        "--implementation", "cp",
        "--abi", f"cp{PYTHON_TAG}",
        "--target", str(target),
        "-r", str(REQUIREMENTS),
    ]
    if index_url:
        cmd += ["-i", index_url]
    print("[运行时] 正在把运行依赖安装进内置运行环境（numpy / opencv-python-headless / Pillow）…")
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        raise RuntimeError(
            "依赖安装失败。可尝试国内镜像重试：python tools/build_runtime.py "
            "--index-url https://mirrors.aliyun.com/pypi/simple/")


def write_marker(runtime_dir: Path, details: str) -> None:
    """写 EMBEDDED.txt：用于启动器识别“这是内置运行时”，同时记录版本。"""
    text = (
        "明日方舟终末地环带斗牌辅助工具 · 内置 Windows Python 运行环境\n"
        f"Python: {PYTHON_VERSION} (embeddable, win64)\n"
        f"Built: {date.today().isoformat()}\n"
        f"Packages: {details}\n"
        "Note: 由 tools/build_runtime.py 自动生成；删除 runtime/ 后可用系统 Python 启动或重建。\n"
    )
    (runtime_dir / MARKER_FILENAME).write_text(text, encoding="utf-8")


def check_runtime_files(runtime_dir: Path) -> None:
    """检查 runtime/ 关键文件是否齐全，缺失时抛出带说明的异常。"""
    missing = [name for name in REQUIRED_RUNTIME_FILES if not (runtime_dir / name).is_file()]
    if missing:
        raise RuntimeError("内置运行环境不完整，缺少：" + "、".join(missing))


def probe_runtime(runtime_dir: Path) -> str:
    """用 runtime 的解释器真实导入依赖与项目模块，返回版本摘要。"""
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    try:
        proc = subprocess.run(
            [str(runtime_dir / "python.exe"), "-X", "utf8", "-c", PROBE_CODE],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=120, env=env,
        )
    except Exception as error:
        raise RuntimeError(f"内置 Python 无法启动：{error}") from error
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()[-600:]
        raise RuntimeError(f"内置 Python 无法导入运行依赖：{detail}")
    return proc.stdout.strip()


def verify_runtime(runtime_dir: Path = RUNTIME_DIR) -> str:
    """校验 runtime/ 文件齐全且可真实导入依赖与项目模块；返回版本摘要。"""
    check_runtime_files(runtime_dir)
    return probe_runtime(runtime_dir)


def _remove_tree(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)


def build(mirror: str | None = None, index_url: str | None = None,
          force: bool = False) -> dict:
    """下载 → 解压 → 写 ._pth → 装依赖 → 自检 → 替换 runtime/，返回统计信息。"""
    embed = download_embed(mirror, force)
    tmp = ROOT / f".runtime-build-{os.getpid()}"
    backup = ROOT / f".runtime-old-{os.getpid()}"
    _remove_tree(tmp)
    _remove_tree(backup)
    tmp.mkdir(parents=True)
    try:
        print(f"[运行时] 解压嵌入式 Python 到 {tmp.name} …")
        with zipfile.ZipFile(embed) as archive:
            archive.extractall(tmp)
        pth = tmp / PTH_FILENAME
        if not pth.is_file():
            raise RuntimeError(f"嵌入式 Python 压缩包内缺少 {PTH_FILENAME}")
        pth.write_bytes(build_pth_content().encode("ascii"))

        install_dependencies(tmp / "Lib" / "site-packages", index_url)

        details = probe_runtime(tmp)
        write_marker(tmp, details)
        summary = verify_runtime(tmp)

        if RUNTIME_DIR.exists():
            os.replace(RUNTIME_DIR, backup)
            try:
                os.replace(tmp, RUNTIME_DIR)
            except Exception:
                os.replace(backup, RUNTIME_DIR)
                raise
            _remove_tree(backup)
        else:
            os.replace(tmp, RUNTIME_DIR)
    finally:
        _remove_tree(tmp)
        _remove_tree(backup)

    total = sum(path.stat().st_size for path in RUNTIME_DIR.rglob("*") if path.is_file())
    count = sum(1 for path in RUNTIME_DIR.rglob("*") if path.is_file())
    return {
        "runtime": str(RUNTIME_DIR),
        "summary": summary,
        "files": count,
        "size_mb": round(total / 1024 / 1024, 1),
    }


def main(argv: list[str] | None = None) -> int:
    setup_console()
    parser = argparse.ArgumentParser(description="构建 Windows 免安装运行环境 runtime/（内置 Python 3.13 + 运行依赖）")
    parser.add_argument("--mirror", default=None,
                        help="嵌入式 Python 下载前缀（默认 https://www.python.org/ftp/python；国内可用 https://npmmirror.com/mirrors/python）")
    parser.add_argument("--index-url", default=None,
                        help="pip 安装依赖使用的镜像源，例如 https://pypi.tuna.tsinghua.edu.cn/simple")
    parser.add_argument("--force", action="store_true", help="忽略缓存，重新下载嵌入式 Python")
    parser.add_argument("--check", action="store_true", help="只校验现有 runtime/，不重建")
    args = parser.parse_args(argv)

    try:
        if args.check:
            summary = verify_runtime(RUNTIME_DIR)
            print(f"[运行时] 校验通过：{summary}")
            return 0
        stats = build(mirror=args.mirror, index_url=args.index_url, force=args.force)
    except Exception as error:
        print(f"[构建失败] {error}")
        return 1

    print("[完成] Windows 内置运行环境已就绪：")
    print(f"  目录：{stats['runtime']}（{stats['files']} 个文件，解压后 {stats['size_mb']} MB）")
    print(f"  版本：{stats['summary']}")
    print("  下一步：运行 python tools/package_portable.py 生成免安装便携 zip"
          "（默认会把 runtime/ 一起打包，目标设备无需安装 Python）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

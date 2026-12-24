"""把明日方舟终末地环带斗牌辅助工具打成可直接分发到其它设备的便携 zip（仅标准库）。

打包内容：整个 明日方舟终末地环带斗牌辅助工具 目录（启动器 + 三个工具 + 配置 + 模板 + 校准截图 + 测试/工具脚本）
          + 内置 Windows 运行环境 runtime/（Python 3.13 嵌入式发行版 + 运行依赖）。
自动排除：.venv*（目标设备首次启动时自动重建）、__pycache__、*.pyc、隐藏文件/目录、
根目录下以下划线开头的临时文件/目录、.DS_Store / Thumbs.db 等；runtime/ 内部包自带的
下划线目录（如 numpy/_core）会保留。

目标设备解压后：
    - Windows：双击 start.bat，直接使用内置 runtime/，**无需安装 Python、无需联网装依赖**；
    - macOS / Linux：执行 sh start.sh（有系统 Python 则建 .venv 装依赖；没有则自动下载便携 Python）。

runtime/ 是构建产物（.gitignore 已忽略），打包前需先执行：
    python tools/build_runtime.py

用法：
    python tools/package_portable.py
    python tools/package_portable.py --out D:/分发/明日方舟终末地环带斗牌辅助工具.zip
    python tools/package_portable.py --name 明日方舟终末地环带斗牌辅助工具 --out ./便携包.zip
    python tools/package_portable.py --no-runtime     # 仅源码包（不含 runtime，需目标设备有 Python 或自动下载）

退出码：0 成功；1 缺关键文件 / 缺少 runtime / 打包后校验失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOP_NAME = "明日方舟终末地环带斗牌辅助工具"

EXCLUDED_DIRS = {".venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".idea", ".vscode"}
EXCLUDED_FILES = {".DS_Store", "Thumbs.db", "desktop.ini", ".gitignore"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".tmp", ".log"}

# 打包后必须存在的关键文件（防止漏包导致目标设备无法启动）
REQUIRED_FILES = [
    "start.bat",
    "start.sh",
    "启动.py",
    "bootstrap_env.py",
    "环境自检.py",
    "requirements.txt",
    "使用说明.md",
    "切换游戏使用说明.md",
    "app.py",
    "game_profile.py",
    "image_io.py",
    "llm_comment.py",
    "recognizer.py",
    "AI牌面识别.py",
    "视频校准工具/视频校准工具.html",
    "视频校准工具/导入模板.py",
    "游戏配置工具/游戏配置工具.py",
    "游戏配置工具/游戏配置工具.html",
    "游戏配置/明日方舟终末地环带斗牌.json",
    "assets/templates/manifest.json",
    "calibration/cal1_120s.jpg",
]

# 内置 Windows 运行时必须存在的文件（相对 runtime/；与 tools/build_runtime.py 保持一致）
RUNTIME_REQUIRED_FILES = [
    "python.exe",
    "python313._pth",
    "python313.zip",
    "python313.dll",
    "EMBEDDED.txt",
    "Lib/site-packages/numpy/__init__.py",
    "Lib/site-packages/cv2/__init__.py",
    "Lib/site-packages/PIL/__init__.py",
]


def _excluded_dir(name: str, top_level: bool = True) -> bool:
    """是否排除目录：缓存/隐藏目录始终排除；下划线临时目录只在项目根目录排除。

    runtime/ 内的第三方包（numpy、cv2 等）有大量以下划线开头的正常子目录
    （如 numpy/_core、numpy/_utils），不能按根目录临时目录的规则过滤。
    """
    if name in EXCLUDED_DIRS or name.startswith(".") or name == "__pycache__":
        return True
    return top_level and name.startswith("_")


def _excluded_file(name: str) -> bool:
    if name in EXCLUDED_FILES or name.startswith("."):
        return True
    if Path(name).suffix.lower() in EXCLUDED_SUFFIXES:
        return True
    return False


def collect(root: Path = ROOT) -> tuple[list[Path], list[Path]]:
    """收集要打包的文件与空目录（相对 root 下的绝对路径列表）。"""
    files: list[Path] = []
    empty_dirs: list[Path] = []
    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        rel = current_path.relative_to(root)
        dirnames[:] = sorted(
            name for name in dirnames
            if not _excluded_dir(name, top_level=(rel == Path(".")))
        )
        for name in sorted(filenames):
            if _excluded_file(name):
                continue
            files.append(current_path / name)
        if rel != Path(".") and not dirnames and not any(
                not _excluded_file(name) for name in filenames):
            empty_dirs.append(rel)
    return files, empty_dirs


def _write_executable_entry(zf: zipfile.ZipFile, file: Path, arcname: str) -> None:
    """像普通写入，但把 start.sh 的 Unix 权限标成 0o755，解压后可直接 ./start.sh。"""
    info = zipfile.ZipInfo.from_file(file, arcname)
    info.external_attr = 0o100755 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with zf.open(info, "w") as target:
        target.write(file.read_bytes())


def build(out_path: Path, top_name: str = DEFAULT_TOP_NAME, root: Path = ROOT,
          include_runtime: bool = True) -> dict:
    """生成 zip 并做内容校验，返回统计信息。"""
    out_path = Path(out_path).resolve()
    top_name = top_name.strip().strip("/\\") or DEFAULT_TOP_NAME
    root = Path(root).resolve()
    files, empty_dirs = collect(root)

    relative = {file.relative_to(root).as_posix() for file in files}
    required = list(REQUIRED_FILES)
    if include_runtime:
        required += [f"runtime/{name}" for name in RUNTIME_REQUIRED_FILES]
    missing = [name for name in required if name not in relative]
    if missing:
        if any(name.startswith("runtime/") for name in missing):
            raise RuntimeError(
                "项目缺少内置 Windows 运行环境（" + "、".join(missing) + "）。"
                "请先执行 python tools/build_runtime.py 构建 runtime/；"
                "若只想打不含运行时的源码包，请加 --no-runtime。")
        raise RuntimeError("项目缺少关键文件，打包中止：" + "、".join(missing))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    partial = out_path.with_name(out_path.name + ".partial")
    if partial.exists():
        partial.unlink()

    try:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
            for rel_dir in empty_dirs:
                info = zipfile.ZipInfo(f"{top_name}/{rel_dir.as_posix().rstrip('/')}/")
                info.external_attr = 0o40755 << 16
                zf.writestr(info, b"")
            for file in files:
                rel = file.relative_to(root).as_posix()
                arcname = f"{top_name}/{rel}"
                if file.name == "start.sh":
                    _write_executable_entry(zf, file, arcname)
                else:
                    zf.write(file, arcname)
        if out_path.exists():
            out_path.unlink()
        os.replace(partial, out_path)
    finally:
        if partial.exists():
            partial.unlink()

    stats = verify(out_path, top_name, require_runtime=include_runtime)
    stats.update({
        "path": str(out_path),
        "size_mb": round(out_path.stat().st_size / 1024 / 1024, 2),
        "source_files": len(files),
        "empty_dirs": [rel.as_posix() for rel in empty_dirs],
        "runtime_included": include_runtime,
    })
    return stats


def verify(zip_path: Path, top_name: str = DEFAULT_TOP_NAME,
           require_runtime: bool = True) -> dict:
    """校验 zip 完整性：可读、关键文件齐全、runtime 齐全、无虚拟环境/缓存、模板无缺失。"""
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"zip 校验失败，损坏条目：{bad}")
        names = zf.namelist()
        name_set = set(names)

        required = list(REQUIRED_FILES)
        if require_runtime:
            required += [f"runtime/{name}" for name in RUNTIME_REQUIRED_FILES]
        missing = [name for name in required if f"{top_name}/{name}" not in name_set]
        if missing:
            raise RuntimeError("zip 缺少关键文件：" + "、".join(missing))

        unwanted = [name for name in names
                    if any(part == "__pycache__" or part.startswith(".venv")
                           for part in name.split("/"))
                    or name.endswith((".pyc", ".partial"))]
        if unwanted:
            raise RuntimeError("zip 含有不应分发的缓存/虚拟环境：" + "、".join(unwanted[:5]))

        runtime_prefix = f"{top_name}/runtime/"
        runtime_entries = sum(1 for name in names if name.startswith(runtime_prefix))
        if require_runtime:
            pth_entries = [name for name in names
                           if name.startswith(runtime_prefix)
                           and name.rsplit("/", 1)[-1].endswith("._pth")]
            if not pth_entries:
                raise RuntimeError("zip 的 runtime/ 缺少 ._pth 路径配置文件")
            if runtime_entries < 200:
                raise RuntimeError(f"zip 的 runtime/ 文件数异常偏少（{runtime_entries} 个）")

        manifest_name = f"{top_name}/assets/templates/manifest.json"
        manifest = json.loads(zf.read(manifest_name).decode("utf-8"))
        template_prefix = f"{top_name}/assets/templates/"
        missing_templates = [entry.get("file") for entry in manifest
                             if f"{template_prefix}{entry.get('file', '')}" not in name_set]
        if missing_templates:
            raise RuntimeError("zip 内模板文件缺失：" + "、".join(map(str, missing_templates[:5])))

        return {
            "entries": len(names),
            "file_entries": sum(1 for name in names if not name.endswith("/")),
            "templates": len(manifest),
            "manifest_ok": True,
            "runtime_ok": bool(require_runtime and runtime_entries),
            "runtime_entries": runtime_entries,
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把明日方舟终末地环带斗牌辅助工具打成可跨设备分发的便携 zip")
    parser.add_argument("--out", default=None,
                        help="输出 zip 路径（默认：项目上级目录/明日方舟终末地环带斗牌辅助工具-便携包-YYYYMMDD.zip）")
    parser.add_argument("--name", default=DEFAULT_TOP_NAME,
                        help=f"zip 内顶层文件夹名（默认 {DEFAULT_TOP_NAME}）")
    parser.add_argument("--no-runtime", action="store_true",
                        help="不打包内置 Windows 运行环境 runtime/（仅源码包；目标设备需有 Python 或联网自动下载）")
    args = parser.parse_args(argv)
    include_runtime = not args.no_runtime

    out = Path(args.out) if args.out else (
        ROOT.parent / f"明日方舟终末地环带斗牌辅助工具-便携包-{date.today():%Y%m%d}.zip")
    try:
        stats = build(out, args.name, include_runtime=include_runtime)
    except Exception as error:
        print(f"[打包失败] {error}")
        return 1
    print("打包完成：")
    print(f"  输出文件：{stats['path']}（{stats['size_mb']} MB）")
    print(f"  顶层目录：{args.name.strip('/\\')}/")
    print(f"  包含：{stats['file_entries']} 个文件、{stats['templates']} 个模板"
          + (f"、内置运行环境 {stats['runtime_entries']} 项（runtime/）" if stats["runtime_included"] else "")
          + (f"、{len(stats['empty_dirs'])} 个空目录（{'、'.join(stats['empty_dirs'])}）"
             if stats["empty_dirs"] else ""))
    print("  校验：zip 完整性 OK、关键入口齐全、无 .venv / 缓存残留、模板文件无缺失"
          + ("、内置 runtime 齐全" if stats["runtime_included"] else ""))
    if stats["runtime_included"]:
        print("  目标设备：Windows 解压后直接双击 start.bat 即可（内置 Python，无需安装、无需联网装依赖）；"
              "macOS / Linux 执行 sh start.sh（无系统 Python 时会自动下载便携 Python）。")
    else:
        print("  目标设备：未内置运行环境。Windows 需已装 Python 3.9+ 或手动运行 tools/build_runtime.py；"
              "macOS / Linux 执行 sh start.sh（无 Python 时自动下载）。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""把明日方舟终末地环带斗牌辅助工具打成可直接分发到其它设备的便携 zip（仅标准库）。

打包内容：整个 明日方舟终末地环带斗牌辅助工具 目录（启动器 + 三个工具 + 配置 + 模板 + 校准截图 + 测试/工具脚本）。
自动排除：.venv*（目标设备首次启动时自动重建）、__pycache__、*.pyc、隐藏文件、
以下划线开头的临时文件/目录、.DS_Store / Thumbs.db 等。

目标设备解压后照常运行 start.bat / sh start.sh / python 启动.py 即可：
首次启动自动创建虚拟环境并安装依赖（需联网）。

用法：
    python tools/package_portable.py
    python tools/package_portable.py --out D:/分发/明日方舟终末地环带斗牌辅助工具.zip
    python tools/package_portable.py --name 明日方舟终末地环带斗牌辅助工具 --out ./便携包.zip

退出码：0 成功；1 缺关键文件 / 打包后校验失败。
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


def _excluded_dir(name: str) -> bool:
    return (name in EXCLUDED_DIRS or name.startswith(".")
            or name.startswith("_") or name == "__pycache__")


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
        dirnames[:] = sorted(name for name in dirnames if not _excluded_dir(name))
        for name in sorted(filenames):
            if _excluded_file(name):
                continue
            files.append(current_path / name)
        rel = current_path.relative_to(root)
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


def build(out_path: Path, top_name: str = DEFAULT_TOP_NAME, root: Path = ROOT) -> dict:
    """生成 zip 并做内容校验，返回统计信息。"""
    out_path = Path(out_path).resolve()
    top_name = top_name.strip().strip("/\\") or DEFAULT_TOP_NAME
    root = Path(root).resolve()
    files, empty_dirs = collect(root)

    relative = {file.relative_to(root).as_posix() for file in files}
    missing = [name for name in REQUIRED_FILES if name not in relative]
    if missing:
        raise RuntimeError("项目缺少关键文件，打包中止：" + "、".join(missing))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    partial = out_path.with_name(out_path.name + ".partial")
    if partial.exists():
        partial.unlink()

    try:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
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

    stats = verify(out_path, top_name)
    stats.update({
        "path": str(out_path),
        "size_mb": round(out_path.stat().st_size / 1024 / 1024, 2),
        "source_files": len(files),
        "empty_dirs": [rel.as_posix() for rel in empty_dirs],
    })
    return stats


def verify(zip_path: Path, top_name: str = DEFAULT_TOP_NAME) -> dict:
    """校验 zip 完整性：可读、关键文件齐全、无虚拟环境/缓存、模板无缺失。"""
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"zip 校验失败，损坏条目：{bad}")
        names = zf.namelist()
        name_set = set(names)

        missing = [name for name in REQUIRED_FILES if f"{top_name}/{name}" not in name_set]
        if missing:
            raise RuntimeError("zip 缺少关键文件：" + "、".join(missing))

        unwanted = [name for name in names
                    if any(part == "__pycache__" or part.startswith(".venv")
                           for part in name.split("/"))
                    or name.endswith((".pyc", ".partial"))]
        if unwanted:
            raise RuntimeError("zip 含有不应分发的缓存/虚拟环境：" + "、".join(unwanted[:5]))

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
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把明日方舟终末地环带斗牌辅助工具打成可跨设备分发的便携 zip")
    parser.add_argument("--out", default=None,
                        help="输出 zip 路径（默认：项目上级目录/明日方舟终末地环带斗牌辅助工具-便携包-YYYYMMDD.zip）")
    parser.add_argument("--name", default=DEFAULT_TOP_NAME,
                        help=f"zip 内顶层文件夹名（默认 {DEFAULT_TOP_NAME}）")
    args = parser.parse_args(argv)

    out = Path(args.out) if args.out else (
        ROOT.parent / f"明日方舟终末地环带斗牌辅助工具-便携包-{date.today():%Y%m%d}.zip")
    try:
        stats = build(out, args.name)
    except Exception as error:
        print(f"[打包失败] {error}")
        return 1
    print("打包完成：")
    print(f"  输出文件：{stats['path']}（{stats['size_mb']} MB）")
    print(f"  顶层目录：{args.name.strip('/\\')}/")
    print(f"  包含：{stats['file_entries']} 个文件、{stats['templates']} 个模板"
          + (f"、{len(stats['empty_dirs'])} 个空目录（{'、'.join(stats['empty_dirs'])}）"
             if stats["empty_dirs"] else ""))
    print(f"  校验：zip 完整性 OK、关键入口齐全、无 .venv / 缓存残留、模板文件无缺失")
    print("  目标设备：解压后运行 start.bat（Windows）或 sh start.sh（macOS/Linux）；"
          "首次启动会自动创建 .venv 并安装依赖。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

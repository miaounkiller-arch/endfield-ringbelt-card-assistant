"""把明日方舟终末地环带斗牌辅助工具打成可直接分发的便携 zip（仅标准库）。

提供两种发行版：
    base      基础包：内置 Windows Python 运行时与全部运行依赖；不含 Ollama 安装脚本，离线可运行。
    oneclick  一键包：在基础包上增加“可选AI”脚本，用户双击后联网下载安装 Ollama 并拉取短点评模型。
              zip 本身不打包约 2.1 GB 的 Ollama 安装器或约 1.8 GB 的模型，因此仍保持轻量。

自动排除：.venv*、__pycache__、*.pyc、隐藏文件/目录、根目录下以下划线开头的临时文件/目录、
.DS_Store / Thumbs.db 等；runtime/ 内部包自带的下划线目录（如 numpy/_core）会保留。

runtime/ 是构建产物（.gitignore 已忽略），打包前需先执行：
    python tools/build_runtime.py

用法：
    python tools/package_portable.py                         # 同时生成基础包和一键包
    python tools/package_portable.py --edition base           # 只生成基础包
    python tools/package_portable.py --edition oneclick       # 只生成一键包
    python tools/package_portable.py --edition base --out D:/分发/base.zip
    python tools/package_portable.py --no-runtime             # 不含 runtime 的源码包

退出码：0 成功；1 缺关键文件 / 缺少 runtime / 打包后校验失败。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TOP_NAME = "明日方舟终末地环带斗牌辅助工具"
PACKAGE_VERSION = "1.2.0"
ONECLICK_DIR = "可选AI"
BASE_REQUIRED_FILES = [
    "快速开始.txt",
    "一键自检.bat",
    "打开程序目录.bat",
    "THIRD_PARTY_NOTICES.txt",
    "LICENSE",
    "可选AI说明.txt",
    "licenses/Python-LICENSE.txt",
    "licenses/NumPy-LICENSE.txt",
    "licenses/OpenCV-LICENSE.txt",
    "licenses/OpenCV-LICENSE-3RD-PARTY.txt",
    "licenses/Pillow-LICENSE.txt",
]
ONECLICK_REQUIRED_FILES = [
    f"{ONECLICK_DIR}/一键安装Ollama与短点评模型.bat",
    f"{ONECLICK_DIR}/仅安装短点评模型.bat",
    f"{ONECLICK_DIR}/使用说明.txt",
]
GENERATED_REQUIRED_FILES = ["版本与校验.txt"]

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
    "atomic_io.py",
    "local_http.py",
    "ollama_util.py",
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
] + BASE_REQUIRED_FILES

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


def collect(root: Path = ROOT, edition: str = "base") -> tuple[list[Path], list[Path]]:
    """收集要打包的文件与空目录（相对 root 下的绝对路径列表）。

    base 版排除“可选AI/”脚本目录；oneclick 版保留。
    """
    if edition not in {"base", "oneclick"}:
        raise ValueError(f"未知发行版：{edition}")
    files: list[Path] = []
    empty_dirs: list[Path] = []
    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        rel = current_path.relative_to(root)
        if edition == "base" and rel == Path("."):
            dirnames[:] = [name for name in dirnames if name != ONECLICK_DIR]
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


def sha256_file(path: Path) -> str:
    """计算文件 SHA-256。"""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit(root: Path) -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=str(root),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    except Exception:
        pass
    return "unknown"


def version_text(edition: str, root: Path = ROOT) -> str:
    """生成随包版本说明；zip 自身哈希由同名 .sha256 文件提供，避免自引用。"""
    label = {"base": "基础包", "oneclick": "一键包"}[edition]
    marker = root / "runtime" / "EMBEDDED.txt"
    runtime_lines = []
    if marker.is_file():
        runtime_lines = [
            line for line in marker.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.startswith(("Python:", "Built:", "Packages:"))
        ]
    lines = [
        f"明日方舟终末地环带斗牌辅助工具 · {label}",
        f"Package version: {PACKAGE_VERSION}",
        f"Edition: {edition}",
        f"Build date: {date.today():%Y-%m-%d}",
        f"Git commit: {_git_commit(root)}",
        "",
        "Bundled Windows runtime:",
        *(runtime_lines or ["  runtime/EMBEDDED.txt not found"]),
        "",
        "Notes:",
        "  - Base package works offline on 64-bit Windows 10/11 without system Python.",
        "  - One-click package adds optional AI scripts; Ollama/model are downloaded on demand.",
        "  - The zip SHA-256 is provided in the matching .sha256 file next to the download.",
    ]
    return "\n".join(lines) + "\n"


def _write_executable_entry(zf: zipfile.ZipFile, file: Path, arcname: str) -> None:
    """像普通写入，但把 start.sh 的 Unix 权限标成 0o755，解压后可直接 ./start.sh。"""
    info = zipfile.ZipInfo.from_file(file, arcname)
    info.external_attr = 0o100755 << 16
    info.compress_type = zipfile.ZIP_DEFLATED
    with zf.open(info, "w") as target:
        target.write(file.read_bytes())


def build(out_path: Path, top_name: str = DEFAULT_TOP_NAME, root: Path = ROOT,
          include_runtime: bool = True, edition: str = "base") -> dict:
    """生成 zip 并做内容校验，返回统计信息。"""
    out_path = Path(out_path).resolve()
    top_name = top_name.strip().strip("/\\") or DEFAULT_TOP_NAME
    root = Path(root).resolve()
    files, empty_dirs = collect(root, edition=edition)

    relative = {file.relative_to(root).as_posix() for file in files}
    required = list(REQUIRED_FILES)
    if edition == "oneclick":
        required += ONECLICK_REQUIRED_FILES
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
            zf.writestr(f"{top_name}/版本与校验.txt", version_text(edition, root))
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

    stats = verify(out_path, top_name, require_runtime=include_runtime, edition=edition)
    stats.update({
        "path": str(out_path),
        "size_mb": round(out_path.stat().st_size / 1024 / 1024, 2),
        "source_files": len(files),
        "empty_dirs": [rel.as_posix() for rel in empty_dirs],
        "runtime_included": include_runtime,
        "edition": edition,
        "top_name": top_name,
        "sha256": sha256_file(out_path),
    })
    return stats


def verify(zip_path: Path, top_name: str = DEFAULT_TOP_NAME,
           require_runtime: bool = True, edition: str = "base") -> dict:
    """校验 zip 完整性、发行版内容、runtime、模板与缓存残留。"""
    if edition not in {"base", "oneclick"}:
        raise ValueError(f"未知发行版：{edition}")
    with zipfile.ZipFile(zip_path) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise RuntimeError(f"zip 校验失败，损坏条目：{bad}")
        names = zf.namelist()
        name_set = set(names)

        required = list(REQUIRED_FILES) + GENERATED_REQUIRED_FILES
        if edition == "oneclick":
            required += ONECLICK_REQUIRED_FILES
        if require_runtime:
            required += [f"runtime/{name}" for name in RUNTIME_REQUIRED_FILES]
        missing = [name for name in required if f"{top_name}/{name}" not in name_set]
        if missing:
            raise RuntimeError("zip 缺少关键文件：" + "、".join(missing))

        oneclick_prefix = f"{top_name}/{ONECLICK_DIR}/"
        has_oneclick = any(name.startswith(oneclick_prefix) for name in names)
        if edition == "base" and has_oneclick:
            raise RuntimeError("基础包不应包含可选AI/脚本目录")
        if edition == "oneclick" and not has_oneclick:
            raise RuntimeError("一键包缺少可选AI/脚本目录")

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
            "edition": edition,
            "oneclick_scripts": has_oneclick,
        }


def _default_top_name(edition: str) -> str:
    suffix = {"base": "基础包", "oneclick": "一键包"}[edition]
    return f"{DEFAULT_TOP_NAME}-{suffix}"


def _print_stats(stats: dict) -> None:
    edition_label = {"base": "基础包", "oneclick": "一键包"}[stats["edition"]]
    print(f"{edition_label}打包完成：")
    print(f"  输出文件：{stats['path']}（{stats['size_mb']} MB）")
    print(f"  顶层目录：{stats['top_name']}/")
    print(f"  包含：{stats['file_entries']} 个文件、{stats['templates']} 个模板"
          + (f"、内置运行环境 {stats['runtime_entries']} 项（runtime/）" if stats["runtime_included"] else "")
          + (f"、{len(stats['empty_dirs'])} 个空目录（{'、'.join(stats['empty_dirs'])}）"
             if stats["empty_dirs"] else ""))
    print(f"  SHA-256：{stats['sha256']}")
    print("  校验：zip 完整性 OK、关键入口齐全、无 .venv / 缓存残留、模板文件无缺失"
          + ("、内置 runtime 齐全" if stats["runtime_included"] else ""))
    if stats["edition"] == "oneclick":
        print("  AI：包含可选AI/一键脚本；Ollama 与模型按需联网下载，不随 zip 分发。")
    elif stats["runtime_included"]:
        print("  目标设备：Windows 解压后直接双击 start.bat 即可（内置 Python，无需安装、无需联网装依赖）。")
    else:
        print("  目标设备：未内置运行环境，需目标设备已有 Python 或联网自动准备环境。")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="把明日方舟终末地环带斗牌辅助工具打成可跨设备分发的便携 zip")
    parser.add_argument("--edition", choices=("base", "oneclick", "all"), default="all",
                        help="发行版：base 基础包、oneclick 一键包、all 同时生成（默认 all）")
    parser.add_argument("--out", default=None,
                        help="输出 zip 路径（仅单发行版可用；默认输出到项目上级目录）")
    parser.add_argument("--out-dir", default=None,
                        help="批量输出目录（默认项目上级目录）")
    parser.add_argument("--name", default=None,
                        help="zip 内顶层文件夹名（仅单发行版可用；默认按发行版命名）")
    parser.add_argument("--no-runtime", action="store_true",
                        help="不打包内置 Windows 运行环境 runtime/（仅源码包；目标设备需有 Python 或联网自动下载）")
    args = parser.parse_args(argv)
    include_runtime = not args.no_runtime

    if args.edition == "all" and (args.out or args.name):
        parser.error("--edition all 不能同时使用 --out 或 --name；请改用 --out-dir 或指定单一发行版")
    if args.edition != "all" and args.out_dir:
        parser.error("--out-dir 仅用于 --edition all")

    out_dir = Path(args.out_dir).resolve() if args.out_dir else ROOT.parent
    editions = ["base", "oneclick"] if args.edition == "all" else [args.edition]
    results = []
    try:
        for edition in editions:
            top_name = args.name or _default_top_name(edition)
            out = Path(args.out).resolve() if args.out else (
                out_dir / f"{top_name}-{date.today():%Y%m%d}.zip")
            stats = build(out, top_name, include_runtime=include_runtime, edition=edition)
            sidecar = out.with_name(out.name + ".sha256")
            sidecar.write_text(f"{stats['sha256']}  {out.name}\n", encoding="utf-8")
            stats["sha256_file"] = str(sidecar)
            results.append(stats)
            _print_stats(stats)
            print()
    except Exception as error:
        print(f"[打包失败] {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

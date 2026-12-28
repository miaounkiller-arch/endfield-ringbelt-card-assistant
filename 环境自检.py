"""明日方舟终末地环带斗牌辅助工具 · 环境自检（仅标准库；可直接运行，也由启动器调用）。

用法：
    python 环境自检.py
输出每项状态：
    [ OK ] 正常
    [WARN] 可选组件缺失或提示信息，不影响基本识别
    [FAIL] 阻断项，需要先修复
退出码 0 表示没有阻断项，1 表示存在阻断项。
"""
from __future__ import annotations

import json
import os
import platform
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import bootstrap_env  # noqa: E402  （同目录的跨平台启动器，仅标准库）

EXPECTED_VISION_KEYS = ("qwen2.5vl", "qwen2.5-vl", "qwen3-vl", "llava", "minicpm-v", "moondream", "vision")
REQUIRED_PROFILE_KEYS = ("name", "reference", "hand_roi", "top_roi", "count_rois", "play_rois",
                         "landlord_badge_rois", "card_settings", "template_dir")
DEMO_FILES = ("cal1_120s.jpg", "cal2_82s.jpg", "cal3_55s.jpg", "cal4_175s.jpg", "cal5_232s.jpg")


def _item(level: str, name: str, detail: str, hint: str = "") -> dict:
    return {"level": level, "name": name, "detail": detail, "hint": hint}


def check_python() -> dict:
    version = ".".join(str(part) for part in sys.version_info[:3])
    bits = "64" if sys.maxsize > 2 ** 32 else "32"
    machine = platform.machine() or "未知架构"
    system = f"{platform.system()} {platform.release()}（{machine}，{bits} 位）"
    if sys.version_info < bootstrap_env.MIN_PYTHON:
        need = ".".join(str(part) for part in bootstrap_env.MIN_PYTHON)
        return _item("fail", "Python 版本", f"Python {version}，{system}",
                     f"需要 Python {need} 或更高版本（推荐 3.10~3.13）；请从 python.org 安装后重试。")
    return _item("ok", "Python 版本", f"Python {version}，{system}")


def check_project_env() -> dict:
    if bootstrap_env.is_embedded_runtime():
        return _item("ok", "项目虚拟环境", f"使用便携包内置 Python 运行环境（免安装，无需系统 Python）：{sys.executable}")
    if bootstrap_env.in_venv():
        return _item("ok", "项目虚拟环境", f"当前已处于虚拟环境：{sys.prefix}")
    venv_dir = bootstrap_env.pick_venv_dir()
    py = bootstrap_env.venv_python(venv_dir)
    if py.is_file():
        return _item("ok", "项目虚拟环境", f"{venv_dir.name} 可用（{py}）")
    if bootstrap_env.VENV_BASE.exists() and venv_dir != bootstrap_env.VENV_BASE:
        return _item("warn", "项目虚拟环境",
                     f"{bootstrap_env.VENV_BASE.name} 属于其它平台或创建不完整，将使用 {venv_dir.name}",
                     "运行 start.bat / sh start.sh 会自动创建当前平台的虚拟环境。")
    return _item("warn", "项目虚拟环境", f"尚未创建（首次启动会自动创建 {venv_dir.name}）",
                 "运行 start.bat / sh start.sh；或执行 python 启动.py install。")


def _project_python() -> tuple[Path | str, str]:
    """返回用于检查依赖的解释器路径与说明（内置运行时 > 项目虚拟环境）。"""
    if bootstrap_env.is_embedded_runtime():
        return Path(sys.executable), "内置 Python 运行环境"
    if bootstrap_env.in_venv():
        return Path(sys.executable), "当前虚拟环境"
    venv_dir = bootstrap_env.pick_venv_dir()
    py = bootstrap_env.venv_python(venv_dir)
    if py.is_file():
        return py, f"项目虚拟环境 {venv_dir.name}"
    return Path(sys.executable), "系统 Python（尚未创建项目虚拟环境）"


def check_dependencies() -> dict:
    python, desc = _project_python()
    ok, detail = bootstrap_env.python_has_deps(python)
    if ok:
        return _item("ok", "运行依赖", f"{detail}（{desc}）")
    reason = (detail or "无法导入").strip().splitlines()[-1][:120]
    return _item("fail", "运行依赖", f"{desc} 中缺少依赖：{reason}",
                 "运行 python 启动.py install 自动安装（首次需要联网）；"
                 "之后用 start.bat / sh start.sh 启动即可。")


def _active_profile() -> tuple[str, Path, dict | None, str]:
    """解析当前生效的游戏配置：返回 (配置名, 配置文件路径, 数据或 None, 解析错误信息)。"""
    profile_dir = ROOT / "游戏配置"
    active = "明日方舟终末地环带斗牌"
    active_file = profile_dir / "当前配置.txt"
    if active_file.is_file():
        try:
            value = active_file.read_text(encoding="utf-8").strip()
            if value:
                active = value[:-5] if value.endswith(".json") else value
        except OSError:
            pass
    env_profile = os.environ.get("DOUDIZHU_PROFILE", "").strip()
    if env_profile:
        active = env_profile[:-5] if env_profile.endswith(".json") else env_profile
    current_path = profile_dir / f"{active}.json"
    if not current_path.is_file():
        return active, current_path, None, ""
    try:
        data = json.loads(current_path.read_text(encoding="utf-8"))
    except Exception as error:
        return active, current_path, None, str(error)
    return active, current_path, data if isinstance(data, dict) else None, ""


def _active_template_dir() -> Path:
    """当前生效配置的模板目录（与识别器一致）；配置缺失/损坏时回退默认目录。"""
    _active, _path, data, _error = _active_profile()
    template_dir = (data or {}).get("template_dir") or "assets/templates"
    return (ROOT / str(template_dir)).resolve()


def check_templates() -> dict:
    directory = _active_template_dir()
    manifest_path = directory / "manifest.json"
    rel = directory.relative_to(ROOT).as_posix() if directory.is_relative_to(ROOT) else str(directory)
    if not manifest_path.is_file():
        return _item("fail", "牌面模板库", f"缺少 {rel}/manifest.json",
                     "运行 python bootstrap_templates.py（依赖 calibration/ 校准截图）重新生成模板。")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as error:
        return _item("fail", "牌面模板库", f"manifest.json 解析失败：{error}",
                     "运行 python bootstrap_templates.py 重新生成模板库。")
    if not isinstance(manifest, list) or not manifest:
        return _item("fail", "牌面模板库", "manifest.json 为空或格式异常",
                     "运行 python bootstrap_templates.py 重新生成模板库。")
    missing = sum(1 for entry in manifest
                  if isinstance(entry, dict) and not (directory / str(entry.get("file", ""))).is_file())
    kinds = sorted({str(entry.get("kind")) for entry in manifest if isinstance(entry, dict)})
    shown = "、".join(kinds[:6]) + ("…" if len(kinds) > 6 else "")
    detail = f"{len(manifest)} 个模板 / {len(kinds)} 种类型（{shown}）"
    if missing:
        return _item("warn", "牌面模板库", f"{detail}，有 {missing} 个模板文件缺失",
                     "运行 python bootstrap_templates.py 重新生成模板。")
    return _item("ok", "牌面模板库", detail)


def check_profiles() -> dict:
    profile_dir = ROOT / "游戏配置"
    if not profile_dir.is_dir():
        return _item("fail", "游戏配置", "缺少 游戏配置/ 目录",
                     "识别器会用内置默认布局兜底，但无法切换游戏；建议恢复 游戏配置/ 目录或重新创建。")
    files = sorted(profile_dir.glob("*.json"))
    if not files:
        return _item("fail", "游戏配置", "游戏配置/ 下没有 *.json 配置文件",
                     "用 游戏配置工具 新建配置，或从备份恢复 游戏配置/ 目录。")

    active, current_path, data, error = _active_profile()
    if not current_path.is_file():
        names = "、".join(path.stem for path in files[:5])
        return _item("warn", "游戏配置", f"当前生效配置“{active}”找不到（现有：{names}）",
                     "修改 游戏配置/当前配置.txt 或环境变量 DOUDIZHU_PROFILE，或用配置工具切换。")
    if data is None:
        return _item("fail", "游戏配置", f"{current_path.name} 解析失败：{error or '内容不是 JSON 对象'}",
                     "用 游戏配置工具 修正，或从备份恢复该配置文件。")
    missing_keys = [key for key in REQUIRED_PROFILE_KEYS if key not in data]
    if missing_keys:
        return _item("warn", "游戏配置",
                     f"{current_path.name} 缺少字段：{', '.join(missing_keys)}（缺项会用内置兜底值）",
                     "建议用 游戏配置工具 检查并保存一份完整配置。")
    template_dir = _active_template_dir()
    if not template_dir.is_dir():
        return _item("warn", "游戏配置",
                     f"当前配置“{active}”的模板目录不存在：{data.get('template_dir')}",
                     "用 视频校准工具 为新游戏裁模板，或用 游戏配置工具 改回正确 template_dir。")
    return _item("ok", "游戏配置",
                 f"当前生效：{active}（共 {len(files)} 个配置；模板目录 {data.get('template_dir')}）")


def check_screenshots() -> dict:
    directory = ROOT / "calibration"
    existing = sorted(path.name for path in directory.glob("*.jpg")) if directory.is_dir() else []
    demo_present = [name for name in DEMO_FILES if (directory / name).is_file()]
    if not existing:
        return _item("warn", "校准截图", "calibration/ 下没有截图",
                     "演示模式不可用（不影响截图导入与校准工具）；"
                     "运行 bootstrap_templates.py 重新生成模板时需要校准截图。")
    if len(demo_present) < len(DEMO_FILES):
        return _item("warn", "校准截图",
                     f"{len(existing)} 张截图，演示模式所需 5 张有缺失（现有 {len(demo_present)}/5）",
                     "演示模式会改用现有截图；如需完整演示请补齐 calibration/ 下的 5 张校准图。")
    return _item("ok", "校准截图", f"{len(existing)} 张（演示模式可用）")


def check_writable() -> dict:
    probe = ROOT / f".write_test_{os.getpid()}.tmp"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as error:
        return _item("fail", "项目目录写权限", f"无法写入项目目录：{error}",
                     "请将项目放到有写权限的目录，或调整目录权限（模板生成、配置保存需要写入）。")
    return _item("ok", "项目目录写权限", "可写")


def check_ports() -> list[dict]:
    items: list[dict] = []
    for label, preferred in (("牌局助手端口", bootstrap_env.DEFAULT_APP_PORT),
                             ("游戏配置工具端口", bootstrap_env.DEFAULT_CONFIG_PORT)):
        if bootstrap_env.port_available(preferred):
            items.append(_item("ok", label, f"{preferred} 可用"))
        else:
            try:
                alternative = bootstrap_env.find_free_port(preferred)
                items.append(_item("warn", label,
                                   f"{preferred} 已被占用，启动器会自动改用 {alternative}"))
            except RuntimeError as error:
                items.append(_item("warn", label, str(error)))
    return items


def check_ollama() -> dict:
    env_url = os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST")
    url = bootstrap_env.normalize_ollama_url(env_url)
    source = "（来自环境变量）" if env_url else "（默认地址）"
    try:
        with urllib.request.urlopen(f"{url}/api/tags", timeout=2) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
    except Exception as error:
        return _item("warn", "本地 AI（Ollama）", f"{url}{source} 未连接（{type(error).__name__}）",
                     "本地视觉模型是可选组件（AI 辅助预标注，不影响基本识别）。需要时安装并启动 Ollama"
                     "（https://ollama.com），再运行：ollama pull qwen2.5vl:7b（约 6GB）。")
    models = [str(entry.get("name", "")) for entry in data.get("models", [])
              if isinstance(entry, dict) and entry.get("name")]
    vision = [name for name in models if any(key in name.lower() for key in EXPECTED_VISION_KEYS)]
    if vision:
        shown = "、".join(vision[:3]) + ("…" if len(vision) > 3 else "")
        return _item("ok", "本地 AI（Ollama）",
                     f"{url}{source} 已连接；可用视觉模型：{shown}（共 {len(models)} 个模型）")
    if models:
        return _item("warn", "本地 AI（Ollama）",
                     f"{url}{source} 已连接，但未发现视觉模型（现有：{'、'.join(models[:3])}）",
                     "运行 ollama pull qwen2.5vl:7b（约 6GB）下载视觉模型后，AI 辅助功能才可用。")
    return _item("warn", "本地 AI（Ollama）", f"{url}{source} 已连接，但尚未安装任何模型",
                 "运行 ollama pull qwen2.5vl:7b（约 6GB）下载视觉模型后，AI 辅助功能才可用。")


def run_checks() -> list[dict]:
    checks = [
        check_python(),
        check_project_env(),
        check_dependencies(),
        check_templates(),
        check_profiles(),
        check_screenshots(),
        check_writable(),
    ]
    checks.extend(check_ports())
    checks.append(check_ollama())
    return checks


def main(argv: list[str] | None = None) -> int:
    bootstrap_env.setup_console()
    print("明日方舟终末地环带斗牌辅助工具 · 环境自检")
    print(f"  项目目录：{ROOT}")
    print(f"  当前解释器：{sys.executable}")
    print("-" * 72)
    checks = run_checks()
    tags = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]"}
    for item in checks:
        print(f"{tags.get(item['level'], '[????]')} {item['name']}：{item['detail']}")
        if item.get("hint") and item["level"] != "ok":
            print(f"       建议：{item['hint']}")
    ok = sum(1 for item in checks if item["level"] == "ok")
    warn = sum(1 for item in checks if item["level"] == "warn")
    fail = sum(1 for item in checks if item["level"] == "fail")
    print("-" * 72)
    print(f"结果：{ok} 项通过，{warn} 项警告，{fail} 项失败")
    if fail:
        print("存在阻断项，请按建议修复后重试。")
    elif warn:
        print("没有阻断项；警告多与可选组件（Ollama / 演示截图 / 端口占用）有关，不影响基本使用。")
    else:
        print("全部通过，可以正常使用所有工具。")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())

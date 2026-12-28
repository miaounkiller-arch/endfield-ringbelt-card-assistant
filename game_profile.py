"""游戏布局配置（profile）：把各 ROI 坐标与牌面参数从代码抽到 JSON。

换一个斗地主游戏时，改/新增 `游戏配置/<名称>.json` 即可，
无需改动识别逻辑。切换方式：

    # 1) 环境变量指定配置文件（文件名或完整路径）
    set DOUDIZHU_PROFILE=欢乐斗地主

    # 2) 或者直接改 DEFAULT_PROFILE
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from atomic_io import atomic_write_text

ROOT = Path(__file__).resolve().parent
PROFILE_DIR = ROOT / "游戏配置"
ACTIVE_FILE = PROFILE_DIR / "当前配置.txt"
DEFAULT_PROFILE = "明日方舟终末地环带斗牌.json"

# 配置缺项时的兜底（即当前默认游戏的取值）
BUILTIN = {
    "name": "明日方舟终末地环带斗牌",
    "reference": {"w": 1920, "h": 1080},
    "template_dir": "assets/templates",
    "hand_roi": [450, 685, 1500, 842],
    "top_roi": [867, 70, 1159, 195],
    "count_rois": {
        "left": [170, 626, 242, 656],
        "right": [1692, 628, 1715, 652],
        "self": [930, 858, 1045, 900],
    },
    "play_rois": {
        "left": [1080, 340, 1340, 500],
        "right": [1080, 340, 1340, 500],
        "self": [760, 500, 1360, 660],
    },
    "landlord_badge_rois": {
        "self": [876, 846, 940, 912],
        "left": [336, 584, 402, 660],
        "right": [1601, 603, 1644, 634],
    },
    "hand_zoom_crop": [430, 665, 1520, 860],
    "card_settings": {
        "hand": {"full": 55, "min_step": 20.0, "rank_kind": "rank", "rank_scale": 1.0,
                 "rank_top_offset": 8, "card_top_offset": 0, "max": 20, "joker_scale": 1.0,
                 "suit_kind": "suit", "suit_scale": 1.0, "suit_delta": 60},
        "top": {"full": 88, "min_step": 60.0, "rank_kind": "top_rank", "rank_scale": 1.0,
                "rank_top_offset": 6, "card_top_offset": 0, "max": 3, "joker_scale": 0.82,
                "suit_kind": "top_suit", "suit_scale": 1.0, "suit_delta": 50},
        "table": {"full": 30, "min_step": 24.0, "rank_kind": "table_rank", "rank_scale": 1.0,
                  "rank_top_offset": 0, "card_top_offset": 0, "max": 12, "joker_scale": 0.65,
                  "suit_kind": "table_suit", "suit_scale": 1.0, "suit_delta": 40},
    },
}


def _find_config_file(raw: str) -> Path | None:
    """按配置名/路径找到一个存在的配置文件。"""
    p = Path(raw)
    if p.is_absolute():
        return p if p.is_file() else None
    cand = PROFILE_DIR / raw
    if cand.is_file():
        return cand
    if not cand.suffix:
        cand_json = PROFILE_DIR / (raw + ".json")
        if cand_json.is_file():
            return cand_json
    return None


def active_name() -> str:
    """当前生效的配置名（不含扩展名）。优先级：环境变量 > 当前配置.txt > 默认。"""
    raw = os.environ.get("DOUDIZHU_PROFILE", "").strip()
    if raw:
        p = _find_config_file(raw)
        if p:
            return p.stem
    if ACTIVE_FILE.is_file():
        try:
            val = ACTIVE_FILE.read_text(encoding="utf-8").strip()
        except OSError:
            val = ""
        if val and _find_config_file(val):
            return Path(val).stem if val.endswith(".json") else val
    p = _find_config_file(DEFAULT_PROFILE)
    return p.stem if p else Path(DEFAULT_PROFILE).stem


def set_active(name: str) -> str:
    """把指定配置设为当前生效（写入 当前配置.txt），返回实际配置名。"""
    p = _find_config_file(name)
    if p is None:
        raise FileNotFoundError(f"未找到游戏配置：{name}")
    ACTIVE_FILE.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(ACTIVE_FILE, p.stem + "\n")
    global _cache
    _cache = None  # 配置切换后清缓存
    return p.stem


def resolve_path(name: str | None = None) -> Path | None:
    """把配置名解析成文件路径：支持文件名、完整路径、环境变量。"""
    if name:
        return _find_config_file(name)
    raw = os.environ.get("DOUDIZHU_PROFILE", "").strip()
    if raw:
        p = _find_config_file(raw)
        if p:
            return p
    return _find_config_file(active_name() + ".json")


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


_cache: dict | None = None


def current(force: bool = False) -> dict:
    """返回当前生效的游戏配置（带缓存）。缺项自动用 BUILTIN 兜底。"""
    global _cache
    if _cache is not None and not force:
        return _cache
    path = resolve_path()
    if path is None:
        _cache = dict(BUILTIN)
        return _cache
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _cache = dict(BUILTIN)
        return _cache
    _cache = _deep_merge(BUILTIN, data)
    _cache["_source"] = str(path)
    return _cache


def list_profiles() -> list[str]:
    """列出可用配置文件（不含扩展名）。"""
    if not PROFILE_DIR.is_dir():
        return []
    return sorted(p.stem for p in PROFILE_DIR.glob("*.json"))

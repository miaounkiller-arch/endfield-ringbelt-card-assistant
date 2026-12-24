"""Ollama 本地视觉模型接口：调用本地视觉模型辅助识别斗地主牌面。

用于视频校准流程——模型自动识别整帧的牌面，作为「预标注」，
人工只需补大小王等模型易漏的项。

用法：
    from AI牌面识别 import OllamaVision
    ov = OllamaVision(model="qwen2.5vl:7b")
    result = ov.analyze_frame("calibration/cal1_120s.jpg")
    print(result)  # {hand:[], top:[], counts:{}, played:{}}
"""
from __future__ import annotations

import base64
import json
import os
import re
import urllib.request
from pathlib import Path

import cv2
import numpy as np

from game_profile import current as _game_profile

DEFAULT_MODEL = "qwen2.5vl:7b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def normalize_ollama_url(raw: str | None) -> str:
    """把 OLLAMA_URL / OLLAMA_HOST 规范成 http(s)://host:port 形式（带默认值）。"""
    value = (raw or "").strip()
    if not value:
        return DEFAULT_OLLAMA_URL
    if "://" not in value:
        value = "http://" + value
    return value.rstrip("/")


OLLAMA_URL = normalize_ollama_url(os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST"))

# 手牌区（比识别器的 HAND_ROI 略放宽，含大小王竖排 JOKER 字样的完整牌面）
# 1920x1080 坐标系：x1,y1,x2,y2；从游戏配置读取（换游戏可改）。
HAND_CROP = tuple(_game_profile().get("hand_zoom_crop") or (540, 665, 1420, 860))
HAND_PROMPT = (
    "这是斗地主手牌区域的放大图，一排牌从左到右横排。\n"
    "请仔细识别每一张牌的牌点（从左到右）。\n"
    "普通牌用 3/4/5/6/7/8/9/10/J/Q/K/A/2 表示。\n"
    "特别注意：牌面上如果印着竖排的 JOKER 字样（英文单词 JOKER），\n"
    "  红色/彩色的 JOKER 是【大王】记作 BJ，黑色/白色的 JOKER 是【小王】记作 SJ。\n"
    '请只输出 JSON 数组，如 ["BJ","SJ","2","A",...]，不要多余文字。'
)

# 牌点集合（用于从模型回答里提取合法牌点，过滤噪声）
RANK_SET = {"3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A", "2", "BJ", "SJ"}


def _normalize_rank(token: str) -> str | None:
    t = token.strip().upper().rstrip("♠♥♣♦◆")
    if t in ("小王", "SJ", "小JOKER", "BLACKJOKER", "BJ-BLACK", "JOKER-BLACK"):
        return "SJ"
    if t in ("大王", "BJ", "大JOKER", "REDJOKER", "BJ-RED", "JOKER-RED"):
        return "BJ"
    # 常见数字/字母
    if t in RANK_SET:
        return t
    if t == "A":
        return "A"
    return None


def parse_model_response(text: str) -> dict:
    """从模型回答里提取结构化的牌面信息（尽量健壮）。"""
    result = {"hand": [], "top": [], "counts": {}, "played": []}

    # 尝试提取 JSON 块
    json_text = None
    m = re.search(r"```json\s*(.*?)\s*```", text, re.DOTALL)
    if m:
        json_text = m.group(1)
    else:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            json_text = m.group(0)
    if json_text:
        try:
            data = json.loads(json_text)
            _fill_from_dict(result, data)
            return result
        except (json.JSONDecodeError, ValueError):
            pass

    # 兜底：按字段名正则提取
    _fill_by_regex(result, text)
    return result


def _fill_from_dict(result: dict, data: dict) -> None:
    def get(key: str):
        return data.get(key) or data.get(key.replace("_", "")) or data.get(key.lower())

    for key in ("bottom_hand", "hand", "my_hand", "own_hand"):
        v = data.get(key)
        if v:
            result["hand"] = [r for r in (_normalize_rank(x) for x in v) if r]
            break

    for key in ("top_cards", "top", "bottom_cards", "landlord_cards", "底牌"):
        v = data.get(key)
        if v:
            result["top"] = [r for r in (_normalize_rank(x) for x in v) if r]
            break

    for key in ("table_cards", "played", "table", "出牌", "桌面牌"):
        v = data.get(key)
        if v:
            result["played"] = [r for r in (_normalize_rank(x) for x in v) if r]
            break

    for seat_key, out_key in (("opponent_left_cards", "left"), ("left_cards", "left"),
                              ("opponent_right_cards", "right"), ("right_cards", "right"),
                              ("self_cards", "self"), ("my_cards_count", "self")):
        v = data.get(seat_key)
        if v is not None and isinstance(v, int):
            result["counts"][out_key] = v


def _fill_by_regex(result: dict, text: str) -> None:
    # 手牌
    m = re.search(r"(?:手牌|我的牌|自己.{0,4}牌)[：:\s]*([3-9JQKA2jqka2\s,，、]{3,})", text)
    if m:
        result["hand"] = [r for r in (_normalize_rank(x) for x in re.split(r"[\s,，、]+", m.group(1))) if r]


class OllamaVision:
    def __init__(self, model: str = DEFAULT_MODEL, url: str | None = None, timeout: int = 300):
        self.model = model
        env_url = os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST")
        self.url = normalize_ollama_url(url or env_url or OLLAMA_URL)
        self.timeout = timeout

    def analyze_image_bytes(self, image_bytes: bytes, prompt: str | None = None) -> dict:
        """把一张图片发给本地视觉模型，返回结构化识别结果。"""
        b64 = base64.b64encode(image_bytes).decode()
        if prompt is None:
            prompt = (
                "这是一张斗地主游戏截图。请仔细识别并只输出 JSON（不要多余文字）：\n"
                "{\n"
                '  "bottom_hand": ["底部手牌，从左到右每张牌。普通牌用 3/4/5/6/7/8/9/10/J/Q/K/A/2；彩色JOKER=大王BJ，黑白JOKER=小王SJ"],\n'
                '  "top_cards": ["顶部三张底牌的牌点"],\n'
                '  "opponent_left_cards": 左侧对手剩余牌数(整数),\n'
                '  "opponent_right_cards": 右侧对手剩余牌数(整数),\n'
                '  "self_cards": 你自己剩余牌数(底部手牌旁的数字),\n'
                '  "table_cards": ["桌面中央已打出的牌点"]\n'
                "}\n"
                "注意：手牌里若有竖排 JOKER 字样的牌，红的是大王(BJ)、黑的是小王(SJ)，一定要列入 bottom_hand。"
            )
        payload = {"model": self.model, "prompt": prompt, "images": [b64], "stream": False}
        req = urllib.request.Request(
            f"{self.url}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            out = json.loads(resp.read())
        text = out.get("response", "")
        result = parse_model_response(text)
        result["_raw"] = text
        result["_duration_s"] = round(out.get("total_duration", 0) / 1e9, 1)
        return result

    def analyze_frame(self, image_path: str | Path, prompt: str | None = None) -> dict:
        """分析一张本地图片文件（整帧识别 + 手牌区放大补充大小王）。"""
        image_bytes = Path(image_path).read_bytes()
        result = self.analyze_image_bytes(image_bytes, prompt)
        # 整帧缩略图里大小王（竖排 JOKER 小字）会糊掉，
        # 再裁手牌区放大单独识别一次覆盖手牌结果。
        try:
            hand = self.analyze_hand(image_bytes)
            if hand:
                result["hand"] = hand
                result["_hand_zoom"] = True
        except Exception:
            pass
        return result

    def analyze_hand(self, image_bytes: bytes) -> list[str]:
        """裁出手牌区放大后单独发给模型，专门识别手牌（含大小王）。

        image_bytes 可为整帧 PNG/JPG 字节；返回牌点列表。
        """
        arr = np.frombuffer(image_bytes, dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return []
        h, w = img.shape[:2]
        x1, y1, x2, y2 = HAND_CROP
        # 按画面比例缩放裁剪框（兼容非 1920x1080 帧）
        sx, sy = w / 1920.0, h / 1080.0
        crop = img[int(y1 * sy):int(y2 * sy), int(x1 * sx):int(x2 * sx)]
        if crop.size == 0:
            return []
        big = cv2.resize(crop, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
        ok, enc = cv2.imencode(".jpg", big, [cv2.IMWRITE_JPEG_QUALITY, 92])
        if not ok:
            return []
        b64 = base64.b64encode(enc.tobytes()).decode()
        payload = {"model": self.model, "prompt": HAND_PROMPT, "images": [b64], "stream": False}
        req = urllib.request.Request(
            f"{self.url}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            out = json.loads(resp.read())
        text = out.get("response", "")
        return _parse_rank_array(text)


def _parse_rank_array(text: str) -> list[str]:
    """从模型回答里提取牌点数组（如 ["BJ","SJ","2",...]）。"""
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    json_text = m.group(1) if m else text
    # 尝试直接解析数组
    arr_match = re.search(r"\[[\s\S]*?\]", json_text)
    if arr_match:
        try:
            arr = json.loads(arr_match.group(0))
            if isinstance(arr, list):
                return [r for r in (_normalize_rank(x) for x in arr) if r]
        except (json.JSONDecodeError, ValueError):
            pass
    # 兜底：按逗号/空格分割提取牌点
    tokens = re.split(r"[,，\s\n]+", json_text.strip("[]\"' "))
    return [r for r in (_normalize_rank(t) for t in tokens) if r]


def list_models() -> list[str]:
    """列出本地已安装的模型。"""
    base = normalize_ollama_url(os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or OLLAMA_URL)
    req = urllib.request.Request(f"{base}/api/tags")
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read())
    return [m["name"] for m in data.get("models", [])]


if __name__ == "__main__":
    import sys
    ov = OllamaVision()
    if len(sys.argv) > 1:
        for path in sys.argv[1:]:
            r = ov.analyze_frame(path)
            print(f"=== {path} ===")
            print("手牌:", r["hand"])
            print("底牌:", r["top"])
            print("牌数:", r["counts"])
            print("出牌:", r["played"])
            print(f"(耗时 {r.get('_duration_s')}s)")
    else:
        print("用法: python AI牌面识别.py <图片路径...>")
        print("本地模型:", list_models())

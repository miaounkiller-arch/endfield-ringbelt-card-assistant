"""人工截图校准：导入实机截图 + 输入场上正确牌面 → 生成模板并纳入校准集。

流程：
  1. parse_truth() 解析用户填写的正确牌面（可带花色后缀，如 "JC 9S"）
  2. locate_regions() 复用识别器的内容区对齐与各 ROI 定位，得到真实取样框
  3. harvest_cards() 按取样框和真值标签裁出角标/花色/JOKER/数字模板，追加 manifest
  4. 截图与真值写入 calibration/，annotations.json 供 tools/evaluate.py 直接纳入评估集

模块级路径常量可在测试中替换为临时目录，避免污染真实校准数据。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import json
import re

import cv2
import numpy as np

import bootstrap_templates as bt
from atomic_io import atomic_write_bytes, atomic_write_text
from image_io import imwrite
from recognizer import (HAND_ROI, PLAY_ROIS, TEMPLATE_DIR as _PROFILE_TEMPLATE_DIR, TOP_ROI,
                        ScreenshotRecognizer, align_to_reference, count_glyphs, normalize_glyph,
                        white_card_span)
from rules import VALUE

ROOT = Path(__file__).resolve().parent
CALIBRATION = ROOT / "calibration"
# 模板目录跟随当前游戏配置（与识别器读同一个目录），不再硬编码默认游戏。
TEMPLATE_DIR = _PROFILE_TEMPLATE_DIR
ANNOTATIONS = CALIBRATION / "annotations.json"


def _manifest_path() -> Path:
    return TEMPLATE_DIR / "manifest.json"

SUIT_CHARS = {
    "♠": "S", "♥": "H", "♣": "C", "♦": "D",
    "♤": "S", "♡": "H", "♧": "C", "♢": "D",
}
JOKER_WORDS = {"大王": "BJ", "小王": "SJ", "大鬼": "BJ", "小鬼": "SJ"}
SEAT_NAMES = {"left": "左家", "right": "右家", "self": "你"}
PLAY_SEATS = ("left", "right", "self")
REGION_NAMES = {"hand": "手牌", "top": "顶部地主牌",
                "played.left": "左家出牌区", "played.right": "右家出牌区",
                "played.self": "我的出牌区"}


def parse_labels(text) -> list[str]:
    """把用户输入的牌面文字转成内部标签（rank 或 rank+S/H/C/D，王为 SJ/BJ）。

    支持 "JC 9S"、"K♠ K♥"、"10D"、"J 9"、"大王 2 A" 以及这些写法的混排；
    不写花色时只生成角标模板，不生成花色模板。
    """
    if isinstance(text, (list, tuple)):
        tokens = [str(item).strip() for item in text]
    else:
        source = str(text or "").strip().upper()
        for word, label in JOKER_WORDS.items():
            source = source.replace(word, f" {label} ")
        source = source.replace("️", "")  # 去掉 emoji 变体选择符
        for char, letter in SUIT_CHARS.items():
            source = source.replace(char, letter)
        source = re.sub(r"[，、；;|/\\]+", " ", source)
        tokens = source.split()
    labels = []
    for token in tokens:
        token = token.strip().upper()
        if not token:
            continue
        if token in ("SJ", "BJ"):
            labels.append(token)
            continue
        suit = token[-1] if token[-1] in "SHCD" else None
        rank = token[:-1] if suit else token
        if rank not in VALUE:
            raise ValueError(f"无法识别牌点「{token}」，请用 3~10/J/Q/K/A/2/小王/大王，可带 ♠♥♣♦ 或 S/H/C/D。")
        labels.append(rank + (suit or ""))
    return labels


def labels_to_ranks(labels) -> list[str]:
    out = []
    for label in labels or []:
        if label in ("SJ", "BJ"):
            out.append(label)
        else:
            out.append(label[:-1] if label[-1] in "SHCD" else label)
    return out


def as_suits(labels) -> list[str] | None:
    """只有每个标签都带花色（或是王）时才可作为花色级真值。"""
    labels = list(labels or [])
    if labels and all(label in ("SJ", "BJ") or (len(label) > 1 and label[-1] in "SHCD")
                      for label in labels):
        return labels
    return None


def parse_truth(payload: dict) -> dict:
    """解析并校验整份正确牌面，返回结构化真值。"""
    payload = payload or {}
    hand = parse_labels(payload.get("hand", ""))
    if not hand:
        raise ValueError("请填写正确的手牌牌面。")
    top = parse_labels(payload.get("top", ""))
    played = {seat: parse_labels(payload.get(f"played_{seat}", "")) for seat in PLAY_SEATS}

    counts = {}
    for seat in PLAY_SEATS:
        raw = str(payload.get(f"count_{seat}", "")).strip()
        if raw == "":
            raise ValueError(f"请填写{SEAT_NAMES[seat]}的剩余牌数。")
        try:
            value = int(raw)
        except ValueError as error:
            raise ValueError(f"{SEAT_NAMES[seat]}剩余牌数必须是数字。") from error
        if not 0 <= value <= 20:
            raise ValueError(f"{SEAT_NAMES[seat]}剩余牌数应在 0~20 之间。")
        counts[seat] = value
    if len(hand) != counts["self"]:
        raise ValueError(f"手牌 {len(hand)} 张与「我的剩余牌数」{counts['self']} 不一致，请核对后再提交。")

    landlord = str(payload.get("landlord", "unknown"))
    if landlord not in ("unknown", "self", "left", "right"):
        raise ValueError("地主身份无效。")
    stage = str(payload.get("stage", "play"))
    if stage not in ("play", "bidding", "waiting"):
        raise ValueError("行动阶段无效。")
    target_seat = str(payload.get("target_seat", "none"))
    if target_seat not in ("none", "left", "right", "unknown"):
        raise ValueError("跟牌目标无效。")
    top_hidden = bool(payload.get("top_hidden", False))
    if top_hidden and top:
        raise ValueError("顶部牌设为背面时不应再填写牌面。")
    return {
        "hand": hand, "top": top, "played": played, "counts": counts,
        "landlord": landlord, "stage": stage, "target_seat": target_seat,
        "top_hidden": top_hidden, "note": str(payload.get("note", ""))[:200],
    }


def load_annotations() -> list[dict]:
    if not ANNOTATIONS.is_file():
        return []
    data = json.loads(ANNOTATIONS.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def annotation_cases() -> list[dict]:
    """把用户标注转成 tools/evaluate.py 的 TRUTH 表条目。"""
    cases = []
    for record in load_annotations():
        hand = labels_to_ranks(record["hand"])
        top = labels_to_ranks(record["top"])
        played = {seat: labels_to_ranks(labels)
                  for seat, labels in (record.get("played") or {}).items()}
        for seat in PLAY_SEATS:
            played.setdefault(seat, [])
        cases.append({
            "name": record["name"],
            "path": record["path"],
            "hand": hand,
            "hand_suits": as_suits(record["hand"]),
            "top": None if record.get("top_hidden") else top,
            "top_suits": None if record.get("top_hidden") else as_suits(record["top"]),
            "played": played,
            "played_suits": ({seat: as_suits(labels)
                             for seat, labels in (record.get("played") or {}).items()}
                            if all(as_suits(labels) is not None
                                   for labels in (record.get("played") or {}).values())
                            else None),
            "counts": record["counts"],
            "fields": {"landlord": record["fields"]["landlord"],
                       "stage": record["fields"]["stage"],
                       "target_seat": record["fields"]["target_seat"]},
            "source": "用户导入校准" + (f"：{record['note']}" if record.get("note") else ""),
        })
    return cases


def template_count() -> int:
    manifest_path = _manifest_path()
    if not manifest_path.is_file():
        return 0
    return len(json.loads(manifest_path.read_text(encoding="utf-8")))


def locate_regions(image: np.ndarray, truth: dict, recognizer=None):
    """复用运行时的内容区对齐与 ROI 定位，得到与真实识别完全一致的取样框。"""
    recognizer = recognizer or ScreenshotRecognizer()
    normalized, alignment = align_to_reference(image)
    hand_bbox = recognizer._card_bbox(normalized, HAND_ROI, 150)
    span = white_card_span(normalized, HAND_ROI)
    if hand_bbox and span:
        hand_bbox = (span[0], hand_bbox[1], span[1] - span[0], hand_bbox[3])
    top_bbox = None
    if not truth["top_hidden"] and truth["top"]:
        top_bbox = recognizer._card_bbox(normalized, TOP_ROI, 145)
    played_bboxes = {}
    for seat in PLAY_SEATS:
        if not truth["played"][seat]:
            continue
        bbox = recognizer._card_bbox(normalized, PLAY_ROIS[seat], 145)
        if bbox and bbox[2] >= 48:
            played_bboxes[seat] = bbox
    return normalized, alignment, {"hand": hand_bbox, "top": top_bbox, "played": played_bboxes}


def _next_source(records: list[dict]) -> str:
    numbers = []
    for record in records:
        match = re.match(r"user(\d+)$", str(record.get("name", "")))
        if match:
            numbers.append(int(match.group(1)))
    return f"user{(max(numbers) + 1) if numbers else 1:04d}"


def _harvest(manifest: list, normalized, profile: str, bbox, labels, source: str) -> int:
    before = len(manifest)
    bt.harvest_cards(manifest, normalized, profile, bbox, labels, source)
    return len(manifest) - before


def import_calibration(image: np.ndarray, truth_payload: dict, *,
                       raw_bytes: bytes | None = None, recognizer=None) -> dict:
    """保存截图与真值、裁切模板、写回 manifest。返回本次校准摘要。"""
    if image is None or image.size == 0:
        raise ValueError("截图无法读取")
    truth = parse_truth(truth_payload)
    records = load_annotations()
    source = _next_source(records)
    normalized, alignment, boxes = locate_regions(image, truth, recognizer)

    CALIBRATION.mkdir(parents=True, exist_ok=True)
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = _manifest_path()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else []
    before = len(manifest)

    regions = {}
    if truth["hand"]:
        regions["hand"] = {"bbox": boxes["hand"], "labels": truth["hand"]}
        if boxes["hand"]:
            regions["hand"]["templates"] = _harvest(manifest, normalized, "hand", boxes["hand"], truth["hand"], source)
        else:
            regions["hand"]["templates"] = 0
            regions["hand"]["warning"] = "未定位到手牌区域，未生成手牌模板"
    if truth["top"] and not truth["top_hidden"]:
        regions["top"] = {"bbox": boxes["top"], "labels": truth["top"]}
        if boxes["top"]:
            regions["top"]["templates"] = _harvest(manifest, normalized, "top", boxes["top"], truth["top"], source)
        else:
            regions["top"]["templates"] = 0
            regions["top"]["warning"] = "未定位到顶部地主牌，未生成该区域模板"
    for seat in PLAY_SEATS:
        labels = truth["played"][seat]
        if not labels:
            continue
        key = f"played.{seat}"
        bbox = boxes["played"].get(seat)
        regions[key] = {"bbox": bbox, "labels": labels}
        if bbox:
            regions[key]["templates"] = _harvest(manifest, normalized, "table", bbox, labels, source)
        else:
            regions[key]["templates"] = 0
            regions[key]["warning"] = f"{SEAT_NAMES[seat]}出牌区未定位到牌面，未生成模板"

    digit_added = 0
    digit_detail = {}
    for seat, value in truth["counts"].items():
        glyphs = count_glyphs(normalized, seat)
        expected = str(value)
        digit_detail[seat] = {"expected": value, "glyphs": len(glyphs)}
        if len(glyphs) != len(expected):
            # 常见原因：数字左侧的卡片图标被当成前导数字（cal6 即如此）。
            # digit 模板库已覆盖 0~9 与多种字体，跳过不影响识别，只作说明。
            digit_detail[seat]["note"] = "数字轮廓与真值位数不一致（多为卡片图标干扰），已跳过数字模板"
            continue
        for index, (glyph, label) in enumerate(zip(glyphs, expected)):
            name = f"digit_{label}_{source}_{seat}_{index}.png"
            imwrite(str(TEMPLATE_DIR / name), normalize_glyph(glyph))
            manifest.append({"file": name, "kind": "digit", "label": label, "source": source})
            digit_added += 1
        digit_detail[seat]["templates"] = len(expected)

    suffix = ".jpg"
    if raw_bytes:
        if raw_bytes[:8] == b"\x89PNG\r\n\x1a\n":
            suffix = ".png"
        elif raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
            suffix = ".webp"
    image_path = CALIBRATION / f"{source}{suffix}"
    if raw_bytes:
        # 保存原始字节，保证评估集与模板来源像素完全一致（避免二次压缩）。
        atomic_write_bytes(image_path, raw_bytes)
    else:
        imwrite(str(image_path), image, [cv2.IMWRITE_JPEG_QUALITY, 95])

    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2))
    record = {
        "name": source, "path": f"calibration/{source}{suffix}", "source": "user",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "note": truth["note"],
        "hand": truth["hand"],
        "top": truth["top"],
        "played": truth["played"],
        "counts": truth["counts"],
        "fields": {"landlord": truth["landlord"], "stage": truth["stage"],
                   "target_seat": truth["target_seat"]},
        "top_hidden": truth["top_hidden"],
        "bboxes": {key: value["bbox"] for key, value in regions.items()},
        "alignment": {key: alignment.get(key) for key in ("method", "used_scale", "content_fraction")},
        "templates_added": len(manifest) - before,
    }
    records.append(record)
    atomic_write_text(ANNOTATIONS, json.dumps(records, ensure_ascii=False, indent=2))

    try:
        image_rel = str(image_path.relative_to(ROOT))
    except ValueError:
        image_rel = str(image_path)

    return {
        "name": source,
        "image": image_rel,
        "templates_added": len(manifest) - before,
        "digit_templates_added": digit_added,
        "total_templates": len(manifest),
        "total_annotations": len(records),
        "regions": regions,
        "digits": digit_detail,
        "alignment": record["alignment"],
        "warnings": [f"{REGION_NAMES.get(key, key)}：{value['warning']}"
                     for key, value in regions.items() if value.get("warning")],
        "notes": [f"{SEAT_NAMES[seat]}牌数：{detail['note']}"
                  for seat, detail in digit_detail.items() if detail.get("note")],
    }


def status() -> dict:
    records = load_annotations()
    return {
        "annotations": len(records),
        "templates": template_count(),
        "recent": [{"name": item["name"], "created_at": item.get("created_at", ""),
                    "templates_added": item.get("templates_added", 0),
                    "note": item.get("note", "")} for item in records[-5:]],
    }

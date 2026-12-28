"""从游戏录屏抽取已核实真值的画面，扩充牌面模板库并保存打码校准帧。

用法：
    python tools/video_calibrate.py --video "C:/path/to/game.mp4"
    python tools/video_calibrate.py --video game.mp4 --split all     # 连留出评估帧一起导出
    python tools/video_calibrate.py --dry-run                        # 只预览将要新增的模板

真值来自 calibration/video_truth.json（按秒数人工核实）；只 harvest 分组参与模板扩充，
holdout 分组仅作为留出评估画面，避免模板同源导致指标虚高。

抽帧保存前调用 image_io.anonymize_ids() 抹掉玩家 ID / UID，与既有校准图口径一致。
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402

import bootstrap_templates as bt  # noqa: E402
from atomic_io import atomic_write_text  # noqa: E402
from calibration_service import locate_regions  # noqa: E402
from image_io import anonymize_ids, imread, imwrite  # noqa: E402
from recognizer import ScreenshotRecognizer, count_glyphs, normalize_glyph  # noqa: E402

DEFAULT_VIDEO = Path(
    r"C:\Users\a1357\OneDrive\视频\NVIDIA\Arknights  Endfield"
    r"\Arknights  Endfield 2026.12.25 - 02.05.55.04.mp4")
TRUTH_FILE = ROOT / "calibration" / "video_truth.json"
MANIFEST = bt.OUT / "manifest.json"
MAX_PER_LABEL = 8  # 每个 (kind, label) 的模板上限：过多同源模板会因 best-of-N 抬高分母误判并拖慢匹配
DUP_THRESHOLD = 3.0  # 同尺寸模板平均像素差小于该值视为重复


def load_truth() -> list[dict]:
    return json.loads(TRUTH_FILE.read_text(encoding="utf-8"))


def frame_at(cap: cv2.VideoCapture, sec: float) -> np.ndarray | None:
    cap.set(cv2.CAP_PROP_POS_MSEC, float(sec) * 1000)
    ok, frame = cap.read()
    return frame if ok else None


def _similar(a: np.ndarray, b: np.ndarray) -> bool:
    if a.shape != b.shape:
        return False
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) < DUP_THRESHOLD


def _add_entry(manifest: list[dict], existing: list[np.ndarray],
               counts: Counter, name: str, path: str, kind: str, label: str,
               crop: np.ndarray) -> int:
    if crop.size == 0 or crop.shape[0] < 8 or crop.shape[1] < 8:
        return 0
    key = (kind, label)
    if counts[key] >= MAX_PER_LABEL:
        return 0
    if any(_similar(crop, prev) for prev in existing):
        return 0
    file_name = f"{kind}_{label}_{name}.png"
    out = bt.OUT / file_name
    if not imwrite(str(out), crop):
        return 0
    manifest.append({"file": file_name, "kind": kind, "label": label, "source": name})
    existing.append(crop)
    counts[key] += 1
    return 1


def build_templates(entries: list[dict], video: Path, *, dry_run: bool = False,
                    frames_only: bool = False) -> dict:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.is_file() else []
    if not dry_run and not frames_only:
        # 重跑时先清掉上次由本清单生成的模板，保证结果可复现、无残留
        all_names = {item["name"] for item in load_truth()}
        for item in list(manifest):
            if item.get("source") in all_names:
                (bt.OUT / str(item["file"])).unlink(missing_ok=True)
                manifest.remove(item)
    existing_by_key: dict[tuple[str, str], list[np.ndarray]] = {}
    counts: Counter = Counter()
    for item in manifest:
        key = (item["kind"], item["label"])
        counts[key] += 1
        if counts[key] <= MAX_PER_LABEL:
            image = imread(str(bt.OUT / item["file"]), cv2.IMREAD_GRAYSCALE)
            if image is not None:
                existing_by_key.setdefault(key, []).append(image)

    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise RuntimeError(f"无法打开视频：{video}")
    added = 0
    saved_frames = []
    detail = {}
    try:
        rec = ScreenshotRecognizer()
        for entry in entries:
            frame = frame_at(cap, entry["sec"])
            if frame is None:
                detail[entry["name"]] = "抽帧失败"
                continue
            clean = anonymize_ids(frame)
            image_path = ROOT / entry["path"]
            if not dry_run:
                imwrite(str(image_path), clean, [cv2.IMWRITE_JPEG_QUALITY, 95])
            saved_frames.append(entry["path"])

            played = {seat: (entry.get("played") or {}).get(seat, [])
                      for seat in ("left", "right", "self")}
            truth = {
                "hand": entry["hand"], "top": entry["top"],
                "top_hidden": entry.get("top_hidden", False),
                "played": played,
            }
            if frames_only:
                detail[entry["name"]] = 0
                continue
            normalized, _alignment, boxes = locate_regions(clean, truth, rec)
            before = added

            def harvest(kind: str, label: str, crop: np.ndarray) -> None:
                nonlocal added
                key = (kind, label)
                added += _add_entry(manifest, existing_by_key.setdefault(key, []),
                                    counts, entry["name"], entry["path"], kind, label, crop)

            if entry["hand"] and boxes["hand"]:
                x, y, w, h = boxes["hand"]
                step = 0 if len(entry["hand"]) == 1 else (w - 90) / (len(entry["hand"]) - 1)
                for index, label in enumerate(entry["hand"]):
                    left = round(x + index * step)
                    if label in ("SJ", "BJ"):
                        harvest("joker", label, normalized[y:y + 130, left:left + 26])
                        continue
                    rank = label[:-1] if label[-1] in "SHCD" else label
                    harvest("rank", rank, normalized[
                        y + bt.HAND_RANK_DY:y + bt.HAND_RANK_DY + bt.HAND_RANK_H, left:left + 40])
                    if label[-1] in "SHCD":
                        harvest("suit", label[-1], normalized[
                            y + bt.HAND_SUIT_DY:y + bt.HAND_SUIT_DY + bt.HAND_SUIT_H, left:left + 30])
            if not entry.get("top_hidden") and entry["top"] and boxes["top"]:
                x, y, w, h = boxes["top"]
                step = (w - 88) / (len(entry["top"]) - 1) if len(entry["top"]) > 1 else 0
                for index, label in enumerate(entry["top"]):
                    left = round(x + index * step)
                    if label in ("SJ", "BJ"):
                        harvest("joker", label, normalized[y:y + 125, left:left + 30])
                        continue
                    rank = label[:-1] if label[-1] in "SHCD" else label
                    harvest("top_rank", rank, normalized[
                        y + bt.TOP_RANK_DY:y + bt.TOP_RANK_DY + bt.TOP_RANK_H, left:left + 45])
                    if label[-1] in "SHCD":
                        harvest("top_suit", label[-1], normalized[
                            y + bt.TOP_SUIT_DY:y + bt.TOP_SUIT_DY + bt.TOP_SUIT_H, left:left + 32])
            for seat, labels in (entry.get("played") or {}).items():
                bbox = boxes["played"].get(seat)
                if not labels or not bbox:
                    continue
                x, y, w, h = bbox
                if len(labels) == 1 and w <= 115:
                    crop = normalized[y + 4:y + 47, x + 2:x + 40]
                    harvest("rank", labels[0][:-1] if labels[0][-1] in "SHCD" else labels[0], crop)
                else:
                    step = 0 if len(labels) == 1 else (w - 30) / (len(labels) - 1)
                    for index, label in enumerate(labels):
                        left = round(x + index * step)
                        rank = label[:-1] if label[-1] in "SHCD" else label
                        harvest("table_rank", rank, normalized[y:y + 32, left:left + 28])
            for seat, value in entry["counts"].items():
                glyphs = count_glyphs(normalized, seat)
                expected = str(value)
                if len(glyphs) != len(expected):
                    continue
                for index, (glyph, label) in enumerate(zip(glyphs, expected)):
                    harvest("digit", label, normalize_glyph(glyph))
            detail[entry["name"]] = added - before
    finally:
        cap.release()

    if not dry_run:
        atomic_write_text(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
    return {"added": added, "total": len(manifest), "frames": saved_frames, "detail": detail}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从录屏抽帧扩充环带斗牌模板库")
    parser.add_argument("--video", default=str(DEFAULT_VIDEO), help="游戏录屏 mp4 路径")
    parser.add_argument("--truth", default=str(TRUTH_FILE), help="带真值的抽帧清单")
    parser.add_argument("--split", choices=("harvest", "holdout", "all"), default="harvest",
                        help="处理哪个分组（默认 harvest，仅该分组贡献模板）")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    parser.add_argument("--frames-only", action="store_true", help="只导出打码校准帧，不扩充模板")
    args = parser.parse_args(argv)
    truth_path = Path(args.truth)
    entries = json.loads(truth_path.read_text(encoding="utf-8"))
    selected = [item for item in entries if args.split == "all" or item["split"] == args.split]
    result = build_templates(selected, Path(args.video), dry_run=args.dry_run,
                             frames_only=args.frames_only)
    print(f"视频抽帧：{len(result['frames'])} 帧"
          + ("（dry-run）" if args.dry_run else "")
          + ("（仅导出帧）" if args.frames_only else ""))
    for name, count in result["detail"].items():
        print(f"  {name}: +{count} 模板")
    print(f"新增模板 {result['added']} 个，模板库共 {result['total']} 个")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from pathlib import Path
import json

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from image_io import imread, imwrite

ROOT = Path(__file__).resolve().parent
CALIBRATION = ROOT / "calibration"
OUT = ROOT / "assets" / "templates"
OUT.mkdir(parents=True, exist_ok=True)

# 新画面：明日方舟主题斗地主，1920x1080 铺满。
# 归一化参考分辨率即 1920x1080，无需缩放映射。
REFERENCE_W, REFERENCE_H = 1920, 1080

# 手牌区（自己，底部）。白色牌面外接矩形实测 x574-1376 y685-842。
HAND_ROI = (574, 685, 1376, 842)
# 顶部三张底牌（地主额外亮出的牌）。每张约 88x125px，横排间距约 100px。
TOP_ROI = (867, 70, 1159, 195)

# 牌面角标结构：白底黑框，左上角竖排角标（rank 在上、花色符号在下），
# 红色花色为玫红/桃红。手牌牌高约 157px、露出宽约 55px。
# 角标取样窗口（相对牌顶部 y）：
HAND_RANK_DY, HAND_RANK_H = 8, 45    # rank 数字/字母
HAND_SUIT_DY, HAND_SUIT_H = 58, 35   # 花色符号（在 rank 正下方）
# 顶牌角标（牌高 125px，更大）
TOP_RANK_DY, TOP_RANK_H = 6, 40
TOP_SUIT_DY, TOP_SUIT_H = 50, 32


def load_frame(name):
    image = imread(str(CALIBRATION / name))
    return cv2.resize(image, (REFERENCE_W, REFERENCE_H), interpolation=cv2.INTER_AREA)


def hand_bbox(image):
    """定位手牌白色牌面的左右边界。"""
    gray = cv2.cvtColor(image[HAND_ROI[1] + 25:HAND_ROI[3], HAND_ROI[0]:HAND_ROI[2]], cv2.COLOR_BGR2GRAY)
    mask = (gray > 150).astype("uint8") * 255
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (15, 5)))
    cols = (mask > 0).mean(axis=0) > 0.5
    runs = []
    start = None
    for i, v in enumerate(cols):
        if v and start is None:
            start = i
        if not v and start is not None:
            if i - start > 30:
                runs.append((start + HAND_ROI[0], i + HAND_ROI[0]))
            start = None
    if start is not None:
        runs.append((start + HAND_ROI[0], len(cols) + HAND_ROI[0]))
    if not runs:
        return HAND_ROI
    x1, x2 = max(runs, key=lambda r: r[1] - r[0])
    return (x1, HAND_ROI[1], x2, HAND_ROI[3])


def harvest_hand(manifest, image, labels, source):
    """从手牌按真实取样位置裁切 rank/花色/joker 模板。"""
    x1, y1, x2, y2 = hand_bbox(image)
    w = x2 - x1
    count = len(labels)
    step = 0 if count == 1 else (w - 55) / (count - 1)
    for index, label in enumerate(labels):
        left = round(x1 + index * step)
        if label in ("SJ", "BJ"):
            # 大小王：竖排 JOKER 字样，取牌左侧竖条
            crop = image[y1:y1 + 130, left:left + 26]
            name = f"joker_{label}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "joker", "label": label, "source": source})
            continue
        rank = label[:-1] if label[-1] in "SHCD" else label
        suit = label[-1] if label[-1] in "SHCD" else None
        if rank not in ("SJ", "BJ"):
            crop = image[y1 + HAND_RANK_DY:y1 + HAND_RANK_DY + HAND_RANK_H, left:left + 40]
            name = f"hand_rank_{rank}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "rank", "label": rank, "source": source})
        if suit:
            crop = image[y1 + HAND_SUIT_DY:y1 + HAND_SUIT_DY + HAND_SUIT_H, left:left + 30]
            name = f"hand_suit_{suit}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "suit", "label": suit, "source": source})


def harvest_top(manifest, image, labels, source):
    """从顶部底牌（3 张横排明牌）裁切 rank/花色模板。"""
    x1, y1, x2, y2 = TOP_ROI
    card_w = 88
    step = 100
    for index, label in enumerate(labels):
        left = x1 + index * step
        if label in ("SJ", "BJ"):
            crop = image[y1:y1 + 125, left:left + 30]
            name = f"top_joker_{label}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "joker", "label": label, "source": source})
            continue
        rank = label[:-1] if label[-1] in "SHCD" else label
        suit = label[-1] if label[-1] in "SHCD" else None
        crop = image[y1 + TOP_RANK_DY:y1 + TOP_RANK_DY + TOP_RANK_H, left:left + 45]
        name = f"top_rank_{rank}_{source}_{index}.png"
        imwrite(str(OUT / name), crop)
        manifest.append({"file": name, "kind": "top_rank", "label": rank, "source": source})
        if suit:
            crop = image[y1 + TOP_SUIT_DY:y1 + TOP_SUIT_DY + TOP_SUIT_H, left:left + 32]
            name = f"top_suit_{suit}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "top_suit", "label": suit, "source": source})


def harvest_cards(manifest, image, profile, bbox, labels, source):
    """统一入口：按 profile 分发到 harvest_hand / harvest_top / harvest_table。

    兼容 calibration_service 的调用方式（旧签名）。
    """
    if profile == "hand":
        harvest_hand(manifest, image, labels, source)
    elif profile == "top":
        harvest_top(manifest, image, labels, source)
    elif profile == "table":
        harvest_table(manifest, image, bbox, labels, source)


# 出牌区（中央圆桌，对手已出的牌）真值。
# 出牌区牌面比手牌小（rank 高约 32px、露出宽约 34~47px），竖排角标同手牌。
TABLE_TRUTH = {
    "cal1_120s.jpg": ((1080, 369, 205, 88), ["A", "K", "Q", "J", "10", "9"]),
    "cal2_82s.jpg": ((819, 534, 282, 103), ["8", "7", "6", "5", "4", "3"]),
}

# 单张出牌（完整牌，宽约 90px，rank 在整牌左上角，玫红/黑色）。
SINGLE_TRUTH = {
    "cal4_175s.jpg": ((1107, 373, 90, 88), ["10"]),
    "cal5_232s.jpg": ((915, 538, 91, 101), ["6"]),
}


def harvest_table(manifest, image, bbox, labels, source):
    """从出牌区裁切 table rank/suit 模板。牌面小、竖排角标，rank 在牌顶。"""
    x, y, w, h = bbox
    count = len(labels)
    step = 0 if count == 1 else (w - 30) / (count - 1)
    for index, label in enumerate(labels):
        left = round(x + index * step)
        rank = label[:-1] if label[-1] in "SHCD" else label
        suit = label[-1] if label[-1] in "SHCD" else None
        # rank 取样：牌顶 y+0 ~ y+32，宽约 28px
        crop = image[y:y + 32, left:left + 28]
        name = f"table_rank_{rank}_{source}_{index}.png"
        imwrite(str(OUT / name), crop)
        manifest.append({"file": name, "kind": "table_rank", "label": rank, "source": source})
        if suit:
            crop = image[y + 40:y + 70, left:left + 24]
            name = f"table_suit_{suit}_{source}_{index}.png"
            imwrite(str(OUT / name), crop)
            manifest.append({"file": name, "kind": "table_suit", "label": suit, "source": source})


def harvest_single(manifest, image, bbox, labels, source):
    """从单张完整出牌裁切 rank 模板（rank 在整牌左上角，约 34x43px）。"""
    x, y, w, h = bbox
    for index, label in enumerate(labels):
        rank = label[:-1] if label[-1] in "SHCD" else label
        crop = image[y + 4:y + 47, x + 2:x + 40]
        name = f"single_rank_{rank}_{source}_{index}.png"
        imwrite(str(OUT / name), crop)
        manifest.append({"file": name, "kind": "rank", "label": rank, "source": f"single-{source}"})


def normalize_glyph(mask):
    points = cv2.findNonZero((mask > 0).astype("uint8"))
    if points is None:
        return np.zeros((32, 32), dtype=np.uint8)
    x, y, w, h = cv2.boundingRect(points)
    crop = mask[y:y + h, x:x + w]
    scale = min(24 / w, 24 / h)
    resized = cv2.resize(crop, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((32, 32), dtype=np.uint8)
    ox = (32 - resized.shape[1]) // 2
    oy = (32 - resized.shape[0]) // 2
    canvas[oy:oy + resized.shape[0], ox:ox + resized.shape[1]] = resized
    return canvas


# 数字 ROI（剩余牌数，白色粗体数字）
COUNT_ROIS = {
    "left": (203, 628, 232, 652),
    "right": (1692, 628, 1715, 652),
    "self": (998, 866, 1030, 892),
}


def count_glyphs(image, seat):
    x1, y1, x2, y2 = COUNT_ROIS[seat]
    gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    mask = (gray > 160).astype("uint8") * 255
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if 12 <= h <= 32 and 3 <= w <= 22 and y >= 1:
            boxes.append((x, y, w, h))
    if boxes:
        baseline = float(np.median([b[1] for b in boxes]))
        boxes = [b for b in boxes if abs(b[1] - baseline) <= 4]
    boxes.sort()
    return [mask[y:y + h, x:x + w] for x, y, w, h in boxes]


# 校准真值表：6 张关键帧的已知牌面。
# 手牌层叠密集，读数以「能可靠辨识的牌」为准；底牌（3 张明牌）最稳定。
TOP_TRUTH = {
    "cal1_120s.jpg": ["QH", "AS", "QC"],
    "cal4_175s.jpg": ["QH", "AS", "QC"],
}

HAND_TRUTH = {
    # 各帧手牌真值（从左到右），层叠牌按露出顺序
    "cal1_120s.jpg": ["BJ", "SJ", "2S", "AS", "KC", "QH", "QC", "JH", "JD", "10H", "9H", "8D", "6H", "5C"],
    "cal3_55s.jpg": ["2S", "AS", "KC", "QH", "QC", "JH", "JD", "10H", "9H", "8C", "8D", "7D", "6H", "6D", "5C", "5D", "4H", "3C"],
    "cal4_175s.jpg": ["BJ", "SJ", "2S", "AS", "KS", "QH", "QC", "JS", "10D", "9H", "8H", "6H"],
    "cal5_232s.jpg": ["BJ", "SJ", "2S", "QH"],
}

COUNTS_TRUTH = {
    "cal1_120s.jpg": {"left": 17, "right": 11, "self": 14},
    "cal4_175s.jpg": {"left": 17, "right": 9, "self": 12},
    "cal5_232s.jpg": {"left": 17, "right": 9, "self": 4},
}


def add_digit_templates(manifest):
    """从校准帧的牌数数字裁切 digit 模板，并用系统字体兜底。"""
    for frame, seats in COUNTS_TRUTH.items():
        image = load_frame(frame)
        for seat, value in seats.items():
            glyphs = count_glyphs(image, seat)
            if len(glyphs) != len(str(value)):
                print(f"Warning: {frame} {seat} found {len(glyphs)} glyphs for {value}")
                continue
            for index, (glyph, label) in enumerate(zip(glyphs, str(value))):
                name = f"digit_{label}_{frame[:4]}_{seat}_{index}.png"
                imwrite(str(OUT / name), normalize_glyph(glyph))
                manifest.append({"file": name, "kind": "digit", "label": label, "source": frame[:4]})

    # 系统字体兜底：白色粗体数字（Windows / macOS / Linux 常见路径均尝试）
    font_paths = [
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/arialbd.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("C:/Windows/Fonts/tahoma.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]
    for font_path in font_paths:
        if not font_path.exists():
            continue
        font = ImageFont.truetype(str(font_path), 18)
        for digit in "0123456789":
            canvas = Image.new("L", (40, 40), 0)
            draw = ImageDraw.Draw(canvas)
            draw.text((5, 2), digit, font=font, fill=255)
            name = f"digit_{digit}_font_{font_path.stem}.png"
            imwrite(str(OUT / name), normalize_glyph(np.array(canvas)))
            manifest.append({"file": name, "kind": "digit", "label": digit, "source": "font"})


def main():
    for old in OUT.glob("*.png"):
        old.unlink()
    manifest = []

    # 1. 顶牌模板（底牌 3 张明牌，最可靠）
    for frame, labels in TOP_TRUTH.items():
        harvest_top(manifest, load_frame(frame), labels, frame[:4])

    # 2. 手牌模板（残局清晰帧）
    for frame, labels in HAND_TRUTH.items():
        harvest_hand(manifest, load_frame(frame), labels, frame[:4])

    # 2.5 出牌区模板（中央对手已出的牌）
    for frame, (bbox, labels) in TABLE_TRUTH.items():
        harvest_table(manifest, load_frame(frame), bbox, labels, frame[:4])

    # 2.6 单张出牌模板（完整牌）
    for frame, (bbox, labels) in SINGLE_TRUTH.items():
        harvest_single(manifest, load_frame(frame), bbox, labels, frame[:4])

    # 3. 数字模板
    add_digit_templates(manifest)

    with (OUT / "manifest.json").open("w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
    print(f"Wrote {len(manifest)} templates to {OUT}")


if __name__ == "__main__":
    main()

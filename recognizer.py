from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import hashlib
import json

import cv2
import numpy as np

from rules import DISPLAY, classify, validate_card_set
from layout import LAYOUT as _PROFILE
from image_io import imread

# 环带斗牌固定布局（ROI 坐标、牌面参数），与 assets/templates/ 牌面模板对应。

# 校准画幅（参考分辨率），整帧铺满无黑边时直接等比缩放到该尺寸。
REFERENCE_W, REFERENCE_H = int(_PROFILE["reference"]["w"]), int(_PROFILE["reference"]["h"])

ROOT = Path(__file__).resolve().parent
# 牌面模板目录（专注环带斗牌）
TEMPLATE_DIR = ROOT / _PROFILE.get("template_dir", "assets/templates")
SUIT_DISPLAY = {"S": "♠", "H": "♥", "C": "♣", "D": "♦", "?": "?"}
SEAT_NAMES = {"self": "你", "left": "左家", "right": "右家"}

# 手牌区（自己，底部中央）。白色牌面外接矩形。
HAND_ROI = tuple(_PROFILE["hand_roi"])

# 顶部三张底牌（地主额外亮出的牌，横排）。
TOP_ROI = tuple(_PROFILE["top_roi"])

# 三家剩余牌数（白色粗体数字，需排除卡牌图标）。
COUNT_ROIS = {seat: tuple(roi) for seat, roi in _PROFILE["count_rois"].items()}

# 出牌区：出牌显示在中央圆桌，随出牌者略偏移。
PLAY_ROIS = {seat: tuple(roi) for seat, roi in _PROFILE["play_rois"].items()}

# 地主/农民标识（用于判定身份）。
LANDLORD_BADGE_ROIS = {seat: tuple(roi) for seat, roi in _PROFILE["landlord_badge_rois"].items()}

# 游戏规则固定为顺时针出牌。屏幕方位：你在底部(6点)、左家在左(9点)、右家在右(3点)。
CLOCKWISE_ORDER = ("self", "left", "right")
UPSTREAM_ORDER = ("right", "left")
CLOCKWISE_TEXT = "你 → 左家 → 右家 → 你"

# 已按牌数识别结果尝试过「该张数」后，平均置信度低于该值、或牌面不合法（同一点数超过 4 张等）
# 就回退到全量搜索，避免牌数识别偶发错误时把真正的手牌张数漏掉。
COUNT_FALLBACK_SCORE = 0.70
# 回退搜索时，某个张数达到该置信度且牌面合法就直接采用，不再继续尝试其余张数。
COUNT_FALLBACK_ACCEPT = 0.85


def infer_target_seat(played_cards: dict, passed: dict) -> tuple[str, str, float]:
    """按固定顺时针顺序推断当前需要跟大的对象。

    轮到自己时，从紧邻上家开始逆时针回溯：跳过已放弃或没有可见出牌的座位，
    第一个有牌者即当前跟牌目标（放弃不改变牌权，需继续回溯）；
    都没有牌则说明牌权回到自己，按领出处理。
    """
    active = [seat for seat in UPSTREAM_ORDER if played_cards.get(seat) and not passed.get(seat)]
    if not active:
        return "none", "左右两家均无有效出牌，按领出分析。", 0.86
    target = active[0]
    if target == "right":
        basis = "右家是你的上家，其出牌即当前需要跟大的一手。"
        confidence = 0.92
        if played_cards.get("left") and not passed.get("left"):
            basis += "左家可见出牌属于更早一手，可能是画面残留；若与实际不符请在下方校正跟牌目标。"
            confidence = 0.82
    else:
        basis = "右家（上家）未出牌或已放弃，牌权回溯到左家。"
        confidence = 0.85
    return target, basis, confidence


def _white_mask(crop: np.ndarray, threshold: int = 150) -> np.ndarray:
    """白牌面掩膜：要求 BGR 三通道同时足够亮，排除黄色按钮与灰色提示条。"""
    if crop.ndim != 3 or crop.size == 0:
        return np.zeros(crop.shape[:2], dtype=np.uint8)
    white = (crop[:, :, 0] > threshold) & (crop[:, :, 1] > threshold) & (crop[:, :, 2] > threshold)
    return white.astype("uint8") * 255


def content_bbox(image: np.ndarray) -> tuple[int, int, int, int] | None:
    """兜底：检测深色牌桌内容区边界（抵抗意外黑边/留白）。

    新画面 1920x1080 铺满，通常无需裁剪；仅在捕获到带黑边的画面时才会命中。
    """
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # 非黑（有内容）的像素投影；阈值需高于常见深色黑边（如 BGR 18,24,22 灰度约 22）
    mask = (gray > 28).astype("uint8")
    rows = mask.mean(axis=1)
    cols = mask.mean(axis=0)
    ys = np.where(rows > 0.15)[0]
    xs = np.where(cols > 0.15)[0]
    if len(xs) == 0 or len(ys) == 0:
        return None
    if (xs[-1] - xs[0]) < image.shape[1] * 0.5 or (ys[-1] - ys[0]) < image.shape[0] * 0.5:
        return None
    return int(xs[0]), int(ys[0]), int(xs[-1]), int(ys[-1])


def align_to_reference(image: np.ndarray) -> tuple[np.ndarray, dict]:
    """把任意尺寸画面等比缩放到 1920x1080 校准画幅。

    新画面本身就是 1920x1080 铺满，等比缩放即可；带黑边时先裁内容区再缩放。
    """
    height, width = image.shape[:2]
    info = {"content_bbox": None, "method": "resize", "scale_x": None, "scale_y": None,
            "content_fraction": None, "used_scale": None, "scale_disagreement": 0.0}
    box = content_bbox(image)
    if box is not None:
        x1, y1, x2, y2 = box
        frac = (x2 - x1) * (y2 - y1) / (width * height)
        # 内容区占比接近 100%（铺满）说明无需裁剪，直接整帧缩放
        if frac < 0.90:
            info["method"] = "content"
            info["content_bbox"] = box
            info["content_fraction"] = round(frac, 3)
            image = image[y1:y2, x1:x2]
            height, width = image.shape[:2]
    aligned = cv2.resize(image, (REFERENCE_W, REFERENCE_H), interpolation=cv2.INTER_AREA)
    info["used_scale"] = round(REFERENCE_W / max(1, width), 4)
    return aligned, info


def white_card_span(image: np.ndarray, roi: tuple[int, int, int, int] = (574, 685, 1376, 842)) -> tuple[int, int] | None:
    """在手牌行上定位白色牌面的左右边界。

    用角标行的白色列投影，横向闭运算连起黑色角标造成的缺口，得到真实牌面区间。
    """
    x1, y1, x2, y2 = roi
    crop = image[y1 + 25:y2, x1:x2]
    # 只认接近纯白的牌面：亮度整体升高时深色牌桌不会误扩张白牌边界
    mask = _white_mask(crop, 150)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE,
                            cv2.getStructuringElement(cv2.MORPH_RECT, (15, 5)))
    cols = (mask > 0).mean(axis=0) > 0.5
    runs = []
    start = None
    for index, value in enumerate(cols):
        if value and start is None:
            start = index
        if not value and start is not None:
            if index - start > 30:
                runs.append((start + x1, index + x1))
            start = None
    if start is not None and len(cols) - start > 30:
        runs.append((start + x1, len(cols) + x1))
    if not runs:
        return None
    return max(runs, key=lambda run: run[1] - run[0])


def no_play_banner(image: np.ndarray) -> bool:
    """检测压在手牌上的「不出 / 无牌可出」提示条。"""
    gray = cv2.cvtColor(image[745:790, 700:1250], cv2.COLOR_BGR2GRAY)
    return float(((gray > 55) & (gray < 150)).mean()) > 0.35


def chat_overlay(image: np.ndarray) -> bool:
    """检测表情 / 快捷聊天面板：大面积浅灰低饱和矩形遮挡牌桌与牌数。"""
    region = image[460:900, 650:1350].astype(np.int16)
    if region.size == 0:
        return False
    light_gray = (region.min(axis=2) > 185) & (region.max(axis=2) - region.min(axis=2) < 18)
    return float(light_gray.mean()) > 0.48


# 右下角「出牌」按钮区域（1920x1080 布局）：未选牌时为半透明黄绿底，选牌后高亮成金色。
PLAY_BUTTON_REGION = (1720, 985, 1915, 1040)
# 左下角「不出」按钮所在横带：跟牌可放弃时亮起（白字 + 手掌图标），领出时只淡显。
QUIT_BUTTON_REGION = (0, 930, 520, 1075)
UI_DIR = ROOT / "assets" / "ui"
_UI_TEMPLATE_CACHE: dict[str, np.ndarray | None] = {}


def _ui_template(name: str) -> np.ndarray | None:
    if name not in _UI_TEMPLATE_CACHE:
        path = UI_DIR / name
        _UI_TEMPLATE_CACHE[name] = imread(str(path), cv2.IMREAD_GRAYSCALE) if path.is_file() else None
    return _UI_TEMPLATE_CACHE[name]


def play_button_metrics(image: np.ndarray) -> tuple[float, float]:
    """量测右下角「出牌」按钮的暖黄占比与色相。

    「出牌」按钮偏金黄（色相约 18~32）；夺权阶段的绿色「夺权」按钮色相偏绿（约 45+），
    两者都为暖色时以色相区分，避免把夺权按钮当成出牌按钮。
    """
    x1, y1, x2, y2 = PLAY_BUTTON_REGION
    crop = image[y1:y2, x1:x2]
    if crop.size == 0:
        return 0.0, 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    hue = hsv[:, :, 0].astype(np.int16)
    mask = (hue >= 15) & (hue <= 45) & (hsv[:, :, 1] > 70) & (hsv[:, :, 2] > 55)
    fraction = float(mask.mean())
    if not mask.any():
        return fraction, 0.0
    return fraction, float(np.median(hue[mask]))


def quit_button_score(image: np.ndarray) -> float:
    """左下角「不出」按钮（亮态）与模板的相似度。"""
    template = _ui_template("buchu_button.png")
    if template is None:
        return 0.0
    x1, y1, x2, y2 = QUIT_BUTTON_REGION
    region = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    if region.shape[0] < template.shape[0] or region.shape[1] < template.shape[1]:
        return 0.0
    return float(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED).max())


def own_turn_buttons(image: np.ndarray) -> tuple[bool, str, dict]:
    """识别「轮到我行动」的可点击按钮，返回 (是否轮到我, 依据, 特征分数)。

    实机界面里轮到自己时会出现两类可点击按钮：
    - 右下角「出牌」长条：未选牌时是半透明黄绿底，选中牌后高亮成金色；
    - 左下角「不出」按钮：跟牌可放弃时亮起（白字 + 手掌图标）。
    画面中央/左上的「放弃」只是玩家放弃后的状态提示，不是按钮，不能当作轮次依据。
    """
    warm, hue = play_button_metrics(image)
    quit_score = quit_button_score(image)
    scores = {
        "play_button_warm": round(warm, 3),
        "play_button_hue": round(hue, 1),
        "quit_button": round(quit_score, 3),
    }
    if warm > 0.45 and hue < 35:
        return True, "右下角显示「出牌」按钮，当前轮到你行动。", scores
    if quit_score > 0.80:
        return True, "左下角显示「不出」按钮，当前轮到你跟牌或放弃。", scores
    return False, "未检测到「出牌 / 不出」按钮，当前非你的行动回合。", scores


def normalize_glyph(mask: np.ndarray) -> np.ndarray:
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


def count_glyphs(image: np.ndarray, seat: str) -> list[np.ndarray]:
    """裁出某座位剩余牌数区域里的数字轮廓（已剔除卡牌图标等杂散元素）。

    识别与模板生成共用这一份实现，保证「裁模板」与「跑识别」的取样口径一致。
    """
    x1, y1, x2, y2 = COUNT_ROIS[seat]
    gray = cv2.cvtColor(image[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    mask = (gray > 160).astype("uint8") * 255
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        # 新数字为白色粗体，高度约 17~27px（底部自己牌数更小约 14~18px）
        if 12 <= h <= 32 and 3 <= w <= 22 and y >= 1:
            boxes.append((x, y, w, h))
    # 数字都在同一基线上；卡牌图标/杂散元素偏下或偏上，按中位基线剔除。
    if boxes:
        baseline = float(np.median([box[1] for box in boxes]))
        boxes = [box for box in boxes if abs(box[1] - baseline) <= 4]
    if not boxes:
        return []
    # 同一牌数框里的数字字号一致；高度明显偏离中位数的通常是左侧卡牌图标（如「♠ 2」的图标）。
    median_h = float(np.median([box[3] for box in boxes]))
    boxes = [box for box in boxes if abs(box[3] - median_h) <= max(3.0, median_h * 0.25)]
    boxes.sort()
    return [mask[y:y + h, x:x + w] for x, y, w, h in boxes]


class ScreenshotRecognizer:
    def __init__(self) -> None:
        manifest_path = TEMPLATE_DIR / "manifest.json"
        try:
            with manifest_path.open(encoding="utf-8") as handle:
                manifest = json.load(handle)
        except FileNotFoundError as error:
            raise RuntimeError(
                f"找不到模板清单：{manifest_path}；请运行 python bootstrap_templates.py 重建模板库。") from error
        except (OSError, json.JSONDecodeError) as error:
            raise RuntimeError(
                f"模板清单损坏：{manifest_path}（{error}）；请运行 python bootstrap_templates.py 重建模板库。") from error
        if not isinstance(manifest, list):
            raise RuntimeError(f"模板清单格式异常：{manifest_path}；请运行 python bootstrap_templates.py 重建模板库。")
        self.templates = defaultdict(list)
        for item in manifest:
            image = imread(str(TEMPLATE_DIR / item["file"]), cv2.IMREAD_GRAYSCALE)
            if image is not None:
                self.templates[item["kind"]].append((item["label"], image))
        # 归一化数字模板（32x32）的 std 只依赖模板本身，加载时算一次即可。
        self._digit_templates = [(label, template, float(np.std(template)))
                                 for label, template in self.templates["digit"]]
        self._scaled_cache = {}
        self._region_cache: dict[str, tuple[str, dict]] = {}

    def _scaled(self, kind: str, scale: float) -> tuple[list[tuple[str, np.ndarray, float]], int, int]:
        """返回 (缩放后的模板列表, 最大宽, 最大高)；每项附带模板 std，避免每次匹配重复计算。"""
        key = (kind, round(scale, 2))
        cached = self._scaled_cache.get(key)
        if cached is None:
            scaled = []
            for label, template in self.templates[kind]:
                size = (max(3, round(template.shape[1] * scale)), max(3, round(template.shape[0] * scale)))
                resized = cv2.resize(template, size, interpolation=cv2.INTER_AREA)
                scaled.append((label, resized, float(np.std(resized))))
            max_w = max((item[1].shape[1] for item in scaled), default=0)
            max_h = max((item[1].shape[0] for item in scaled), default=0)
            cached = (scaled, max_w, max_h)
            self._scaled_cache[key] = cached
        return cached

    @staticmethod
    def _match(patch: np.ndarray, template: np.ndarray, patch_std: float, template_std: float) -> float:
        if patch.shape[0] < template.shape[0] or patch.shape[1] < template.shape[1]:
            return -1.0
        if patch_std < 2 or template_std < 2:
            return -1.0
        result = cv2.matchTemplate(patch, template, cv2.TM_CCOEFF_NORMED)
        return float(np.max(result))

    def _match_at(self, image: np.ndarray, left: int, top: int, kind: str, scale: float, pad_x: int = 5, pad_y: int = 5) -> dict:
        templates, max_w, max_h = self._scaled(kind, scale)
        if not templates:
            return {"label": "?", "confidence": 0.0, "margin": 0.0, "scores": {}}
        x = max(0, left)
        y = max(0, top)
        patch = image[y:min(image.shape[0], y + max_h + pad_y), x:min(image.shape[1], x + max_w + pad_x)]
        scores = {}
        if patch.ndim == 3:
            # 颜色忽略（除大小王），但玫红 rank 灰度化后对比度极低，
            # 需额外用「红色通道差分」提取玫红笔画，转成深色再匹配。
            gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
            gray_std = float(np.std(gray)) if gray.size else 0.0
            b, g, r = cv2.split(patch.astype(np.int16))
            red_diff = (r - g).clip(0, 255).astype("uint8")
            red_mask = cv2.threshold(red_diff, 40, 255, cv2.THRESH_BINARY)[1]
            # 黑色牌面几乎没有玫红像素：跳过红通道匹配，省掉约一半 matchTemplate 调用。
            use_red = int(np.count_nonzero(red_mask)) > 8
            if use_red:
                # 玫红笔画图：红差分强的地方是深色（取反对齐黑色模板）
                red_dark = cv2.bitwise_not(red_mask)
                red_std = float(np.std(red_dark))
            for label, template, template_std in templates:
                score = self._match(gray, template, gray_std, template_std)
                if use_red:
                    score = max(score, self._match(red_dark, template, red_std, template_std))
                scores[label] = max(scores.get(label, -1.0), score)
        else:
            patch_std = float(np.std(patch)) if patch.size else 0.0
            for label, template, template_std in templates:
                scores[label] = max(scores.get(label, -1.0),
                                    self._match(patch, template, patch_std, template_std))
        ordered = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        best_label, best_score = ordered[0]
        second = next((score for label, score in ordered[1:] if label != best_label), -1.0)
        return {"label": best_label, "confidence": best_score, "margin": best_score - second, "scores": scores}

    def _card_bbox(self, image: np.ndarray, roi: tuple[int, int, int, int], threshold: int = 150) -> tuple[int, int, int, int] | None:
        x1, y1, x2, y2 = roi
        crop = image[y1:y2, x1:x2]
        white = _white_mask(crop, threshold)
        mask = cv2.morphologyEx(white, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5)))
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes = []
        for contour in contours:
            x, y, w, h = cv2.boundingRect(contour)
            if w < 34 or h < 32 or w * h < 1200:
                continue
            # 用原始白牌占比（而非闭运算后的掩膜）判断，黄色按钮/灰色弹窗不会蒙混过关
            fill = float(np.count_nonzero(white[y:y + h, x:x + w])) / (w * h)
            if fill < 0.33:
                continue
            # 倒计时白圆环外实内空：中心带白占比远低于真实牌面，据此排除
            center = white[y + h // 4:y + 3 * h // 4, x + w // 4:x + 3 * w // 4]
            if center.size and float(np.count_nonzero(center)) / center.size < 0.45:
                continue
            boxes.append((w * h * fill, x + x1, y + y1, w, h, fill))
        if not boxes:
            return None
        _, x, y, w, h, _ = max(boxes)
        # 鼠标指针等细碎白色元素会紧贴牌面撑宽外接框；按列白占比保留最长的连续牌面段
        band = white[max(0, y - y1 + 8):min(white.shape[0], y - y1 + h - 8), max(0, x - x1):x - x1 + w]
        if band.size:
            cols = ((band > 0).mean(axis=0) > 0.25).astype("uint8").reshape(1, -1)
            # 牌与牌之间可能有 10~20px 的间隙/深色角标，先横向闭运算连成同一手牌
            cols = cv2.morphologyEx(cols, cv2.MORPH_CLOSE,
                                    cv2.getStructuringElement(cv2.MORPH_RECT, (21, 1)))[0]
            runs = []
            start = None
            for index, value in enumerate(cols):
                if value and start is None:
                    start = index
                if not value and start is not None:
                    runs.append((start, index))
                    start = None
            if start is not None:
                runs.append((start, len(cols)))
            main = max(runs, key=lambda run: run[1] - run[0]) if runs else None
            if main and main[1] - main[0] >= 34:
                nx = x + main[0]
                nw = main[1] - main[0]
                if nw < w:
                    x, w = nx, nw
        return x, y, w, h

    def _is_red(self, image: np.ndarray, left: int, top: int, width: int, height: int, threshold: int = 4) -> bool:
        patch = image[max(0, top):top + height, max(0, left):left + width]
        if patch.size == 0:
            return False
        b, g, r = cv2.split(patch.astype(np.int16))
        red = (r > 140) & (r > g * 1.38) & (r > b * 1.10)
        return int(np.count_nonzero(red)) >= threshold

    def _detect_suit(self, image: np.ndarray, left: int, card_top: int, kind: str, scale: float, delta: int) -> tuple[str, float]:
        suit_left = round(left - 1)
        suit_top = round(card_top + delta - 4)
        result = self._match_at(image, suit_left, suit_top, kind, scale, 10, 10)
        candidates = [(label, score) for label, score in result["scores"].items()]
        label, score = max(candidates, key=lambda item: item[1]) if candidates else ("?", 0.0)
        return label, score

    def _recognize_grid(
        self,
        image: np.ndarray,
        bbox: tuple[int, int, int, int],
        profile: str,
        expected_count: int | None = None,
        fixed_count: int | None = None,
    ) -> dict:
        x, y, w, h = bbox
        # 牌面参数来自环带斗牌固定布局（card_settings）。
        base = _PROFILE["card_settings"][profile]
        settings = {
            "full": base["full"], "min_step": base["min_step"],
            "rank_kind": base["rank_kind"], "rank_scale": base["rank_scale"],
            "rank_top": y + base["rank_top_offset"],
            "card_top": y + base["card_top_offset"],
            "max": base["max"], "joker_scale": base["joker_scale"],
            "suit_kind": base["suit_kind"], "suit_scale": base["suit_scale"],
            "suit_delta": base["suit_delta"],
        }
        full_width = settings["full"]
        min_step = settings["min_step"]
        rank_top = settings["rank_top"]
        card_top = settings["card_top"]
        max_count = settings["max"]
        def evaluate(counts: list[int]) -> list[tuple]:
            attempts = []
            for count in counts:
                if not count:
                    continue
                if count == 1:
                    if w > full_width * 1.30:
                        continue
                    step = 0
                else:
                    step = (w - full_width) / (count - 1)
                    if not min_step <= step <= full_width * 2.0:
                        continue
                detections = []
                for index in range(count):
                    left = round(x + index * step)
                    rank = self._match_at(image, left, rank_top - 2, settings["rank_kind"], settings["rank_scale"], 7, 6)
                    if profile == "table" and self.templates.get("table_joker"):
                        # 桌面小牌里的大小王没有标准角标，用整牌竖条模板逐个位置比对。
                        joker = self._match_at(image, left, card_top + 1, "table_joker", 1.0, 5, 5)
                        joker_label, joker_score = max(joker["scores"].items(), key=lambda item: item[1])
                        if joker_score > 0.60 and joker_score > rank["confidence"] + 0.04:
                            rank = {"label": joker_label, "confidence": joker_score,
                                    "margin": joker_score - rank["confidence"], "scores": joker["scores"]}
                    if index <= 3 and profile != "table":
                        joker_scale = settings["joker_scale"]
                        joker = self._match_at(image, left, card_top, "joker", joker_scale, 5, 5)
                        red_width = max(15, min(round(28 * joker_scale), round(step) if count > 1 else round(28 * joker_scale)))
                        red = self._is_red(image, left, card_top + 4, red_width, max(31, round(81 * joker_scale)), threshold=100)
                        joker_label = "BJ" if red else "SJ"
                        joker_score = joker["scores"].get(joker_label, -1)
                        # 近乎精确命中王模板时直接判王：宽手牌 ROI 下 rank 模板偶尔也会给王牌打出 0.95+ 的误匹配，
                        # 仅靠 +0.03 的领先阈值会压不住。
                        if joker_score > 0.28 and (joker_score > rank["confidence"] + 0.03 or joker_score >= 0.85):
                            rank = {"label": joker_label, "confidence": joker_score, "margin": joker_score - rank["confidence"], "scores": joker["scores"]}
                    detections.append({"left": left, **rank})
                mean_score = float(np.mean([item["confidence"] for item in detections]))
                count_adjustment = 0.0
                if expected_count is not None:
                    count_adjustment = 0.16 if count == expected_count else -0.035 * abs(count - expected_count)
                attempts.append((mean_score + count_adjustment, mean_score, count, step, detections))
            return attempts

        # 牌数识别已经给出张数时，先只按该张数尝试（1..20 全量搜索要慢 5 倍以上）；
        # 只有该张数下平均置信度不足、或牌面本身不合法（如某点数超过 4 张）时才回退到全量搜索。
        def acceptable(items: list[tuple]) -> bool:
            if not items:
                return False
            _, mean_score, _, _, detections = max(items, key=lambda item: item[0])
            return mean_score >= COUNT_FALLBACK_SCORE and not validate_card_set([item["label"] for item in detections])

        if fixed_count:
            attempts = evaluate([fixed_count])
        elif expected_count is not None and 1 <= expected_count <= max_count:
            attempts = evaluate([expected_count])
            if not acceptable(attempts):
                # 从期望张数向两侧由近到远尝试；某个张数置信度足够高且牌面合法就提前停止，
                # 不必把 1..max 全部算完。
                for delta in range(1, max_count):
                    nearby = [count for count in (expected_count - delta, expected_count + delta)
                              if 1 <= count <= max_count]
                    got = evaluate(nearby)
                    attempts += got
                    if any(attempt[1] >= COUNT_FALLBACK_ACCEPT
                           and not validate_card_set([item["label"] for item in attempt[4]])
                           for attempt in got):
                        break
        else:
            attempts = evaluate(list(range(1, max_count + 1)))
        if not attempts:
            return {"cards": [], "detail": [], "bbox": list(bbox), "confidence": 0.0, "count_margin": 0.0}
        attempts.sort(key=lambda item: item[0], reverse=True)
        best = attempts[0]
        second_score = attempts[1][0] if len(attempts) > 1 else -1.0
        _, mean_score, count, step, detections = best
        cards = []
        details = []
        for index, detection in enumerate(detections):
            rank = detection["label"]
            if rank in ("SJ", "BJ"):
                suit, suit_confidence = "", 1.0
                text = DISPLAY[rank]
                red = rank == "BJ"
            else:
                suit, suit_confidence = self._detect_suit(image, detection["left"], card_top, settings["suit_kind"], settings["suit_scale"], settings["suit_delta"])
                red = suit in ("H", "D")
                text = f"{rank}{SUIT_DISPLAY.get(suit, '?')}"
            confidence = float(max(0, min(1, detection["confidence"])))
            # 出牌区（table）牌面小、rank 相似度高（如 10 与 9），margin 天然极低；
            # 仅按 confidence 判定 uncertain，不因 margin 误标。
            if profile == "table":
                is_uncertain = confidence < 0.5
            else:
                is_uncertain = confidence < 0.48 or detection["margin"] < 0.045
            cards.append(rank)
            details.append({
                "rank": rank,
                "suit": suit,
                "text": text,
                "confidence": round(confidence, 3),
                "margin": round(float(detection["margin"]), 3),
                "suit_confidence": round(float(max(0, suit_confidence)), 3),
                "red": red,
                "uncertain": is_uncertain,
            })
        return {
            "cards": cards,
            "detail": details,
            "bbox": list(bbox),
            "confidence": round(mean_score, 3),
            "count_margin": round(best[0] - second_score, 3),
            "detected_count": count,
        }

    def _recognize_table(self, image: np.ndarray, bbox: tuple[int, int, int, int]) -> dict:
        """出牌区识别：先确认张数，再分别处理。

        单张完整牌（宽约 90px）与多张层叠牌（每张露出约 30~50px）尺寸不同，
        需分开：单张用 rank 模板（牌面与手牌同尺寸），多张用 table_rank 小牌模板。
        """
        x, y, w, h = bbox
        if w < 100:
            # 单张完整牌：rank 在整牌左上角（x+0, y+0 起，约 34x43px），用 rank 模板
            rank = self._match_at(image, x, y, "rank", 1.0, 8, 8)
            if rank["confidence"] < 0.5:
                # 兜底：单张牌 rank 尺寸可能偏小，试 table_rank
                rank2 = self._match_at(image, x, y, "table_rank", 1.0, 8, 8)
                if rank2["confidence"] > rank["confidence"]:
                    rank = rank2
            label = rank["label"]
            return {
                "cards": [label],
                "detail": [{
                    "rank": label, "suit": "?", "text": label,
                    "confidence": round(float(rank["confidence"]), 3),
                    "margin": round(float(rank["margin"]), 3),
                    "suit_confidence": 0.0, "red": False,
                    "uncertain": rank["confidence"] < 0.5,
                }],
                "bbox": list(bbox),
                "confidence": round(float(rank["confidence"]), 3),
                "count_margin": 0.0, "detected_count": 1,
            }
        # 多张层叠：用 table_rank 小牌模板 + 等间距 step
        return self._recognize_grid(image, bbox, "table")

    def _recognize_count(self, image: np.ndarray, seat: str) -> dict:
        glyphs = count_glyphs(image, seat)
        if not glyphs:
            return {"value": None, "confidence": 0.0, "digits": []}
        digits = []
        for glyph in glyphs:
            normalized = normalize_glyph(glyph)
            patch_std = float(np.std(normalized))
            scores = []
            for label, template, template_std in self._digit_templates:
                score = self._match(normalized, template, patch_std, template_std)
                scores.append((label, score))
            scores.sort(key=lambda item: item[1], reverse=True)
            label, score = scores[0]
            second = next((value for other, value in scores[1:] if other != label), -1.0)
            digits.append({"label": label, "confidence": score, "margin": score - second})
        # 斗地主每人剩余牌数不会超过 20。多出来的前导数字通常是牌数图标
        # （例如「♠ 2」左侧的卡片图标被读成 7）被误当数字，剔除置信度最低者。
        while digits and int("".join(item["label"] for item in digits)) > 20:
            worst = min(range(len(digits)), key=lambda index: digits[index]["confidence"])
            digits.pop(worst)
        if not digits:
            return {"value": None, "confidence": 0.0, "digits": []}
        value = int("".join(item["label"] for item in digits))
        confidence = float(np.mean([max(0, item["confidence"]) for item in digits]))
        if any(item["margin"] < 0.04 for item in digits):
            confidence *= 0.75
        return {"value": value, "confidence": round(confidence, 3), "digits": digits}

    def _recognize_landlord(self, image: np.ndarray) -> tuple[str, dict]:
        """按徽章颜色判定地主身份：绿色军衔徽章=地主，黄色锤子图标=农民。"""
        hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
        scores = {}
        for seat, (x1, y1, x2, y2) in LANDLORD_BADGE_ROIS.items():
            crop = hsv[y1:y2, x1:x2]
            # 绿色徽章（地主）
            green = (crop[:, :, 0] > 35) & (crop[:, :, 0] < 85) & (crop[:, :, 1] > 60) & (crop[:, :, 2] > 60)
            scores[seat] = int(np.count_nonzero(green))
        seat = max(scores, key=scores.get)
        return (seat if scores[seat] > 300 else "unknown"), scores

    def _recognize_stage(self, image: np.ndarray, top_hidden: bool = False,
                         landlord: str = "unknown") -> tuple[str, bool, float]:
        # 夺权阶段：顶部三张底牌仍为背面、且场上尚未出现地主徽章；底牌翻开即进入出牌阶段。
        # 右下若已亮起金黄「出牌」按钮，说明进入出牌流程（绿色「夺权」按钮色相偏绿不会命中），
        # 避免底牌被动画/浮层遮住时误锁在夺权阶段。
        warm, hue = play_button_metrics(image)
        if top_hidden and landlord == "unknown" and not (warm > 0.45 and hue < 35):
            return "bidding", True, 0.8
        own_turn, _, _ = own_turn_buttons(image)
        return "play", own_turn, 1.0

    def _recognize_pass(self, image: np.ndarray, seat: str) -> float:
        # 新画面暂无「过牌」状态模板，先返回 -1（不做过牌检测）。
        # 后续可从「不出」提示条采集 status 模板。
        return -1.0

    @staticmethod
    def _region_key(image: np.ndarray, *rois: tuple[int, int, int, int]) -> str:
        """按区域内容生成轻量指纹，用于连续帧之间复用未变化区域的识别结果。"""
        digest = hashlib.blake2b(digest_size=12)
        for x1, y1, x2, y2 in rois:
            crop = image[max(0, y1):y2, max(0, x1):x2]
            if crop.size == 0:
                digest.update(b"empty")
                continue
            small = cv2.resize(crop, (48, 24), interpolation=cv2.INTER_AREA)
            digest.update(np.ascontiguousarray(small).tobytes())
            digest.update(repr((x1, y1, x2, y2)).encode())
        return digest.hexdigest()

    def _cached(self, key: str, region_hash: str, compute):
        """同一实例连续识别时，区域内容未变则直接复用上次结果（实时监控只重算变化区域）。"""
        hit = self._region_cache.get(key)
        if hit is not None and hit[0] == region_hash:
            return hit[1]
        value = compute()
        self._region_cache[key] = (region_hash, value)
        return value

    def recognize(self, image: np.ndarray) -> dict:
        if image is None or image.size == 0:
            raise ValueError("截图无法读取")
        original_height, original_width = image.shape[:2]
        normalized, align_info = align_to_reference(image)
        uncertainties = []

        def uncertain(field: str, message: str, severity: str = "high") -> None:
            uncertainties.append({"field": field, "message": message, "severity": severity})

        if align_info["content_fraction"] is not None and align_info["content_fraction"] < 0.72:
            uncertain("image", f"捕获画面含较大非游戏区域（内容占比 {align_info['content_fraction']:.0%}），"
                               "已自动裁切对齐；如仍有偏差请调整捕获区域或画幅适配。", "medium")

        overlay_hsv = cv2.cvtColor(normalized[20:220, 800:1200], cv2.COLOR_BGR2HSV)
        overlay_green = (overlay_hsv[:, :, 0] > 35) & (overlay_hsv[:, :, 0] < 95) & (overlay_hsv[:, :, 1] > 90) & (overlay_hsv[:, :, 2] > 110)
        if float(np.mean(overlay_green)) > 0.15:
            uncertain("overlay", "检测到牌型表/帮助浮层遮挡画面，牌局信息可能不完整；本轮建议仅作保守参考，请关闭浮层后重新分析。", "high")

        chat_panel = chat_overlay(normalized)
        if chat_panel:
            uncertain("chat_overlay", "检测到表情/快捷聊天面板遮挡牌桌，本帧手牌与牌数不可靠；请关闭面板后重新分析。", "high")

        counts = {
            seat: ({"value": None, "confidence": 0.0, "digits": []} if chat_panel else
                   self._cached(f"count_{seat}", self._region_key(normalized, COUNT_ROIS[seat]),
                                lambda seat=seat: self._recognize_count(normalized, seat)))
            for seat in ("left", "right", "self")
        }
        count_values = {seat: result["value"] for seat, result in counts.items()}
        for seat, result in counts.items():
            if result["value"] is None or result["confidence"] < 0.42:
                uncertain(f"count_{seat}", f"{SEAT_NAMES[seat]}剩余牌数识别不确定（置信度 {result['confidence']:.2f}），请手动核对。")

        hand_bbox = self._card_bbox(normalized, HAND_ROI, 150)
        hand_span = white_card_span(normalized, HAND_ROI)
        # 提示条只在手牌很少时才等价于「不出」；牌型表浮层同样有灰条和黄线，
        # 但那时手牌区仍很宽、且浮层会被 overlay 检测命中，不能据此直接判过牌。
        obscured = (no_play_banner(normalized) and hand_span is not None
                    and (hand_span[1] - hand_span[0]) < 300
                    and float(np.mean(overlay_green)) <= 0.15)
        if hand_span and not hand_bbox:
            # 残局仅剩 1~3 张牌时可能被「不出」提示条连成低白占比的大块，
            # 改用白牌行的真实左右边界反推高度。
            x1, x2 = hand_span
            crop = normalized[HAND_ROI[1]:HAND_ROI[3], x1:x2]
            white = _white_mask(crop, 150)
            rows = np.where((white > 0).mean(axis=1) > 0.25)[0]
            if len(rows):
                hand_bbox = (x1, HAND_ROI[1] + int(rows[0]),
                             x2 - x1, int(rows[-1]) - int(rows[0]) + 1)
        if hand_bbox and hand_span:
            # 用白色牌面的真实左右边界替代可能被提示条撑宽的轮廓框。
            hand_bbox = (hand_span[0], hand_bbox[1], hand_span[1] - hand_span[0], hand_bbox[3])
        if obscured:
            uncertain("hand_obscured", "检测到手牌被『不出』提示条遮挡，已按剩余牌数与可见角标重新定位；请核对识别框。", "medium")
        if chat_panel:
            hand = {"cards": [], "detail": [], "confidence": 0.0}
        elif hand_bbox:
            hand = self._cached(
                "hand", self._region_key(normalized, HAND_ROI),
                lambda: self._recognize_grid(normalized, hand_bbox, "hand", count_values["self"]))
        else:
            hand = {"cards": [], "detail": [], "confidence": 0.0}
            uncertain("hand", "未定位到你的手牌区域，请手动输入手牌。")

        for index, card in enumerate(hand.get("detail", [])):
            if card["uncertain"]:
                uncertain(f"hand_{index}", f"你的手牌第 {index + 1} 张识别为 {card['text']}，置信度 {card['confidence']:.2f}，请核对。")
            if card["suit"] == "?" or (card["suit"] and card["suit_confidence"] < 0.55):
                uncertain(f"suit_{index}", f"第 {index + 1} 张牌花色不确定；花色不影响当前斗地主牌型计算。", "low")
        if hand["cards"] and count_values["self"] is not None and len(hand["cards"]) != count_values["self"]:
            uncertain("hand_count", f"识别到 {len(hand['cards'])} 张手牌，但界面显示 {count_values['self']} 张，请优先核对。")
        for error in validate_card_set(hand["cards"]):
            uncertain("hand_valid", "手牌牌数异常：" + error)

        top_crop = normalized[70:195, 867:1159]
        hsv = cv2.cvtColor(top_crop, cv2.COLOR_BGR2HSV)
        blue = (hsv[:, :, 0] > 85) & (hsv[:, :, 0] < 135) & (hsv[:, :, 1] > 65)
        top_hidden = int(np.count_nonzero(blue)) > 500
        top_bbox = None if top_hidden else self._card_bbox(normalized, TOP_ROI, 145)
        if top_hidden:
            top = {"cards": [], "detail": [], "confidence": 1.0}
        elif top_bbox:
            top = self._cached(
                "top", self._region_key(normalized, TOP_ROI),
                lambda: self._recognize_grid(normalized, top_bbox, "top", fixed_count=3))
        else:
            top = {"cards": [], "detail": [], "confidence": 0.0}
            uncertain("top", "顶部三张底牌既未识别为明牌，也未明确识别为背面。", "low")

        landlord, landlord_scores = self._recognize_landlord(normalized)
        stage, own_turn, stage_confidence = self._recognize_stage(normalized, top_hidden=top_hidden, landlord=landlord)
        turn_basis, turn_scores = (
            ("夺权阶段按手牌强度判定是否夺权。", {}) if stage == "bidding"
            else own_turn_buttons(normalized)[1:])
        if stage != "bidding" and landlord == "unknown":
            uncertain("landlord", "未识别到绿色地主图标，请选择地主身份。")

        played = {}
        pass_scores = {}
        # 出牌统一显示在中央圆桌（对手出偏右上、自己出偏左下）。
        # 只识别一次「最近一手牌」，作为需要压过的上一手；按位置归到对应 seat。
        # 夺权阶段中央是「抢夺上位 / 放弃」按钮，尚未有出牌，直接跳过以防按钮被当作牌面。
        played_bbox = (None if chat_panel or stage == "bidding" else
                       self._card_bbox(normalized, PLAY_ROIS["left"], 145)
                       or self._card_bbox(normalized, PLAY_ROIS["self"], 145))
        if played_bbox and played_bbox[2] < 48:
            played_bbox = None
        owner = None
        if played_bbox:
            owner = "right" if played_bbox[1] < 500 else "self"
            played_result = self._cached(
                "played", self._region_key(normalized, PLAY_ROIS["left"], PLAY_ROIS["self"]),
                lambda: self._recognize_table(normalized, played_bbox))
            conf = played_result.get("confidence", 0.0)
            if conf < 0.55:
                uncertain(f"played_{owner}", f"{SEAT_NAMES[owner]}出牌区识别置信度偏低（{conf:.2f}），出牌牌面仅供参考，请以画面为准。", "medium")
            else:
                for index, card in enumerate(played_result.get("detail", [])):
                    if card["uncertain"]:
                        uncertain(f"played_{owner}_{index}", f"{SEAT_NAMES[owner]}出牌区第 {index + 1} 张识别为 {card['text']}，置信度 {card['confidence']:.2f}。")
                if played_result["cards"] and not classify(played_result["cards"]):
                    uncertain(f"played_{owner}", f"{SEAT_NAMES[owner]}出牌区未组成合法牌型，可能被遮挡或顺序识别有误。")
        for seat in ("left", "right", "self"):
            if seat == owner:
                played[seat] = dict(played_result)
            else:
                played[seat] = {"cards": [], "detail": [], "confidence": 0.0}
            pass_scores[seat] = self._recognize_pass(normalized, seat) if not played[seat]["cards"] else -1.0
            played[seat]["passed"] = pass_scores[seat] > 0.40
            played[seat]["pass_confidence"] = round(pass_scores[seat], 3)

        played_cards = {seat: played[seat]["cards"] for seat in played}
        passed_map = {seat: played[seat]["passed"] for seat in played}
        target_seat, target_basis, target_confidence = "none", "", 0.0
        if stage != "bidding":
            target_seat, target_basis, target_confidence = infer_target_seat(played_cards, passed_map)
            # 顺序固定后不再因「两家都有牌」判为高风险未知；仅在存在历史残留可能时给中风险提示。
            if (played_cards.get("left") and not passed_map.get("left")
                    and played_cards.get("right") and not passed_map.get("right")):
                uncertain("target", f"左右两家都有可见出牌，已按固定顺序（{CLOCKWISE_TEXT}）以上家（右家）为准；"
                                    "若左家的牌才是当前一手，请在下方校正跟牌目标。", "medium")

        if stage == "waiting":
            uncertain("turn", "未明确检测到你的出牌按钮，建议仅作预备分析，待轮到你了再确认。", "medium")

        state = {
            "hand": hand["cards"],
            "hand_detail": hand.get("detail", []),
            "played": played_cards,
            "played_detail": {seat: played[seat].get("detail", []) for seat in played},
            "passed": passed_map,
            "top_cards": top["cards"],
            "top_detail": top.get("detail", []),
            "top_hidden": top_hidden,
            "counts": count_values,
            "count_confidence": {seat: result["confidence"] for seat, result in counts.items()},
            "landlord": landlord,
            "target_seat": target_seat,
            "target_basis": target_basis,
            "target_confidence": target_confidence,
            "seat_order": CLOCKWISE_ORDER,
            "stage": stage,
            "own_turn": own_turn,
            "no_play": obscured,
        }
        return {
            "state": state,
            "uncertainties": uncertainties,
            "diagnostics": {
                "original_size": [original_width, original_height],
                "landlord_scores": landlord_scores,
                "pass_scores": pass_scores,
                "stage_confidence": round(stage_confidence, 3),
                "turn_basis": turn_basis,
                "turn_scores": turn_scores,
                "hand_confidence": hand.get("confidence", 0),
                "hand_count_margin": hand.get("count_margin", 0),
                "hand_bbox": hand.get("bbox"),
                "hand_span": hand_span,
                "hand_obscured": obscured,
                "alignment": align_info,
            },
        }


def recognize_file(path: str | Path) -> dict:
    image = imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取截图：{path}")
    return ScreenshotRecognizer().recognize(image)


OVERLAY_ROIS = [
    ("hand", HAND_ROI, (60, 200, 255)),
    ("top", TOP_ROI, (255, 190, 60)),
    ("left-out", PLAY_ROIS["left"], (120, 255, 120)),
    ("right-out", PLAY_ROIS["right"], (120, 255, 120)),
    ("self-out", PLAY_ROIS["self"], (120, 255, 120)),
    ("cnt-L", COUNT_ROIS["left"], (255, 120, 160)),
    ("cnt-R", COUNT_ROIS["right"], (255, 120, 160)),
    ("cnt-S", COUNT_ROIS["self"], (255, 120, 160)),
    ("lord-S", LANDLORD_BADGE_ROIS["self"], (60, 255, 60)),
    ("lord-L", LANDLORD_BADGE_ROIS["left"], (60, 255, 60)),
    ("lord-R", LANDLORD_BADGE_ROIS["right"], (60, 255, 60)),
]


def render_overlay(frame: np.ndarray, result: dict) -> bytes:
    """生成带 ROI 框与识别结果的核对图，用于直观判断『框偏了』还是『牌认错了』。"""
    normalized, info = align_to_reference(frame)
    canvas = normalized.copy()

    def text(value: str, x: int, y: int, color: tuple[int, int, int], size: float = 0.6) -> None:
        cv2.putText(canvas, value[:72], (max(0, x), max(18, min(REFERENCE_H - 14, y))),
                    cv2.FONT_HERSHEY_SIMPLEX, size, color, 2, cv2.LINE_AA)

    for _label, (x1, y1, x2, y2), color in OVERLAY_ROIS:
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)

    # 细框标出实际取样用的白色牌面区间，用于区分「搜索框偏了」和「牌面认错了」。
    span = result.get("diagnostics", {}).get("hand_span")
    if span:
        cv2.rectangle(canvas, (span[0], HAND_ROI[1] + 25), (span[1], HAND_ROI[1] + 55), (200, 255, 255), 1)

    state = result.get("state", {})
    played = state.get("played") or {}
    passed = state.get("passed") or {}
    counts = state.get("counts") or {}
    text("hand: " + (" ".join(state.get("hand") or []) or "-"), HAND_ROI[0], HAND_ROI[1] - 8, (60, 200, 255))
    top = " ".join(state.get("top_cards") or []) or ("hidden" if state.get("top_hidden") else "?")
    text("top: " + top, TOP_ROI[0], TOP_ROI[1] - 8, (255, 190, 60))
    for seat, roi in (("left", PLAY_ROIS["left"]), ("right", PLAY_ROIS["right"]), ("self", PLAY_ROIS["self"])):
        value = " ".join(played.get(seat) or []) or ("PASS" if passed.get(seat) else "-")
        text(f"{seat}: {value}", roi[0] + 3, roi[1] - 6, (120, 255, 120), 0.5)
    cv2.rectangle(canvas, (0, REFERENCE_H - 50), (REFERENCE_W, REFERENCE_H), (12, 16, 14), -1)
    text(f"counts L/R/S: {counts.get('left')}/{counts.get('right')}/{counts.get('self')}",
         20, REFERENCE_H - 34, (255, 120, 160))
    text(f"landlord: {state.get('landlord')}", 400, REFERENCE_H - 34, (60, 255, 60))
    alignment = result.get("diagnostics", {}).get("alignment") or info
    diag = result.get("diagnostics", {})
    span = diag.get("hand_span")
    text(f"align={alignment.get('method')} scale={alignment.get('used_scale')} "
         f"handspan={span[0]}-{span[1] if span else '?'} "
         f"noplay={'Y' if diag.get('hand_obscured') else 'N'}",
         20, REFERENCE_H - 12, (230, 230, 230), 0.45)
    ok, encoded = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return encoded.tobytes() if ok else b""

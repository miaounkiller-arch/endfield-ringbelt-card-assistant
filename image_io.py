"""跨平台图片文件读写：绕开 cv2.imread / cv2.imwrite 在非 ASCII 路径上的失败。

Windows 下 OpenCV 自带的 imread/imwrite 使用窄字符路径打开文件，项目放在中文目录
（或系统用户名为中文）时会读不到模板/截图。这里统一走 Python 的文件 API
（Unicode 安全），再用 cv2.imdecode / cv2.imencode 编解码，行为与 cv2.imread / imwrite 一致。
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

# 校准/演示截图中的玩家 ID 区域（1920x1080 帧坐标：左家名字、右家名字、左下 UID）
# 注意：高度避开牌数 ROI（左家 count_roi y>=626、右家 y>=628），避免影响演示识别
ID_REGIONS = [(146, 584, 140, 40), (1650, 576, 200, 50), (90, 1026, 190, 40)]
MOSAIC_BLOCK = 7


def imread(path, flags: int = cv2.IMREAD_COLOR) -> np.ndarray | None:
    """等价于 cv2.imread(path, flags)，支持任意（含中文）路径；读取或解码失败返回 None。"""
    try:
        raw = Path(path).read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    try:
        return cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), flags)
    except cv2.error:
        return None


def imwrite(path, image: np.ndarray, params=None) -> bool:
    """等价于 cv2.imwrite(path, image, params)，支持任意（含中文）路径。"""
    path = Path(path)
    suffix = path.suffix or ".png"
    try:
        ok, encoded = cv2.imencode(suffix, image, list(params) if params else [])
    except cv2.error:
        return False
    if not ok:
        return False
    try:
        path.write_bytes(encoded.tobytes())
    except OSError:
        return False
    return True


def anonymize_ids(image: np.ndarray, regions=None) -> np.ndarray:
    """对帧内玩家 ID 做模糊 + 像素化 + 遮挡，返回新画面（不改动原文件）。

    用于演示模式与说明配图；按 1920x1080 参考坐标等比缩放，兼容其它分辨率。
    """
    out = image.copy()
    height, width = out.shape[:2]
    sx, sy = width / 1920.0, height / 1080.0
    for x, y, rw, rh in (ID_REGIONS if regions is None else regions):
        x1, y1 = max(0, int(round(x * sx))), max(0, int(round(y * sy)))
        x2, y2 = min(width, int(round((x + rw) * sx))), min(height, int(round((y + rh) * sy)))
        roi = out[y1:y2, x1:x2]
        if roi.size == 0:
            continue
        blurred = cv2.GaussianBlur(roi, (0, 0), 3)
        small = cv2.resize(
            blurred,
            (max(2, roi.shape[1] // MOSAIC_BLOCK), max(2, roi.shape[0] // MOSAIC_BLOCK)),
            interpolation=cv2.INTER_AREA,
        )
        pixelated = cv2.resize(small, (roi.shape[1], roi.shape[0]), interpolation=cv2.INTER_NEAREST)
        out[y1:y2, x1:x2] = cv2.addWeighted(
            pixelated, 0.6, np.full_like(pixelated, (20, 20, 20)), 0.4, 0
        )
    return out

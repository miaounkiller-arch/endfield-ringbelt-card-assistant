"""跨平台图片文件读写：绕开 cv2.imread / cv2.imwrite 在非 ASCII 路径上的失败。

Windows 下 OpenCV 自带的 imread/imwrite 使用窄字符路径打开文件，项目放在中文目录
（或系统用户名为中文）时会读不到模板/截图。这里统一走 Python 的文件 API
（Unicode 安全），再用 cv2.imdecode / cv2.imencode 编解码，行为与 cv2.imread / imwrite 一致。
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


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

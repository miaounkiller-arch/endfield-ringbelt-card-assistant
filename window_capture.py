"""Windows 窗口枚举与实时画面捕获（纯 ctypes，无额外依赖）。

画面只在内存中流转：捕获 -> 识别 -> 结果。不会向游戏窗口发送任何输入。
"""
from __future__ import annotations

import ctypes
import sys
try:
    from ctypes import wintypes
except Exception:  # 非 Windows 平台可能缺少 wintypes，不影响降级使用
    wintypes = None
from pathlib import Path

import cv2
import numpy as np
from game_profile import current as _game_profile
from image_io import anonymize_ids, imread

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "samples"

DEMO_HWND = -1
# 居中裁切的目标画幅跟随当前游戏配置的参考分辨率（默认 1920x1080 = 16:9），
# 否则 16:9 画面会被多裁掉左右两侧再拉伸，模板位置整体偏移。
_REFERENCE = _game_profile().get("reference") or {}
TARGET_RATIO = float(_REFERENCE.get("w") or 1920) / float(_REFERENCE.get("h") or 1080)

# 实时窗口捕获依赖 Win32 API，仅 Windows 可用；其它系统下保留「演示模式」。
IS_WINDOWS = sys.platform == "win32"
PLATFORM_MESSAGE = (
    "实时窗口捕获仅支持 Windows；当前系统请在实时监控中选择「演示模式」，"
    "或改用「截图导入」与「视频校准工具」。"
)

if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    try:  # 让坐标与像素按真实分辨率计算，避开系统 DPI 缩放造成的偏移
        ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    HDC = wintypes.HANDLE
    HBITMAP = wintypes.HANDLE
    HGDIOBJ = wintypes.HANDLE
    SRCCOPY = 0x00CC0020
    PW_RENDERFULLCONTENT = 0x00000002
    DWMWA_CLOAKED = 14
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]


    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


    user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetClientRect.restype = wintypes.BOOL
    user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(POINT)]
    user32.ClientToScreen.restype = wintypes.BOOL
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = HDC
    user32.GetWindowDC.argtypes = [wintypes.HWND]
    user32.GetWindowDC.restype = HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.PrintWindow.argtypes = [wintypes.HWND, HDC, wintypes.UINT]
    user32.PrintWindow.restype = wintypes.BOOL

    gdi32.CreateCompatibleDC.argtypes = [HDC]
    gdi32.CreateCompatibleDC.restype = HDC
    gdi32.CreateCompatibleBitmap.argtypes = [HDC, ctypes.c_int, ctypes.c_int]
    gdi32.CreateCompatibleBitmap.restype = HBITMAP
    gdi32.SelectObject.argtypes = [HDC, HGDIOBJ]
    gdi32.SelectObject.restype = HGDIOBJ
    gdi32.BitBlt.argtypes = [HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                             HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.BitBlt.restype = wintypes.BOOL
    gdi32.GetDIBits.argtypes = [HDC, HBITMAP, wintypes.UINT, wintypes.UINT,
                                ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wintypes.UINT]
    gdi32.GetDIBits.restype = ctypes.c_int
    gdi32.DeleteObject.argtypes = [HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL

    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        dwmapi.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                                 ctypes.c_void_p, wintypes.DWORD]
    except Exception:
        dwmapi = None
else:
    # 非 Windows：不加载任何 Win32 库；窗口相关接口返回空结果或明确提示。
    user32 = None
    gdi32 = None
    dwmapi = None


def _window_text(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _class_name(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def _is_cloaked(hwnd: int) -> bool:
    if dwmapi is None:
        return False
    value = wintypes.DWORD(0)
    result = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED,
                                          ctypes.byref(value), ctypes.sizeof(value))
    return result == 0 and value.value != 0


def _rect(hwnd: int, area: str) -> tuple[int, int, int, int]:
    """返回屏幕坐标 (x, y, w, h)。client 只取客户区，排除标题栏和边框。"""
    box = RECT()
    if area == "client":
        if not user32.GetClientRect(hwnd, ctypes.byref(box)):
            raise ValueError("无法读取窗口客户区。")
        point = POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(point))
        x, y = point.x, point.y
        w, h = box.right - box.left, box.bottom - box.top
    else:
        if not user32.GetWindowRect(hwnd, ctypes.byref(box)):
            raise ValueError("无法读取窗口位置。")
        x, y = box.left, box.top
        w, h = box.right - box.left, box.bottom - box.top
    if w < 200 or h < 150:
        raise ValueError("窗口已最小化、尺寸过小或不可见。")
    return x, y, w, h


def list_windows() -> list[dict]:
    """列出可见且有标题的顶层窗口，供用户选择游戏窗口。"""
    if not IS_WINDOWS:
        return []
    found: list[dict] = []

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd) or _is_cloaked(hwnd):
            return True
        title = _window_text(hwnd)
        if not title.strip():
            return True
        try:
            _, _, w, h = _rect(hwnd, "window")
            cx, cy, cw, ch = _rect(hwnd, "client")
        except ValueError:
            return True
        if cw < 300 or ch < 200:
            return True
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        found.append({
            "hwnd": int(hwnd),
            "title": title,
            "class_name": _class_name(hwnd),
            "pid": int(pid.value),
            "window_rect": [w, h],
            "client_rect": [cw, ch],
            "origin": [cx, cy],
        })
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return sorted(found, key=lambda item: item["title"].lower())


def window_exists(hwnd: int) -> bool:
    if not IS_WINDOWS:
        return False
    return bool(user32.IsWindow(hwnd))


def window_title(hwnd: int) -> str:
    if not IS_WINDOWS:
        return ""
    return _window_text(hwnd) if window_exists(hwnd) else ""


def _bmp_to_bgr(mem_dc: int, bitmap: int, width: int, height: int) -> np.ndarray:
    info = BITMAPINFO()
    info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    info.bmiHeader.biWidth = width
    info.bmiHeader.biHeight = -height  # 负值 = 自上而下，避免图像上下颠倒
    info.bmiHeader.biPlanes = 1
    info.bmiHeader.biBitCount = 32
    info.bmiHeader.biCompression = 0
    buffer = ctypes.create_string_buffer(width * height * 4)
    copied = gdi32.GetDIBits(mem_dc, bitmap, 0, height,
                             ctypes.cast(buffer, ctypes.c_void_p),
                             ctypes.byref(info), 0)
    if copied != height:
        raise ValueError("读取窗口位图失败。")
    bgra = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
    return cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)


def _capture_print(hwnd: int, w: int, h: int) -> np.ndarray:
    """PrintWindow：窗口被其它窗口遮挡时仍可捕获（部分 DirectX 游戏不支持）。

    渲染原点为窗口左上角、尺寸为整个窗口；客户区裁剪由 capture() 完成。
    """
    src_dc = user32.GetWindowDC(hwnd)
    if not src_dc:
        raise ValueError("无法获取窗口设备上下文。")
    mem_dc = gdi32.CreateCompatibleDC(src_dc)
    bitmap = gdi32.CreateCompatibleBitmap(src_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not user32.PrintWindow(hwnd, mem_dc, PW_RENDERFULLCONTENT):
            raise ValueError("PrintWindow 捕获失败。")
        return _bmp_to_bgr(mem_dc, bitmap, w, h)
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(hwnd, src_dc)


def _capture_screen(x: int, y: int, w: int, h: int) -> np.ndarray:
    """屏幕区域回退：适用于不支持 PrintWindow 的 DX/OpenGL 渲染窗口，要求窗口在前台且未被遮挡。"""
    src_dc = user32.GetDC(0)
    if not src_dc:
        raise ValueError("无法获取屏幕设备上下文。")
    mem_dc = gdi32.CreateCompatibleDC(src_dc)
    bitmap = gdi32.CreateCompatibleBitmap(src_dc, w, h)
    old = gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not gdi32.BitBlt(mem_dc, 0, 0, w, h, src_dc, x, y, SRCCOPY):
            raise ValueError("屏幕区域捕获失败。")
        return _bmp_to_bgr(mem_dc, bitmap, w, h)
    finally:
        gdi32.SelectObject(mem_dc, old)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, src_dc)


def _usable(image: np.ndarray) -> bool:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    return float(np.std(gray)) > 6 and float(np.mean(gray)) > 8


def fit_frame(image: np.ndarray, fit: str) -> np.ndarray:
    """把捕获画面适配到参考画幅；crop 会居中裁切，stretch 由识别器等比拉伸。"""
    if fit != "crop":
        return image
    height, width = image.shape[:2]
    ratio = width / height
    if abs(ratio - TARGET_RATIO) < 0.01:
        return image
    if ratio > TARGET_RATIO:
        new_w = round(height * TARGET_RATIO)
        left = (width - new_w) // 2
        return image[:, left:left + new_w]
    new_h = round(width / TARGET_RATIO)
    top = (height - new_h) // 2
    return image[top:top + new_h, :]


def capture(hwnd: int, mode: str = "auto", area: str = "client",
            fit: str = "stretch") -> tuple[np.ndarray, str]:
    """返回 (BGR 画面, 实际使用的捕获方式)。失败时抛出 ValueError。"""
    if not IS_WINDOWS:
        raise ValueError(PLATFORM_MESSAGE)
    if not window_exists(hwnd):
        raise ValueError("目标窗口已关闭，请重新选择游戏窗口。")
    if user32.IsIconic(hwnd):
        raise ValueError("目标窗口已最小化，请恢复窗口后继续。")
    x, y, w, h = _rect(hwnd, area)
    wx, wy, ww, wh = _rect(hwnd, "window")
    attempts = {"auto": ["print", "screen"], "print": ["print"], "screen": ["screen"]}[mode]
    last_error = ""
    for attempt in attempts:
        try:
            if attempt == "print":
                full = _capture_print(hwnd, ww, wh)
                if area == "client":
                    left, top = x - wx, y - wy
                    image = full[top:top + h, left:left + w]
                    if image.shape[:2] != (h, w):
                        raise ValueError("客户区裁剪超出窗口范围，请改用『整个窗口』。")
                else:
                    image = full
            else:
                image = _capture_screen(x, y, w, h)
            if not _usable(image):
                last_error = f"{attempt} 捕获到空白或纯黑画面"
                continue
            return fit_frame(image, fit), attempt
        except ValueError as error:
            last_error = str(error)
    raise ValueError(f"{last_error}；可尝试切换捕获方式为『屏幕区域』并把游戏窗口置于前台。")


def frame_signature(image: np.ndarray) -> np.ndarray:
    small = cv2.resize(image, (64, 36), interpolation=cv2.INTER_AREA)
    return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)


def change_score(previous: np.ndarray | None, current: np.ndarray) -> float:
    if previous is None:
        return 999.0
    return float(np.mean(np.abs(previous - current)))


def _demo_files() -> list[Path]:
    live = [ROOT / "calibration" / name for name in
            ("cal1_120s.jpg", "cal2_82s.jpg", "cal3_55s.jpg", "cal4_175s.jpg", "cal5_232s.jpg")]
    existing = [path for path in live if path.is_file()]
    if existing:
        return existing
    return live


_DEMO_CACHE: dict[str, tuple[tuple[str, float], np.ndarray]] = {}


def demo_frame(index: int) -> np.ndarray:
    files = _demo_files()
    path = files[index % len(files)]
    try:
        stamp = (str(path), path.stat().st_mtime)
    except OSError:
        stamp = (str(path), 0.0)
    cached = _DEMO_CACHE.get(str(path))
    if cached is not None and cached[0] == stamp:
        return cached[1]
    image = imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"演示画面缺失：{path}")
    # 演示画面会展示在页面与说明中，统一对玩家 ID 打码；原始校准截图不改动。
    # 演示模式每个 tick 都会取帧，这里按文件缓存打码后的画面，避免重复读盘/解码/打码。
    frame = anonymize_ids(image)
    _DEMO_CACHE[str(path)] = (stamp, frame)
    return frame


def platform_info() -> dict:
    """给前端 / 接口用的平台能力说明。"""
    return {
        "window_capture": IS_WINDOWS,
        "demo_available": True,
        "message": "" if IS_WINDOWS else PLATFORM_MESSAGE,
    }

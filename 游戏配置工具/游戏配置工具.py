"""游戏配置工具：切换 / 新建 / 编辑斗地主游戏布局配置（profile），
并调用本地 Ollama 视觉模型辅助定位各区域坐标。

用法：
    python 游戏配置工具/游戏配置工具.py [--port 8770] [--no-browser]

打开浏览器后：
    1. 左侧列出「游戏配置/」下所有配置，可切换当前生效的配置。
    2. 上传一张该游戏截图 → 画面上显示各 ROI 框。
    3. 点「AI 辅助定位」让本地视觉模型给各区域大致坐标，「程序自动检测」用白色牌面投影给初值。
    4. 在画面拖拽重画某个区域框，或直接改右侧表单数值，保存即可。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

THIS_DIR = Path(__file__).resolve().parent
ROOT = THIS_DIR.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import game_profile as gp  # noqa: E402
import local_http  # noqa: E402
import ollama_util  # noqa: E402
from atomic_io import atomic_write_text  # noqa: E402

HTML_FILE = THIS_DIR / "游戏配置工具.html"
DEFAULT_MODEL = "qwen2.5vl:7b"
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
MAX_BODY = 25 * 1024 * 1024
INVALID_NAME_CHARS = set('\\/:*?"<>|')
RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL",
                  *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def normalize_ollama_url(raw: str | None) -> str:
    """把 OLLAMA_URL / OLLAMA_HOST 规范成 http(s)://host:port 形式（带默认值）。"""
    return ollama_util.normalize_ollama_url(raw, DEFAULT_OLLAMA_URL)


OLLAMA_URL = normalize_ollama_url(os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST"))

# 布局工具里可框选的区域（其它如牌数、地主徽章由右侧表单直接填）
LAYOUT_KEYS = ["hand_roi", "top_roi", "play_opponent", "play_self",
               "count_left", "count_right", "count_self",
               "landlord_self", "landlord_left", "landlord_right", "hand_zoom_crop"]

LAYOUT_PROMPT = """这是一张斗地主游戏截图（1920x1080）。请判断各区域的像素坐标 bbox，只输出 JSON：
{
  "hand_roi": [x1,y1,x2,y2],       // 底部你的手牌区域（一整排牌）
  "top_roi": [x1,y1,x2,y2],        // 顶部地主底牌 3 张明牌区域
  "count_left": [x1,y1,x2,y2],     // 左侧对手剩余牌数数字
  "count_right": [x1,y1,x2,y2],    // 右侧对手剩余牌数数字
  "count_self": [x1,y1,x2,y2],     // 你自己剩余牌数数字
  "play_opponent": [x1,y1,x2,y2],  // 中央对手出的牌区域
  "play_self": [x1,y1,x2,y2]       // 你自己出的牌区域
}
坐标用 1920x1080 像素。只输出 JSON，不要解释。"""


def decode_data_url(data_url: str) -> np.ndarray | None:
    b64 = data_url.split(",", 1)[-1] if "," in data_url else data_url
    try:
        arr = np.frombuffer(base64.b64decode(b64), dtype=np.uint8)
        img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return img
    except Exception:
        return None


def _white_mask(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    white = cv2.inRange(hsv, (0, 0, 180), (40, 60, 255))
    return cv2.morphologyEx(white, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))


def _bbox_of_mask(mask: np.ndarray, x_off: int, y_off: int, min_pixels: int = 200) -> list[int] | None:
    ys, xs = np.where(mask > 0)
    if len(xs) < min_pixels:
        return None
    return [int(xs.min() + x_off), int(ys.min() + y_off), int(xs.max() + x_off + 1), int(ys.max() + y_off + 1)]


def detect_layout_programmatic(img: np.ndarray) -> dict:
    """白色牌面投影检测：给手牌区 / 顶牌区 / 出牌区一个初始 ROI。

    用连通域取「最大白色块」而不是所有白色像素的外接框，
    否则界面文字/装饰的白像素会把 bbox 撑到整个半屏。
    """
    h, w = img.shape[:2]
    mask = _white_mask(img)
    out: dict = {}

    def largest_block(y1: int, y2: int, x1: int, x2: int, min_area: int) -> list[int] | None:
        sub = mask[y1:y2, x1:x2]
        n, labels, stats, _ = cv2.connectedComponentsWithStats(sub, connectivity=8)
        best = None
        for i in range(1, n):
            x, y, bw, bh, area = stats[i]
            if area >= min_area and bw > 25 and bh > 18:
                if best is None or area > best[4]:
                    best = (x, y, x + bw, y + bh, area)
        if best is None:
            return None
        return [int(best[0] + x1), int(best[1] + y1), int(best[2] + x1), int(best[3] + y1)]

    # 手牌区：下半部（y > 0.50h）主白色牌带
    bb = largest_block(int(h * 0.50), h, 0, w, min_area=600)
    if bb:
        out["hand_roi"] = bb

    # 顶牌区：上半部（y < 0.30h）中央区域（x 0.35~0.75w）
    bb = largest_block(0, int(h * 0.30), int(w * 0.35), int(w * 0.75), min_area=200)
    if bb:
        out["top_roi"] = bb

    # 出牌区：中部（0.30h~0.60h）主白色块
    bb = largest_block(int(h * 0.30), int(h * 0.60), 0, w, min_area=300)
    if bb:
        out["play_opponent"] = bb

    return out


def _parse_json_block(text: str) -> dict | None:
    m = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text)
    json_text = m.group(1) if m else text
    m2 = re.search(r"\{[\s\S]*\}", json_text)
    if not m2:
        return None
    try:
        return json.loads(m2.group(0))
    except (json.JSONDecodeError, ValueError):
        return None


def _sanitize_bbox(v) -> list[int] | None:
    if isinstance(v, (list, tuple)) and len(v) == 4:
        try:
            a = [int(round(float(x))) for x in v]
            if all(x >= 0 for x in a) and a[2] > a[0] and a[3] > a[1]:
                return a
        except (TypeError, ValueError):
            return None
    return None


def ai_layout(img: np.ndarray, model: str = DEFAULT_MODEL) -> dict:
    """调本地视觉模型推断各区域 bbox，返回 {'layout': {...}, 'raw': str}。"""
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])
    if not ok:
        return {"layout": {}, "raw": ""}
    b64 = base64.b64encode(enc.tobytes()).decode()
    payload = {"model": model, "prompt": LAYOUT_PROMPT, "images": [b64], "stream": False}
    base_url = normalize_ollama_url(
        os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or OLLAMA_URL)
    req = urllib.request.Request(
        f"{base_url}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        out = json.loads(resp.read())
    text = out.get("response", "")
    data = _parse_json_block(text) or {}
    layout = {}
    for key in LAYOUT_KEYS:
        bb = _sanitize_bbox(data.get(key))
        if bb:
            layout[key] = bb
    return {"layout": layout, "raw": text[:800]}


# 配置文件写保护：同一时刻只允许一个写入操作
_WRITE_LOCK = threading.Lock()


def _profile_to_config_name(name: str) -> str:
    return name[:-5] if name.lower().endswith(".json") else name


def valid_profile_name(name) -> str | None:
    """校验配置名：禁止路径分隔符/控制字符/Windows 保留名，防止写出配置目录。"""
    clean = _profile_to_config_name(str(name or "").strip()).strip()
    if not clean or clean in (".", "..") or len(clean) > 80 or clean.endswith("."):
        return None
    if any(char in INVALID_NAME_CHARS or ord(char) < 32 for char in clean):
        return None
    if clean.upper() in RESERVED_NAMES:
        return None
    return clean


def profile_file(name) -> Path | None:
    """把配置名解析为「配置目录内」的 .json 路径；非法名或越界返回 None。"""
    clean = valid_profile_name(name)
    if clean is None:
        return None
    path = (gp.PROFILE_DIR / f"{clean}.json").resolve()
    if path.parent != gp.PROFILE_DIR.resolve():
        return None
    return path


class Handler(BaseHTTPRequestHandler):
    server_version = "GameConfigTool/1.0"

    def log_message(self, fmt, *args):  # 安静模式
        pass

    # ---------- 基础响应 ----------
    def _json(self, obj, status: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _reject_foreign(self, method: str) -> bool:
        """拒绝非本地 Host / 跨站 POST（防 DNS rebinding 与跨站盲发）。"""
        reason = local_http.rejection(method, self.headers, self.server.server_address[0])
        if reason is None:
            return False
        local_http.drain_body(self)
        self.close_connection = True
        self._json({"error": reason}, 403)
        return True

    def _read_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError as error:
            raise ValueError("Content-Length 不合法") from error
        if length < 0 or length > MAX_BODY:
            raise ValueError("请求体过大，请控制在 25MB 以内。")
        raw = self.rfile.read(length) if length else b"{}"
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("请求体不是合法的 JSON。") from error

    # ---------- GET ----------
    def do_GET(self):
        if self._reject_foreign("GET"):
            return
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)
        if path in ("/", "/index.html"):
            html = HTML_FILE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)
            return
        if path == "/api/profiles":
            active = gp.active_name()
            profiles = []
            for name in gp.list_profiles():
                p = gp.PROFILE_DIR / f"{name}.json"
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    desc = data.get("description", "")
                except Exception:
                    desc = ""
                profiles.append({"name": name, "active": name == active,
                                 "description": desc})
            self._json({"active": active, "profiles": profiles,
                        "dir": str(gp.PROFILE_DIR)})
            return
        if path == "/api/profile":
            name = (qs.get("name") or [""])[0]
            p = profile_file(name)
            if p is None or not p.is_file():
                self._json({"error": f"未找到配置：{name}"}, 404)
                return
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception as error:
                self._json({"error": str(error)}, 500)
                return
            self._json({"name": p.stem, "config": data})
            return
        if path == "/api/state":
            # 当前生效配置的摘要（供前端顶部显示）
            cur = gp.current(force=True)
            self._json({"name": cur.get("name", ""), "active": gp.active_name(),
                        "source": cur.get("_source", ""),
                        "profiles": gp.list_profiles()})
            return
        self._json({"error": "not found"}, 404)

    # ---------- POST ----------
    def do_POST(self):
        if self._reject_foreign("POST"):
            return
        parsed = urlparse(self.path)
        try:
            body = self._read_json()
        except ValueError as error:
            self._json({"error": str(error)}, 400)
            return
        self._handle_post(parsed.path, parse_qs(parsed.query), body)

    def _handle_post(self, path, qs, body):
        if path == "/api/profile":
            name = (qs.get("name") or [body.get("name") or ""])[0].strip()
            cfg = body.get("config")
            if not name or not isinstance(cfg, dict):
                self._json({"error": "缺少 name/config"}, 400)
                return
            name = valid_profile_name(name)
            p = profile_file(name) if name else None
            if p is None:
                self._json({"error": "配置名不合法（不能包含路径分隔符、控制字符或使用系统保留名）"}, 400)
                return
            with _WRITE_LOCK:
                gp.PROFILE_DIR.mkdir(parents=True, exist_ok=True)
                atomic_write_text(p, json.dumps(cfg, ensure_ascii=False, indent=2))
            self._json({"ok": True, "name": name, "file": str(p)})
            return
        if path == "/api/delete":
            name = valid_profile_name(body.get("name", ""))
            p = profile_file(name) if name else None
            if p is None:
                self._json({"error": "配置名不合法"}, 400)
                return
            if not p.is_file():
                self._json({"error": "未找到配置"}, 404)
                return
            if gp.active_name() == name:
                self._json({"error": "不能删除当前生效的配置"}, 400)
                return
            p.unlink()
            self._json({"ok": True})
            return
        if path == "/api/activate":
            name = valid_profile_name(body.get("name", ""))
            p = profile_file(name) if name else None
            if p is None or not p.is_file():
                self._json({"error": f"未找到配置：{body.get('name', '')}"}, 404)
                return
            try:
                actual = gp.set_active(name)
            except FileNotFoundError as error:
                self._json({"error": str(error)}, 404)
                return
            self._json({"ok": True, "active": actual})
            return
        if path == "/api/ai-layout":
            img = decode_data_url(str(body.get("image", "")))
            if img is None:
                self._json({"error": "截图无法解码"}, 400)
                return
            try:
                model = str(body.get("model") or DEFAULT_MODEL)
                result = ai_layout(img, model)
            except Exception as error:
                self._json({"error": f"本地模型调用失败：{error}"}, 502)
                return
            self._json({"ok": True, **result})
            return
        if path == "/api/detect-layout":
            img = decode_data_url(str(body.get("image", "")))
            if img is None:
                self._json({"error": "截图无法解码"}, 400)
                return
            self._json({"ok": True, "layout": detect_layout_programmatic(img)})
            return
        self._json({"error": "not found"}, 404)


def main():
    parser = argparse.ArgumentParser(description="游戏配置工具：切换/编辑斗地主游戏布局配置")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8770)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}"
    print(f"游戏配置工具已启动：{url}")
    print(f"配置目录：{gp.PROFILE_DIR}  当前生效：{gp.active_name()}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"警告：正在监听非回环地址 {args.host}，局域网内其它设备也能访问本工具（含保存/删除配置的接口）。")
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

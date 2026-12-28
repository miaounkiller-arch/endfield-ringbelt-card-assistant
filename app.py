from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import threading
from pathlib import Path
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse
import webbrowser

import cv2
import numpy as np

import calibration_service
import local_http
import window_capture
from card_counter import CardCounter
from advisor import advise
from image_io import imread
from llm_comment import CommentAssistant
from monitor import WindowMonitor
from recognizer import ScreenshotRecognizer, render_overlay
from rules import classify, parse_cards, validate_card_set

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
SAMPLES = ROOT / "samples"
RECOGNIZER = ScreenshotRecognizer()
MAX_BODY = 25 * 1024 * 1024
ANALYZE_LOCK = threading.Lock()  # 监控线程与手动请求共用识别器缓存
# 手动导入/示例画面的最后一次分析结果，供「显示识别框」在未启动监控时核对。
LAST_MANUAL: dict = {"frame": None, "result": None}
LAST_MANUAL_LOCK = threading.Lock()
SAMPLE_NUMBERS = (1, 2, 3, 4)


def available_samples() -> list[int]:
    """实际存在的示例截图编号（samples/ 不入库，源码目录里可能一张都没有）。"""
    return [number for number in SAMPLE_NUMBERS if (SAMPLES / f"sample{number}.png").is_file()]


def remember_manual(frame: np.ndarray | None, result: dict) -> None:
    with LAST_MANUAL_LOCK:
        LAST_MANUAL["frame"] = frame.copy() if frame is not None else None
        LAST_MANUAL["result"] = result


def manual_snapshot() -> tuple:
    with LAST_MANUAL_LOCK:
        return LAST_MANUAL["frame"], LAST_MANUAL["result"]


def decode_image_data(image_data: str) -> tuple[np.ndarray, bytes]:
    """解析前端传来的 data URL / 裸 base64 图片，返回 (BGR 画面, 原始字节)。"""
    if "," in image_data:
        image_data = image_data.split(",", 1)[1]
    raw = base64.b64decode(image_data, validate=True)
    image = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("无法解析这张截图，请使用 PNG/JPEG/WebP 格式。")
    return image, raw


def json_bytes(data: dict, status: int = 200) -> tuple[int, bytes, str]:
    return status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def recognized_snapshot(result: dict) -> dict:
    """提取识别结果的 rank 级牌面，用于校准前后对比。"""
    state = result.get("state", {})
    return {
        "hand": state.get("hand", []),
        "top": [] if state.get("top_hidden") else state.get("top_cards", []),
        "played": state.get("played", {}),
        "counts": state.get("counts", {}),
    }


def compare_snapshot(before: dict, after: dict, truth: dict) -> dict:
    """对比校准前后的牌面，并标注校准后是否与真值完全一致。"""
    from calibration_service import labels_to_ranks

    expected = {
        "hand": labels_to_ranks(truth["hand"]),
        "top": labels_to_ranks(truth["top"]),
        "played": {seat: labels_to_ranks(labels) for seat, labels in truth["played"].items()},
        "counts": truth["counts"],
    }
    differences = []
    for key in ("hand", "top", "played", "counts"):
        if isinstance(expected[key], dict):
            for seat, value in expected[key].items():
                if after.get(key, {}).get(seat) != value:
                    differences.append({"region": f"{key}.{seat}", "truth": value,
                                        "after": after.get(key, {}).get(seat)})
        elif after.get(key) != expected[key]:
            differences.append({"region": key, "truth": expected[key], "after": after.get(key)})
    return {
        "expected": expected,
        "changed": {key: before.get(key) != after.get(key)
                    for key in ("hand", "top", "played", "counts")},
        "exact": not differences,
        "differences": differences,
    }


def build_advice(state: dict, inherited_uncertainties: list[dict] | None = None, force_review: bool = False) -> dict:
    inherited_uncertainties = inherited_uncertainties or []
    messages = []
    target_seat = state.get("target_seat", "none")
    target_cards = []
    if target_seat in ("left", "right"):
        target_cards = state.get("played", {}).get(target_seat, [])
    elif target_seat == "unknown":
        messages.append("当前跟牌目标未知，自动建议将保持保守。")
        force_review = True

    if force_review:
        messages.extend(item["message"] for item in inherited_uncertainties if item.get("severity") == "high")
    # 顺序推断的中风险提示始终展示，便于用户发现并校正跟牌目标。
    messages.extend(item["message"] for item in inherited_uncertainties
                    if item.get("field") == "target" and item.get("severity") == "medium")
    return advise(
        state.get("hand", []),
        state.get("landlord", "unknown"),
        target_cards,
        target_seat if target_cards else "none",
        state.get("counts", {}),
        state.get("stage", "play"),
        bool(state.get("own_turn", True)),
        force_review,
        messages,
        bool(state.get("no_play")),
    )


def should_comment(state: dict) -> bool:
    """只对「轮到自己出牌且已算出实际建议」的局面请求短点评。"""
    advice = state.get("advice") or {}
    action = (advice.get("recommended") or {}).get("action")
    return (state.get("stage") == "play"
            and bool(state.get("own_turn"))
            and not state.get("no_play")
            and action in ("play", "pass", "review"))


def analyze_image(image: np.ndarray) -> dict:
    with ANALYZE_LOCK:
        result = RECOGNIZER.recognize(image)
    state = result["state"]
    high = [item for item in result["uncertainties"] if item.get("severity") == "high"]
    state["advice"] = build_advice(state, result["uncertainties"], bool(high))
    COUNTER.observe(state, seq=MONITOR.seq)
    result["card_counter"] = COUNTER.snapshot(state)
    if should_comment(state):
        COMMENTS.request(state, state["advice"])
    return result


MONITOR = WindowMonitor(analyze_image)
COMMENTS = CommentAssistant()
COUNTER = CardCounter()


def current_state() -> dict:
    """当前展示的局面（监控结果优先，其次手动导入/校正）。"""
    for result in (MONITOR.latest, manual_snapshot()[1]):
        if result and isinstance(result.get("state"), dict):
            return result["state"]
    return {}


def counter_snapshot() -> dict:
    return COUNTER.snapshot(current_state())


def reset_game() -> dict:
    """新开一局：重置记牌器、监控基准、短点评与手动缓存，避免不同局数据互相干扰。"""
    COUNTER.reset()
    comment_status = COMMENTS.reset()
    with LAST_MANUAL_LOCK:
        LAST_MANUAL["frame"] = None
        LAST_MANUAL["result"] = None
    status = MONITOR.reset()
    status["card_counter"] = counter_snapshot()
    status["comment"] = comment_status
    return status


def normalize_manual_state(payload: dict) -> tuple[dict | None, list[dict]]:
    errors = []
    state = payload.get("state", {})
    try:
        hand = parse_cards(state.get("hand_text", ""))
        hand_errors = validate_card_set(hand)
        errors.extend({"field": "hand", "message": error, "severity": "high"} for error in hand_errors)
    except ValueError as error:
        hand = []
        errors.append({"field": "hand", "message": str(error), "severity": "high"})

    played = {}
    for seat in ("left", "right", "self"):
        try:
            cards = parse_cards(state.get(f"{seat}_text", ""))
            if cards and not classify(cards):
                errors.append({"field": f"played_{seat}", "message": f"{seat} 出牌不是已支持的合法牌型。", "severity": "high"})
            played[seat] = cards
        except ValueError as error:
            played[seat] = []
            errors.append({"field": f"played_{seat}", "message": str(error), "severity": "high"})

    counts = {}
    for seat in ("left", "right", "self"):
        raw = state.get(f"count_{seat}", "")
        try:
            counts[seat] = max(0, min(20, int(raw))) if str(raw).strip() != "" else None
        except ValueError:
            counts[seat] = None
            errors.append({"field": f"count_{seat}", "message": "剩余牌数必须是数字。", "severity": "medium"})

    normalized = {
        "hand": hand,
        "played": played,
        "counts": counts,
        "landlord": state.get("landlord", "unknown"),
        "target_seat": state.get("target_seat", "none"),
        # 手动校正后不再展示自动顺序推断的依据，避免前端合并结果时残留过期说明。
        "target_basis": "",
        "target_confidence": 0.0,
        "stage": state.get("stage", "play"),
        "own_turn": bool(state.get("own_turn", True)),
        "no_play": bool(state.get("no_play", False)),
    }
    return normalized, errors


class Handler(BaseHTTPRequestHandler):
    server_version = "DouDiZhuAssistant/1.0"

    def log_message(self, format: str, *args) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _send_json(self, data: dict, status: int = 200) -> None:
        self._send(*json_bytes(data, status))

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        if length > MAX_BODY:
            raise ValueError("截图过大，请控制在 25MB 以内。")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _reject_foreign(self, method: str) -> bool:
        """拒绝非本地 Host / 跨站 POST（防 DNS rebinding 与跨站盲发）。"""
        reason = local_http.rejection(method, self.headers, self.server.server_address[0])
        if reason is None:
            return False
        local_http.drain_body(self)
        self.close_connection = True
        self._send(403, reason.encode("utf-8"), "text/plain; charset=utf-8")
        return True

    def do_GET(self) -> None:
        if self._reject_foreign("GET"):
            return
        path = urlparse(self.path).path
        if path == "/":
            path = "/index.html"
        if path == "/api/samples":
            self._send_json({"samples": available_samples()})
            return
        if path == "/api/windows":
            info = window_capture.platform_info()
            self._send_json({"windows": window_capture.list_windows(),
                             "demo_hwnd": window_capture.DEMO_HWND,
                             "platform": "windows" if info["window_capture"] else "other",
                             "supported": info["window_capture"],
                             "demo_available": info["demo_available"],
                             "message": info["message"]})
            return
        if path == "/api/monitor/status":
            # since=客户端已有序号：序号没变时服务端不再重复下发完整识别结果
            raw_since = parse_qs(urlparse(self.path).query).get("since", [""])[0]
            try:
                since = int(raw_since) if raw_since != "" else None
            except ValueError:
                since = None
            status = MONITOR.status(since=since)
            status["card_counter"] = counter_snapshot()
            self._send_json(status)
            return
        if path == "/api/card-counter":
            self._send_json(counter_snapshot())
            return
        if path == "/api/calibrate/status":
            self._send_json(calibration_service.status())
            return
        if path == "/api/llm-comment":
            self._send_json(COMMENTS.status())
            return
        if path == "/api/monitor/frame":
            frame = MONITOR.frame()
            if not frame:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            else:
                self._send(200, frame, "image/jpeg")
            return
        if path == "/api/monitor/overlay":
            raw, result = MONITOR.overlay_source()
            if raw is None or result is None:
                raw, result = manual_snapshot()
            if raw is None or result is None:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            else:
                self._send(200, render_overlay(raw, result), "image/jpeg")
            return
        if path.startswith("/sample-image/"):
            try:
                number = int(path.rsplit("/", 1)[1])
            except ValueError:
                number = 0
            file_path = SAMPLES / f"sample{number}.png"
            if number in (1, 2, 3, 4) and file_path.is_file():
                self._send(200, file_path.read_bytes(), "image/png")
            else:
                self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        safe = Path(path.lstrip("/"))
        file_path = (STATIC / safe).resolve()
        if STATIC.resolve() not in file_path.parents and file_path != (STATIC / "index.html").resolve():
            self._send(403, b"Forbidden", "text/plain; charset=utf-8")
            return
        if not file_path.is_file():
            self._send(404, b"Not found", "text/plain; charset=utf-8")
            return
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        if file_path.suffix == ".js":
            content_type = "text/javascript; charset=utf-8"
        elif file_path.suffix == ".css":
            content_type = "text/css; charset=utf-8"
        elif file_path.suffix == ".html":
            content_type = "text/html; charset=utf-8"
        self._send(200, file_path.read_bytes(), content_type)

    def do_POST(self) -> None:
        if self._reject_foreign("POST"):
            return
        path = urlparse(self.path).path
        try:
            payload = self._read_json()
            if path == "/api/monitor/start":
                self._send_json(MONITOR.start(payload.get("config", payload)))
                return
            if path == "/api/monitor/stop":
                self._send_json(MONITOR.stop())
                return
            if path == "/api/monitor/config":
                self._send_json(MONITOR.update(payload.get("config", payload)))
                return
            if path == "/api/monitor/analyze-now":
                status = MONITOR.force()
                status["card_counter"] = counter_snapshot()
                self._send_json(status)
                return
            if path == "/api/card-counter/reset":
                COUNTER.reset()
                self._send_json(counter_snapshot())
                return
            if path == "/api/new-game":
                self._send_json(reset_game())
                return
            if path == "/api/analyze":
                image, _raw = decode_image_data(payload.get("image", ""))
                result = analyze_image(image)
                remember_manual(image, result)
                self._send_json(result)
                return
            if path == "/api/sample":
                number = int(payload.get("sample", 0))
                file_path = SAMPLES / f"sample{number}.png"
                if number not in SAMPLE_NUMBERS or not file_path.is_file():
                    raise ValueError("示例截图不存在。")
                image = imread(str(file_path), cv2.IMREAD_COLOR)
                result = analyze_image(image)
                remember_manual(image, result)
                self._send_json(result)
                return
            if path == "/api/calibrate/import":
                image, raw = decode_image_data(payload.get("image", ""))
                truth = calibration_service.parse_truth(payload.get("truth", {}))
                before = analyze_image(image)
                summary = calibration_service.import_calibration(
                    image, payload.get("truth", {}), raw_bytes=raw)
                # 模板库已扩展，重建识别器使新模板立即生效（analyze_image 查的是模块全局）。
                global RECOGNIZER
                with ANALYZE_LOCK:
                    RECOGNIZER = ScreenshotRecognizer()
                after = analyze_image(image)
                remember_manual(image, after)
                self._send_json({
                    "summary": summary,
                    "before": recognized_snapshot(before),
                    "after": recognized_snapshot(after),
                    "comparison": compare_snapshot(recognized_snapshot(before),
                                                   recognized_snapshot(after), truth),
                    "result": after,
                })
                return
            if path == "/api/reanalyze":
                state, errors = normalize_manual_state(payload)
                if state is None:
                    raise ValueError("缺少校正后的牌局状态。")
                state["advice"] = build_advice(state, errors, any(error["severity"] == "high" for error in errors))
                result = {"state": state, "uncertainties": errors, "diagnostics": {"manual": True},
                          "card_counter": COUNTER.snapshot(state)}
                with LAST_MANUAL_LOCK:
                    LAST_MANUAL["result"] = result
                if should_comment(state):
                    COMMENTS.request(state, state["advice"], force=True)
                self._send_json(result)
                return
            if path == "/api/llm-comment/config":
                self._send_json(COMMENTS.configure(
                    enabled=payload.get("enabled"),
                    model=payload.get("model"),
                    timeout=payload.get("timeout"),
                ))
                return
            if path == "/api/llm-comment/refresh":
                cached = manual_snapshot()[1] or MONITOR.status().get("result") or {}
                cached_state = cached.get("state") or {}
                cached_advice = cached_state.get("advice") or {}
                COMMENTS.request(cached_state, cached_advice, force=True)
                self._send_json(COMMENTS.status())
                return
            self._send_json({"error": "接口不存在"}, 404)
        except (ValueError, json.JSONDecodeError) as error:
            self._send_json({"error": str(error)}, 400)
        except Exception as error:
            self._send_json({"error": f"分析失败：{error}"}, 500)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    url = f"http://{args.host}:{args.port}"
    print(f"环带斗牌牌局助手已启动：{url}")
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print(f"警告：正在监听非回环地址 {args.host}，局域网内其它设备也能访问本工具（含写入模板/校准文件的接口）。")
    print("截图只在本机内存中处理，不会上传。")
    if not args.no_browser:
        webbrowser.open(url)
    server.serve_forever()


if __name__ == "__main__":
    main()

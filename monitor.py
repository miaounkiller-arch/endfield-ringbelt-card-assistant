"""后台实时监控：定时捕获游戏窗口 -> 画面变化检测 -> 自动识别与分析 -> 结果缓存。"""
from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime

import cv2
import numpy as np

import window_capture as wc

SENSITIVITY = {"high": 1.5, "medium": 3.5, "low": 7.0}
DEFAULT_CONFIG = {
    "hwnd": wc.DEMO_HWND,
    "interval": 1.0,
    "mode": "auto",
    "area": "client",
    "fit": "stretch",
    "sensitivity": "medium",
}


class WindowMonitor:
    def __init__(self, analyzer) -> None:
        self.analyzer = analyzer
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._force = threading.Event()
        self.config = dict(DEFAULT_CONFIG)
        self.running = False
        self.seq = 0
        self.latest: dict | None = None
        self.frame_jpeg: bytes | None = None
        self.frame_raw: np.ndarray | None = None
        self.frames = 0
        self.analyses = 0
        self.last_change: str | None = None
        self.last_cost_ms = 0
        self.last_error: str | None = None
        self.capture_mode_used = ""
        self.window_title = ""
        self.log: deque = deque(maxlen=12)
        self._last_signature: np.ndarray | None = None
        self._last_analysis_ts = 0.0
        self._demo_index = 0
        self._demo_hold = 0.0
        self._consecutive_errors = 0

    def _log(self, text: str, kind: str = "info") -> None:
        self.log.appendleft({
            "time": datetime.now().strftime("%H:%M:%S"),
            "text": text,
            "kind": kind,
        })

    def _validate(self, config: dict) -> dict:
        clean = dict(self.config)
        for key in DEFAULT_CONFIG:
            if key in config:
                clean[key] = config[key]
        clean["hwnd"] = int(clean["hwnd"])
        clean["interval"] = max(0.4, min(10.0, float(clean["interval"])))
        if clean["mode"] not in ("auto", "print", "screen"):
            clean["mode"] = "auto"
        if clean["area"] not in ("client", "window"):
            clean["area"] = "client"
        if clean["fit"] not in ("stretch", "crop"):
            clean["fit"] = "stretch"
        if clean["sensitivity"] not in SENSITIVITY:
            clean["sensitivity"] = "medium"
        if clean["hwnd"] != wc.DEMO_HWND:
            if not wc.IS_WINDOWS:
                raise ValueError(wc.PLATFORM_MESSAGE)
            if not wc.window_exists(clean["hwnd"]):
                raise ValueError("目标窗口已关闭，请刷新窗口列表后重新选择。")
        return clean

    def start(self, config: dict | None = None) -> dict:
        clean = self._validate(config or {})
        with self._lock:
            self.config = clean
            self.last_error = None
            self._consecutive_errors = 0
            self._force.set()
            if self.running:
                self._log("监控参数已更新，立即重新分析当前画面。")
                return self.status()
            old_thread = self._thread
        # 上一轮 stop() 后线程可能还在收尾（例如正在识别最后一帧）：先等它退出再启动新线程，
        # 否则旧线程醒来后会和新线程同时采集（stop → 立刻 start 时必现）。
        if old_thread is not None and old_thread.is_alive() and old_thread is not threading.current_thread():
            old_thread.join(timeout=5.0)
        with self._lock:
            if self.running:
                return self.status()
            self._stop.clear()
            self.running = True
            self._thread = threading.Thread(target=self._run, name="ddz-monitor", daemon=True)
            self._thread.start()
            self._log(f"开始监控：{self._target_name(clean)}，间隔 {clean['interval']}s。")
            return self.status()

    def stop(self) -> dict:
        with self._lock:
            self._stop.set()
            thread = self._thread
            self._thread = None
            self.running = False
            self._log("监控已停止，保留最后一次分析结果。")
        # 等待采集线程真正退出，避免紧接着 start() 时出现两个采集线程。
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=5.0)
        return self.status()

    def update(self, config: dict) -> dict:
        with self._lock:
            clean = self._validate(config)
            hwnd_changed = clean["hwnd"] != self.config["hwnd"]
            self.config = clean
            if hwnd_changed:
                self._last_signature = None
                self._demo_index = 0
                self._demo_hold = 0.0
                self._force.set()
            return self.status()

    def force(self) -> dict:
        self._force.set()
        return self.status()

    def _target_name(self, config: dict) -> str:
        if config["hwnd"] == wc.DEMO_HWND:
            return "演示模式（循环播放 4 张实机截图）"
        return wc.window_title(config["hwnd"]) or f"窗口 {config['hwnd']}"

    def _acquire(self, config: dict) -> tuple[np.ndarray, str]:
        if config["hwnd"] == wc.DEMO_HWND:
            now = time.time()
            if self._demo_hold == 0.0 or now - self._demo_hold >= max(3.0, config["interval"] * 3):
                self._demo_index += 1
                self._demo_hold = now
            return wc.demo_frame(self._demo_index - 1), "demo"
        return wc.capture(config["hwnd"], config["mode"], config["area"], config["fit"])

    def _preview(self, frame: np.ndarray) -> bytes:
        height, width = frame.shape[:2]
        scale = min(1.0, 760 / width)
        small = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else frame
        ok, encoded = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 70])
        return encoded.tobytes() if ok else b""

    def _run(self) -> None:
        while not self._stop.is_set():
            loop_started = time.time()
            with self._lock:
                config = dict(self.config)
            try:
                frame, mode = self._acquire(config)
                with self._lock:
                    self.frames += 1
                    self.capture_mode_used = mode
                    self.window_title = self._target_name(config)
                    self.last_error = None
                    self._consecutive_errors = 0
                signature = wc.frame_signature(frame)
                with self._lock:
                    score = wc.change_score(self._last_signature, signature)
                    threshold = SENSITIVITY[config["sensitivity"]]
                    idle = time.time() - self._last_analysis_ts
                    should_analyze = (
                        self._force.is_set()
                        or score >= threshold
                        or (idle > 15 and score > 0.5)
                    )
                    if should_analyze:
                        self._force.clear()
                if should_analyze:
                    started = time.time()
                    result = self.analyzer(frame)
                    high = sum(1 for item in (result.get("uncertainties") or [])
                               if item.get("severity") == "high")
                    # 出牌动画/转场中间帧常产生大量高风险不确定项，不用它覆盖上一帧的好结果。
                    if high >= 12 and self.latest is not None:
                        self._log(f"画面不稳定（高风险不确定 {high} 项），保留上一帧结果", "info")
                    else:
                        preview = self._preview(frame)
                        with self._lock:
                            self.latest = result
                            self.frame_jpeg = preview
                            self.frame_raw = frame
                            self.seq += 1
                            self.analyses += 1
                            self._last_signature = signature
                            self._last_analysis_ts = time.time()
                            self.last_cost_ms = round((time.time() - started) * 1000)
                            self.last_change = datetime.now().strftime("%H:%M:%S")
                            state = result.get("state", {})
                            rec = (state.get("advice") or {}).get("recommended") or {}
                            stage = {"play": "出牌", "bidding": "夺权", "waiting": "等待"}.get(state.get("stage"), "未知")
                            unsure = len(result.get("uncertainties") or [])
                            self._log(f"{stage} · {rec.get('text') or '无建议'} · 变化 {score:.1f} · 不确定 {unsure} 项",
                                      "change" if score >= threshold else "heartbeat")
            except Exception as error:  # 捕获失败不应终止监控线程
                with self._lock:
                    self._consecutive_errors += 1
                    message = str(error)
                    if self.last_error != message:
                        self.last_error = message
                        self._log(f"捕获/识别异常：{message}", "error")
            # 按固定节拍等待：扣除本轮采集 + 识别耗时，避免周期被拉长成 interval + 分析耗时。
            elapsed = time.time() - loop_started
            self._stop.wait(max(0.0, config["interval"] - elapsed))
        with self._lock:
            self.running = False

    def status(self) -> dict:
        with self._lock:
            return {
                "running": self.running,
                "config": dict(self.config),
                "window_title": self.window_title,
                "capture_mode_used": self.capture_mode_used,
                "seq": self.seq,
                "frames": self.frames,
                "analyses": self.analyses,
                "last_change": self.last_change,
                "last_cost_ms": self.last_cost_ms,
                "last_error": self.last_error,
                "log": list(self.log)[:8],
                "frame_url": f"/api/monitor/frame?v={self.seq}" if self.frame_jpeg else None,
                "result": self.latest,
            }

    def frame(self) -> bytes:
        with self._lock:
            return self.frame_jpeg

    def overlay_source(self) -> tuple[np.ndarray | None, dict | None]:
        with self._lock:
            return self.frame_raw, self.latest

"""本地模型短点评（可选）：只点评规则引擎已给出的合法推荐，不决定出牌。

设计要点：
- 默认关闭；开启后由独立守护线程异步请求本地 Ollama 文本模型，不阻塞监控与分析。
- 输入是结构化局面 + 合法候选列表，不把整帧画面发给模型。
- 输出必须是 JSON，且 choice 必须与规则推荐一致、comment 不超过 50 字；
  任何超时、格式不符或不一致都丢弃，界面继续只显示规则建议。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import urllib.request
from typing import Any

import ollama_util

DEFAULT_MODEL = "qwen2.5:3b-instruct"
DEFAULT_URL = "http://127.0.0.1:11434"
DEFAULT_TIMEOUT = 5.0
MIN_TIMEOUT, MAX_TIMEOUT = 2.0, 20.0
MAX_COMMENT_CHARS = 50

SEAT_NAME = {"self": "你", "left": "左家", "right": "右家", "unknown": "未知", "none": "无"}


def normalize_ollama_url(raw: str | None) -> str:
    """把用户填写的 Ollama 地址规范化为不含 /api 路径的基地址（未填时读环境变量/默认）。"""
    text = raw or os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST") or DEFAULT_URL
    return ollama_util.normalize_ollama_url(text, DEFAULT_URL)


def normalize_timeout(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    return max(MIN_TIMEOUT, min(MAX_TIMEOUT, number))


def candidates_from_advice(advice: dict) -> list[str]:
    """从规则结果中提取合法候选文本（推荐项排第一，去重）。"""
    items: list[str] = []
    rec = (advice or {}).get("recommended") or {}
    if rec.get("text"):
        items.append(str(rec["text"]))
    for alt in (advice or {}).get("alternatives") or []:
        text = str(alt.get("text") or "")
        if text and text not in items:
            items.append(text)
    return items[:6]


def state_signature(state: dict, advice: dict) -> str:
    """局面与规则推荐指纹：用于去重与判定缓存点评是否过期。"""
    payload = {
        "hand": state.get("hand", []),
        "played": state.get("played", {}),
        "counts": state.get("counts", {}),
        "landlord": state.get("landlord", "unknown"),
        "target_seat": state.get("target_seat", "none"),
        "stage": state.get("stage", "play"),
        "own_turn": bool(state.get("own_turn", True)),
        "recommended": (advice.get("recommended") or {}).get("text", ""),
        "alternatives": candidates_from_advice(advice)[1:],
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def build_prompt(state: dict, advice: dict) -> tuple[str, str] | None:
    """构造受限提示词，返回 (prompt, 推荐操作原文)；无推荐时返回 None。"""
    rec = (advice or {}).get("recommended") or {}
    recommended = str(rec.get("text") or "").strip()
    candidates = candidates_from_advice(advice)
    if not recommended or not candidates:
        return None
    hand = " ".join(state.get("hand") or []) or "未知"
    counts = state.get("counts") or {}
    count_text = " / ".join(
        f"{SEAT_NAME.get(seat, seat)} {counts.get(seat) if counts.get(seat) is not None else '?'}"
        for seat in ("self", "left", "right")
    )
    played = state.get("played") or {}
    played_text = "；".join(
        f"{SEAT_NAME.get(seat, seat)}出牌 {' '.join(played.get(seat) or []) or '无'}"
        for seat in ("left", "self", "right")
    )
    target = SEAT_NAME.get(state.get("target_seat", "none"), "未知")
    landlord = SEAT_NAME.get(state.get("landlord", "unknown"), "未知")
    stage = {"play": "出牌", "bidding": "夺权", "waiting": "等待"}.get(state.get("stage"), "未知")
    candidate_lines = "\n".join(f"- {item}" for item in candidates)
    prompt = (
        "你是斗地主策略点评助手。规则引擎已算出全部合法操作，你的任务只是为推荐操作补一句简短点评。\n"
        "硬性要求：choice 必须与【推荐操作】一致（过牌可简写为「放弃」或「不出」）；comment 不超过 50 字；"
        "不得提出候选之外的出牌或牌型，不得解释牌型规则，不得输出 Markdown。\n"
        "只输出一个 JSON 对象，格式：{\"choice\":\"推荐操作原文\",\"comment\":\"一句话点评\"}\n\n"
        f"阶段：{stage}；地主：{landlord}；跟牌目标：{target}\n"
        f"我的手牌：{hand}\n"
        f"剩余牌数：{count_text}\n"
        f"三家可见出牌：{played_text}\n"
        f"推荐操作：{recommended}\n"
        f"合法候选：\n{candidate_lines}\n"
    )
    return prompt, recommended


def _extract_json(text: str) -> dict | None:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.I)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(cleaned[start:end + 1])
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _choice_matches(choice: str, candidates: list[str], recommended: str, action: str | None) -> bool:
    if not choice:
        return False
    if choice == recommended:
        return True
    # 出牌类只接受与推荐完全一致（允许空格写法不同），防止「3 4 5 6 7」被截成「3」也放行。
    if recommended and choice.replace(" ", "") == recommended.replace(" ", ""):
        return True
    # 过牌/核对类允许「放弃 / 不出 / 过牌」等简写，但绝不能夹带具体牌点
    has_card_token = bool(re.search(r"(?:^|\D)(?:[2-9]|10|[AJQK]|大王|小王|王)(?:\D|$)", choice))
    if action == "pass" and not has_card_token and any(
        word in choice for word in ("放弃", "不出", "过牌", "不压", "不要")
    ):
        return True
    if action == "review" and any(word in choice for word in ("核对", "确认", "谨慎")) and not has_card_token:
        return True
    return False


def validate_comment(text: str, candidates: list[str], recommended: str,
                     action: str | None = None) -> str | None:
    """校验模型选择：必须与规则推荐一致（不夹带其它牌型）。"""
    raw = str(text or "")
    if "\n" in raw or "\r" in raw or "**" in raw:
        return None
    cleaned = raw.strip().strip('"').strip()
    if not cleaned or len(cleaned) > MAX_COMMENT_CHARS:
        return None
    return cleaned if _choice_matches(cleaned, candidates, recommended, action) else None


def request_comment(
    state: dict,
    advice: dict,
    model: str = DEFAULT_MODEL,
    url: str | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict | None:
    """同步请求一次短点评（由 CommentAssistant 在后台线程调用）。"""
    built = build_prompt(state, advice)
    if built is None:
        return None
    prompt, recommended = built
    candidates = candidates_from_advice(advice)
    base_url = normalize_ollama_url(url)
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0, "num_predict": 100},
    }
    req = urllib.request.Request(
        f"{base_url}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=normalize_timeout(timeout)) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    parsed = _extract_json(str(data.get("response", "")))
    if not parsed:
        return None
    action = str((advice.get("recommended") or {}).get("action") or "")
    choice = validate_comment(parsed.get("choice"), candidates, recommended, action)
    comment = (parsed.get("comment") or "").strip().strip('"').strip()
    if not choice or not comment or len(comment) > MAX_COMMENT_CHARS or "\n" in comment or "**" in comment:
        return None
    return {"text": comment, "choice": choice, "model": model, "source": "llm"}


class CommentAssistant:
    """后台异步短点评管理器：只保留最新一次任务，旧结果自动作废。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.enabled = False
        self.model = DEFAULT_MODEL
        self.timeout = DEFAULT_TIMEOUT
        self.url = normalize_ollama_url(None)
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._job: tuple[str, dict, dict] | None = None
        self._last_sig: str | None = None
        self._gen = 0
        self._pending = False
        self.latest: dict | None = None
        self.error: str | None = None

    def configure(self, enabled: bool | None = None, model: str | None = None,
                  timeout: float | None = None) -> dict:
        with self._lock:
            if enabled is not None:
                self.enabled = bool(enabled)
            if model is not None and str(model).strip():
                self.model = str(model).strip()
            if timeout is not None:
                self.timeout = normalize_timeout(timeout)
            self._gen += 1
            if not self.enabled:
                self._job = None
                self._pending = False
                self.latest = None
                self.error = None
                self._last_sig = None
            else:
                self._last_sig = None  # 开启或改配置后，下一帧重新生成
                self.latest = None
                self.error = None
            return self.status()

    def reset(self) -> dict:
        """新开一局时清空上一局的点评与去重签名，避免残留点评串局。"""
        with self._lock:
            self._gen += 1
            self._job = None
            self._pending = False
            self._last_sig = None
            self.latest = None
            self.error = None
            return self.status()

    def request(self, state: dict, advice: dict, force: bool = False) -> None:
        """由分析链路调用，立即返回；不阻塞调用线程。"""
        with self._lock:
            if not self.enabled:
                return
            sig = state_signature(state or {}, advice or {})
            if not force and sig == self._last_sig:
                return
            self._last_sig = sig
            self._job = (sig, dict(state or {}), dict(advice or {}))
            self._pending = True
            self._wake.set()
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="ddz-llm-comment", daemon=True)
                self._thread.start()

    def status(self) -> dict:
        with self._lock:
            current = self.latest if (self.latest and self.latest.get("signature") == self._last_sig) else None
            return {
                "enabled": self.enabled,
                "model": self.model,
                "timeout": self.timeout,
                "url": self.url,
                "pending": bool(self._pending and self.enabled),
                "comment": current,
                "error": self.error if self.enabled else None,
            }

    def _run(self) -> None:
        while True:
            self._wake.wait(timeout=5.0)
            self._wake.clear()
            while True:
                with self._lock:
                    job = self._job
                    self._job = None
                    gen = self._gen
                    enabled = self.enabled
                    model, timeout, url = self.model, self.timeout, self.url
                if job is None:
                    break
                sig, state, advice = job
                comment = None
                error = None
                if enabled:
                    try:
                        comment = request_comment(state, advice, model=model, url=url, timeout=timeout)
                    except Exception as exc:  # 模型未启动/超时等，只记录提示，不影响规则建议
                        error = f"本地模型不可用（{type(exc).__name__}），已按规则建议显示"
                with self._lock:
                    if gen != self._gen or not self.enabled:
                        continue  # 配置已变更或已关闭，丢弃旧结果
                    self._pending = False
                    self.error = error
                    if comment:
                        self.latest = {**comment, "signature": sig}
                    elif self.latest and self.latest.get("signature") == sig:
                        self.latest = None

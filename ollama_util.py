"""Ollama 地址规范化：启动器、短点评、视觉辅助与配置工具共用（仅标准库）。

统一规则：
- 空值用默认地址；未写协议时补 http://；去掉尾部斜杠；
- 顺带去掉误填的 /api、/api/generate、/api/tags 后缀。
"""
from __future__ import annotations

import os

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"


def normalize_ollama_url(raw: str | None = None, default: str = DEFAULT_OLLAMA_URL) -> str:
    text = (raw or "").strip()
    if not text:
        text = default
    if not text.startswith(("http://", "https://")):
        text = "http://" + text
    for suffix in ("/api/generate", "/api/tags", "/api"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
    return text.rstrip("/")


def ollama_url_from_env(default: str = DEFAULT_OLLAMA_URL) -> str:
    """读取 OLLAMA_URL / OLLAMA_HOST（都为空时用默认地址）。"""
    return normalize_ollama_url(os.environ.get("OLLAMA_URL") or os.environ.get("OLLAMA_HOST"), default)

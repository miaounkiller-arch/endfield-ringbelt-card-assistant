"""本地 HTTP 服务的请求来源校验（仅标准库）。

两个工具都只监听 127.0.0.1，但浏览器里任何网页都能向 localhost 发请求：
- 跨站 fetch + text/plain 可以不经预检直接 POST JSON → 盲发开始/停止监控、写配置等副作用；
- DNS rebinding 可以让恶意域名解析到 127.0.0.1 并读取响应。

这里统一做三件事：
1. Host 头必须是回环地址或 IP 字面量（rebinding 时 Host 是攻击者域名，直接拒绝）；
2. POST 的 Content-Type 必须是 application/json（跨站简单请求发不出，发得出就会触发预检）；
3. 带 Origin 头的请求必须与 Host 同源。
"""
from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
JSON_CONTENT_TYPE = "application/json"
REJECT_MESSAGE = "拒绝非本地/跨站请求（请通过 http://127.0.0.1 或 http://localhost 访问本工具）。"


def _host_name(header_value: str) -> str:
    """从 Host 头里取出主机名（去掉端口与 IPv6 方括号）。"""
    text = (header_value or "").strip()
    if not text:
        return ""
    if text.startswith("["):
        end = text.find("]")
        return text[1:end].lower() if end > 0 else text.lower()
    if text.count(":") == 1:
        text = text.split(":", 1)[0]
    return text.lower().rstrip(".")


def is_local_hostname(name: str) -> bool:
    if not name:
        return False
    if name in LOOPBACK_HOSTS:
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def drain_body(handler, limit: int = 1024 * 1024) -> None:
    """拒绝请求前把请求体读掉，避免未读数据让连接被 RST、客户端收不到 403 响应。"""
    try:
        length = int(handler.headers.get("Content-Length", "0") or 0)
    except ValueError:
        return
    if 0 < length <= limit:
        try:
            handler.rfile.read(length)
        except OSError:
            pass


def rejection(method: str, headers, bind_host: str = "127.0.0.1") -> str | None:
    """校验一次请求；通过返回 None，否则返回应提示给客户端的原因。"""
    host_name = _host_name(headers.get("Host", ""))
    allowed_names = set(LOOPBACK_HOSTS)
    if bind_host and bind_host not in ("0.0.0.0", "::", ""):
        allowed_names.add(bind_host.lower())
    if host_name and host_name not in allowed_names and not is_local_hostname(host_name):
        return REJECT_MESSAGE
    if method.upper() == "POST":
        content_type = (headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if content_type != JSON_CONTENT_TYPE:
            return "请求必须使用 Content-Type: application/json。"
        origin = (headers.get("Origin") or "").strip()
        if origin:
            parsed = urlsplit(origin)
            origin_host = (parsed.hostname or "").lower()
            if origin.lower() == "null" or (origin_host not in allowed_names and origin_host != host_name):
                return REJECT_MESSAGE
    return None

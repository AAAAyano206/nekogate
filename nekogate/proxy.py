"""反向代理：把请求转发到 upstream，流式回传响应。"""

from __future__ import annotations

import http.client
from urllib.parse import urlsplit

from .errors import BadRequest, UpstreamError, UpstreamTimeout

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
SKIP_REQUEST = HOP_BY_HOP | {"host", "content-length"}
SKIP_RESPONSE = HOP_BY_HOP | {"content-length"}

DEFAULT_TIMEOUT = 60


def _new_upstream(service):
    parsed = urlsplit(service.upstream)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BadRequest("upstream 不合法：%s" % service.upstream)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    base_path = parsed.path.rstrip("/")
    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(parsed.hostname, port, timeout=DEFAULT_TIMEOUT)
    else:
        conn = http.client.HTTPConnection(parsed.hostname, port, timeout=DEFAULT_TIMEOUT)
    return conn, base_path


def target_path(service, gateway_path: str) -> str:
    """把网关路径换算成 upstream 上的路径。"""
    parsed = urlsplit(service.upstream)
    base = parsed.path.rstrip("/")
    if service.strip_prefix:
        rel = gateway_path[len(service.prefix):]
    else:
        rel = gateway_path
    if not rel.startswith("/"):
        rel = "/" + rel
    return base + rel


def forward(service, method: str, path: str, headers, body: bytes):
    """发请求给 upstream，返回 (conn, response)。

    调用方负责读响应体、关闭 conn。
    """
    conn, _ = _new_upstream(service)
    target = target_path(service, path)
    out_headers = {
        key: value
        for key, value in headers.items()
        if key.lower() not in SKIP_REQUEST
    }
    out_headers["X-Neko-Gate-Service"] = service.name
    try:
        conn.request(method, target, body=body or None, headers=out_headers)
        response = conn.getresponse()
    except TimeoutError as exc:
        conn.close()
        raise UpstreamTimeout("上游超时：%s" % service.upstream) from exc
    except (OSError, http.client.HTTPException) as exc:
        conn.close()
        raise UpstreamError("连不上上游 %s：%s" % (service.upstream, exc)) from exc
    return conn, response

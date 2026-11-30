"""反向代理：把请求转发到 upstream，流式回传响应；多个上游按顺序故障转移。"""

from __future__ import annotations

import http.client
from urllib.parse import urlsplit

from .errors import BadRequest, UpstreamError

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


def _connect(url: str, timeout: float = DEFAULT_TIMEOUT):
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BadRequest("上游不合法：%s" % url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if parsed.scheme == "https":
        conn = http.client.HTTPSConnection(parsed.hostname, port, timeout=timeout)
    else:
        conn = http.client.HTTPConnection(parsed.hostname, port, timeout=timeout)
    return conn, parsed.path.rstrip("/")


def _target(base: str, service, gateway_path: str) -> str:
    if service.strip_prefix:
        rel = gateway_path[len(service.prefix):]
    else:
        rel = gateway_path
    if not rel.startswith("/"):
        rel = "/" + rel
    return base + rel


def target_path(service, gateway_path: str) -> str:
    """把网关路径换算成主 upstream 上的路径。"""
    return _target(urlsplit(service.upstream).path.rstrip("/"), service, gateway_path)


def forward(service, method: str, path: str, headers, body: bytes):
    """按顺序尝试所有上游，返回 (conn, response)；全部失败抛 UpstreamError。

    调用方负责读响应体、关闭 conn。
    """
    out_headers = {
        key: value
        for key, value in headers.items()
        if key.lower() not in SKIP_REQUEST
    }
    out_headers["X-Neko-Gate-Service"] = service.name
    errors = []
    for url in service.all_upstreams():
        conn, base = _connect(url)
        try:
            conn.request(method, _target(base, service, path), body=body or None, headers=out_headers)
            response = conn.getresponse()
            return conn, response
        except TimeoutError:
            conn.close()
            errors.append("超时 %s" % url)
        except (OSError, http.client.HTTPException) as exc:
            conn.close()
            errors.append("%s（%s）" % (url, exc))
    raise UpstreamError("所有上游都不可用：%s" % "；".join(errors))

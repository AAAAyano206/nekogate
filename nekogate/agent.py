"""隧道 agent：在设备侧运行，主动连入口并执行转发过来的请求。"""

import base64
import json
import time
import urllib.error
import urllib.request
from collections import OrderedDict


def _http(url, method, headers, data, timeout):
    req = urllib.request.Request(url, data=data, method=method)
    for key, value in (headers or {}).items():
        if key.lower() in ("host", "content-length", "connection", "transfer-encoding"):
            continue
        req.add_header(key, value)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as err:
        body = err.read()
        return err.code, dict(err.headers or {}), body


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def execute(payload, services, timeout=60):
    name = payload.get("service")
    local = services.get(name)
    if not local:
        return {
            "id": payload.get("id"),
            "status": 502,
            "headers": {"Content-Type": "application/json"},
            "body": _b64(json.dumps({"error": "agent 上没有配服务 %s" % name}).encode("utf-8")),
        }
    method = payload.get("method", "GET")
    path = payload.get("path", "/")
    body = base64.b64decode(payload.get("body") or "")
    status, headers, resp_body = _http(
        local.rstrip("/") + path, method, payload.get("headers") or {}, body or None, timeout
    )
    return {
        "id": payload.get("id"),
        "status": status,
        "headers": headers,
        "body": _b64(resp_body),
    }


def run_agent(connect, token, services, poll_timeout=45.0, backoff=2.0, on_event=None):
    base = connect.rstrip("/")
    while True:
        try:
            req = urllib.request.Request(
                base + "/api/v1/agent/poll",
                headers={"X-Neko-Gate-Token": token},
            )
            with urllib.request.urlopen(req, timeout=poll_timeout + 10) as resp:
                if resp.status == 204:
                    continue
                payload = json.loads(resp.read().decode("utf-8") or "{}")
            result = execute(payload, services)
            data = json.dumps(result).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/v1/agent/respond",
                data=data,
                method="POST",
                headers={"X-Neko-Gate-Token": token, "Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=30).read()
        except KeyboardInterrupt:
            break
        except urllib.error.HTTPError as err:
            if on_event:
                on_event("入口返回 HTTP %s" % err.code)
            time.sleep(backoff)
        except Exception as exc:  # noqa: BLE001 - agent 不能因为一次失败就停
            if on_event:
                on_event("连接入口失败：%s" % exc)
            time.sleep(backoff)

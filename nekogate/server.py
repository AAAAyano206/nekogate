"""网关服务器：管理 API、控制台、反向代理。"""

from __future__ import annotations

import base64
import json
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from .audit import AuditStore
from .config import GateConfig
from .devices import DeviceStore
from .errors import (
    BadRequest,
    Forbidden,
    GateError,
    NotFound,
    RateLimited,
    TooLarge,
    Unauthorized,
    UpstreamError,
)
from .health import HealthRegistry, probe
from .policy import PolicyEngine, RateLimiter
from .proxy import SKIP_RESPONSE, forward, target_path
from .tunnel import MAX_AGENT_BODY, AgentHub

MAX_BODY = 256 * 1024 * 1024
CONSOLE = Path(__file__).parent / "static" / "index.html"


class Gateway:
    def __init__(self, config: GateConfig, devices: DeviceStore, audit: AuditStore) -> None:
        self.config = config
        self.devices = devices
        self.audit = audit
        self.policy = PolicyEngine(config)
        self.limiter = RateLimiter(config.rate_limit_requests, config.rate_limit_window)
        self.hub = AgentHub()
        self.health = HealthRegistry()

    def admin_ok(self, token: str) -> bool:
        return bool(token) and token == self.config.admin_token

    def health_check(self, timeout: float = 2.0) -> None:
        for service in self.config.services:
            if not service.enabled:
                continue
            for url in service.all_upstreams():
                ok, detail = probe(url, timeout=timeout)
                self.health.set(service.name, url, ok, detail)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "NekoGate/" + __version__

    def log_message(self, *args) -> None:  # 不往 stderr 刷请求日志
        pass

    def do_GET(self) -> None:
        self._dispatch("GET")

    def do_HEAD(self) -> None:
        self._dispatch("HEAD")

    def do_POST(self) -> None:
        self._dispatch("POST")

    def do_PUT(self) -> None:
        self._dispatch("PUT")

    def do_PATCH(self) -> None:
        self._dispatch("PATCH")

    def do_DELETE(self) -> None:
        self._dispatch("DELETE")

    def do_OPTIONS(self) -> None:
        self._dispatch("OPTIONS")

    # ---- 基础设施 ---------------------------------------------------

    @property
    def gateway(self) -> Gateway:
        return self.server.gateway

    def _dispatch(self, method: str) -> None:
        started = time.monotonic()
        parsed = urlsplit(self.path)
        raw_path = parsed.path
        path = unquote(raw_path)
        device = "-"
        service_name = "-"
        status = 0
        bytes_out = 0
        try:
            status, bytes_out, device, service_name = self._route(
                method, raw_path, path, parsed.query
            )
        except GateError as exc:
            status = exc.status
            self._send_error(exc.status, exc.code, str(exc))
        except Exception as exc:  # pragma: no cover - 兜底
            status = 500
            self._send_error(500, "internal", "网关异常：%s" % exc)
        finally:
            duration = int((time.monotonic() - started) * 1000)
            try:
                self.gateway.audit.record(
                    device, service_name, method, path, status, bytes_out, duration,
                    self.client_address[0],
                )
            except Exception:  # pragma: no cover - 审计失败不影响请求
                pass

    def _route(
        self, method: str, raw_path: str, path: str, raw_query: str
    ) -> Tuple[int, int, str, str]:
        if raw_path in ("/", "/index.html"):
            return self._serve_console()
        if raw_path.startswith("/api/v1/"):
            return self._admin(method, raw_path, raw_query)
        service = self.gateway.config.match(raw_path)
        if service is None:
            raise NotFound("没有这个路径：%s" % path)
        return self._proxy(service, method, raw_path, raw_query)

    def _is_loopback(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _gate_token(self) -> str:
        token = (self.headers.get("X-Neko-Gate-Token") or "").strip()
        if not token:
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer ") and auth[7:].startswith("gate_"):
                token = auth[7:].strip()
        return token

    def _read_body(self, limit: int = MAX_BODY) -> bytes:
        raw = self.headers.get("Content-Length")
        if raw is None:
            return b""
        try:
            length = int(raw)
        except ValueError:
            raise BadRequest("Content-Length 不是整数", code="bad_length")
        if length < 0:
            raise BadRequest("Content-Length 不合法", code="bad_length")
        if length > limit:
            raise TooLarge("请求体超过上限 %d 字节" % limit)
        return self.rfile.read(length) if length else b""

    def _read_json(self) -> Dict:
        body = self._read_body(limit=1024 * 1024)
        if not body:
            return {}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequest("请求体不是合法 JSON：%s" % exc, code="bad_json")
        if not isinstance(payload, dict):
            raise BadRequest("请求体必须是 JSON 对象", code="bad_json")
        return payload

    def _send_empty(self, status: int) -> None:
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_json(self, status: int, payload: Dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, status: int, code: str, message: str) -> None:
        try:
            body = json.dumps(
                {"error": {"code": code, "message": message}}, ensure_ascii=False
            ).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---- 控制台 -----------------------------------------------------

    def _serve_console(self) -> Tuple[int, int, str, str]:
        html = CONSOLE.read_text("utf-8")
        token = self.gateway.config.admin_token if self._is_loopback() else ""
        html = html.replace("__GATE_TOKEN__", token)
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return 200, len(body), "admin" if token else "anonymous", "console"

    # ---- 管理 API ---------------------------------------------------

    def _admin(self, method: str, path: str, raw_query: str) -> Tuple[int, int, str, str]:
        query = {k: v[-1] for k, v in parse_qs(raw_query, keep_blank_values=True).items()}
        api = path[len("/api/v1/"):].strip("/")

        if api == "health" and method == "GET":
            self._send_json(200, {"ok": True, "name": "nekogate", "version": __version__})
            return 200, 0, "-", "admin"

        if method == "GET" and api == "agent/poll":
            device = self.gateway.devices.verify(self._gate_token())
            if device is None:
                raise Unauthorized("agent 需要有效的设备 token")
            payload = self.gateway.hub.poll(device)
            if payload is None:
                self._send_empty(204)
                return 204, 0, device, "agent"
            self._send_json(200, payload)
            return 200, 0, device, "agent"

        if method == "POST" and api == "agent/respond":
            device = self.gateway.devices.verify(self._gate_token())
            if device is None:
                raise Unauthorized("agent 需要有效的设备 token")
            payload = self._read_json()
            if not self.gateway.hub.submit(device, payload):
                raise NotFound("这个请求已经过期了")
            self._send_json(200, {"ok": True})
            return 200, 0, device, "agent"

        if not self.gateway.admin_ok(self._gate_token()):
            raise Unauthorized("管理接口需要 admin token")

        if method == "GET" and api == "services":
            rows = []
            for service in self.gateway.config.services:
                rows.append(service.to_dict())
            self._send_json(200, {"services": rows})
            return 200, 0, "admin", "admin"

        if method == "GET" and api == "devices":
            self._send_json(200, {"devices": self.gateway.devices.list()})
            return 200, 0, "admin", "admin"

        if method == "POST" and api == "devices":
            payload = self._read_json()
            result = self.gateway.devices.add(str(payload.get("name", "")))
            self._send_json(201, result)
            return 201, 0, "admin", "admin"

        if method == "DELETE" and api.startswith("devices/"):
            name = api[len("devices/"):].strip("/")
            self.gateway.devices.revoke(name)
            self._send_json(200, {"revoked": name})
            return 200, 0, "admin", "admin"

        if method == "GET" and api == "audit":
            rows = self.gateway.audit.recent(
                limit=int(query.get("limit", 100)),
                service=query.get("service") or None,
                device=query.get("device") or None,
            )
            self._send_json(200, {"entries": rows})
            return 200, 0, "admin", "admin"

        if method == "GET" and api == "health/services":
            rows = []
            for service in self.gateway.config.services:
                upstreams = []
                for url in service.all_upstreams():
                    state = self.gateway.health.get(service.name, url)
                    upstreams.append({"url": url, **state})
                rows.append({"name": service.name, "enabled": service.enabled, "upstreams": upstreams})
            self._send_json(200, {"services": rows})
            return 200, 0, "admin", "admin"

        if method == "GET" and api == "stats":
            self._send_json(200, self.gateway.audit.stats())
            return 200, 0, "admin", "admin"

        raise NotFound("没有这个管理接口：%s" % api)

    # ---- 反向代理 ---------------------------------------------------

    def _authorize(self, service) -> str:
        if service.auth == "none":
            return "anonymous"
        token = self._gate_token()
        if service.auth == "admin":
            if self.gateway.admin_ok(token):
                return "admin"
            raise Unauthorized("这个服务需要 admin token")
        name = self.gateway.devices.verify(token)
        if name is None:
            raise Unauthorized("设备 token 无效或已吊销")
        return name

    def _proxy(self, service, method: str, path: str, raw_query: str) -> Tuple[int, int, str, str]:
        device = self._authorize(service)
        decoded = unquote(path)
        decision = self.gateway.policy.decide(device, service.name, method, decoded)
        if not decision.allowed:
            raise Forbidden("被访问策略拒绝：%s" % decision.reason)
        if not self.gateway.limiter.allow("%s|%s" % (device, service.name)):
            raise RateLimited("请求太频繁了喵，歇一会儿再来")
        if service.via == "agent":
            return self._proxy_via_agent(service, method, decoded, raw_query, device)
        body = self._read_body()
        request_path = path + ("?" + raw_query if raw_query else "")
        headers = dict(self.headers)
        headers["X-Neko-Gate-Device"] = device
        headers["X-Forwarded-For"] = self.client_address[0]
        conn, response = forward(service, method, request_path, headers, body)
        try:
            self.send_response(response.status)
            length = response.length
            for key, value in response.getheaders():
                if key.lower() in SKIP_RESPONSE:
                    continue
                self.send_header(key, value)
            if length is not None and not response.chunked:
                self.send_header("Content-Length", str(length))
            else:
                self.send_header("Connection", "close")
                self.close_connection = True
            self.end_headers()
            written = 0
            if method != "HEAD":
                while True:
                    chunk = response.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    written += len(chunk)
            return response.status, written, device, service.name
        finally:
            conn.close()


    def _proxy_via_agent(self, service, method, decoded, raw_query, device):
        if not self.gateway.hub.connected(service.agent_device):
            raise UpstreamError("隧道设备 %s 不在线" % service.agent_device)
        body = self._read_body(limit=MAX_AGENT_BODY)
        rel = target_path(service, decoded)
        request_path = rel + ("?" + raw_query if raw_query else "")
        headers = dict(self.headers)
        headers["X-Neko-Gate-Device"] = device
        request = {
            "service": service.name,
            "method": method,
            "path": request_path,
            "headers": headers,
            "body": base64.b64encode(body).decode("ascii"),
        }
        result = self.gateway.hub.forward(service.agent_device, request)
        status = int(result.get("status", 502))
        response_headers = result.get("headers") or {}
        response_body = base64.b64decode(result.get("body") or "")
        self.send_response(status)
        for key, value in response_headers.items():
            if key.lower() in SKIP_RESPONSE:
                continue
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(response_body)))
        self.end_headers()
        if method != "HEAD":
            self.wfile.write(response_body)
        return status, len(response_body), device, service.name


class GatewayServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, handler, gateway: Gateway) -> None:
        super().__init__(address, handler)
        self.gateway = gateway


def make_server(gateway: Gateway, host: str = "127.0.0.1", port: int = 0) -> GatewayServer:
    return GatewayServer((host, port), Handler, gateway)

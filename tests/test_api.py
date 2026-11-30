import http.client
import json
import threading
from pathlib import Path
from urllib.parse import quote

import pytest

from nekogate.audit import AuditStore
from nekogate.config import GateConfig
from nekogate.db import connect, migrate
from nekogate.devices import DeviceStore
from nekogate.server import Gateway, make_server


class UpstreamHandler:
    pass


@pytest.fixture
def gateway(tmp_path):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Echo(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def do_GET(self):
            body = json.dumps(
                {
                    "path": self.path,
                    "device": self.headers.get("X-Neko-Gate-Device"),
                    "auth": self.headers.get("Authorization"),
                }
            ).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Echo)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()

    config = GateConfig(tmp_path)
    token = config.ensure_admin_token()
    config.add_service(
        "open", "http://127.0.0.1:%d" % upstream.server_address[1], auth="none", prefix="/open"
    )
    config.add_service(
        "guarded", "http://127.0.0.1:%d" % upstream.server_address[1], auth="device", prefix="/guarded"
    )
    conn = connect(tmp_path / "gate.db")
    migrate(conn)
    devices = DeviceStore(conn)
    audit = AuditStore(conn)
    gate = Gateway(config, devices, audit)
    server = make_server(gate, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {
        "port": server.server_address[1],
        "token": token,
        "audit": audit,
        "devices": devices,
        "config": config,
        "gateway": gate,
    }
    server.shutdown()
    server.server_close()
    upstream.shutdown()
    upstream.server_close()
    conn.close()


def request(port, method, path, headers=None, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request(method, path, body=body, headers=headers or {})
    response = conn.getresponse()
    data = response.read()
    conn.close()
    return response.status, dict(response.getheaders()), data


def test_health_no_token(gateway):
    status, _, data = request(gateway["port"], "GET", "/api/v1/health")
    assert status == 200
    assert json.loads(data)["ok"] is True


def test_admin_requires_token(gateway):
    status, _, _ = request(gateway["port"], "GET", "/api/v1/services")
    assert status == 401
    status, _, _ = request(
        gateway["port"], "GET", "/api/v1/services", {"X-Neko-Gate-Token": "wrong"}
    )
    assert status == 401


def test_admin_services(gateway):
    status, _, data = request(
        gateway["port"], "GET", "/api/v1/services", {"X-Neko-Gate-Token": gateway["token"]}
    )
    assert status == 200
    names = [s["name"] for s in json.loads(data)["services"]]
    assert names == ["open", "guarded"]


def test_open_service_without_token(gateway):
    status, _, data = request(gateway["port"], "GET", "/open/hello")
    assert status == 200
    payload = json.loads(data)
    assert payload["path"] == "/hello"
    assert payload["device"] == "anonymous"


def test_guarded_service_requires_device(gateway):
    status, _, _ = request(gateway["port"], "GET", "/guarded/x")
    assert status == 401

    token = gateway["devices"].add("laptop")["token"]
    status, _, data = request(
        gateway["port"], "GET", "/guarded/x", {"X-Neko-Gate-Token": token}
    )
    assert status == 200
    assert json.loads(data)["device"] == "laptop"


def test_guarded_service_passes_authorization_upstream(gateway):
    token = gateway["devices"].add("laptop")["token"]
    status, _, data = request(
        gateway["port"],
        "GET",
        "/guarded/x",
        {"X-Neko-Gate-Token": token, "Authorization": "Bearer upstream-secret"},
    )
    assert status == 200
    assert json.loads(data)["auth"] == "Bearer upstream-secret"


def test_device_admin_api(gateway):
    status, _, data = request(
        gateway["port"],
        "POST",
        "/api/v1/devices",
        {"X-Neko-Gate-Token": gateway["token"], "Content-Type": "application/json"},
        json.dumps({"name": "phone"}).encode(),
    )
    assert status == 201
    token = json.loads(data)["token"]
    assert token.startswith("gate_")

    status, _, data = request(
        gateway["port"], "GET", "/api/v1/devices", {"X-Neko-Gate-Token": gateway["token"]}
    )
    assert [d["name"] for d in json.loads(data)["devices"]] == ["phone"]

    status, _, _ = request(
        gateway["port"],
        "DELETE",
        "/api/v1/devices/phone",
        {"X-Neko-Gate-Token": gateway["token"]},
    )
    assert status == 200


def test_audit_records_requests(gateway):
    request(gateway["port"], "GET", "/open/a")
    request(gateway["port"], "GET", "/guarded/a")
    status, _, data = request(
        gateway["port"], "GET", "/api/v1/audit?limit=10", {"X-Neko-Gate-Token": gateway["token"]}
    )
    assert status == 200
    entries = json.loads(data)["entries"]
    assert entries
    paths = [e["path"] for e in entries]
    assert "/open/a" in paths and "/guarded/a" in paths


def test_console_page(gateway):
    status, headers, data = request(gateway["port"], "GET", "/")
    assert status == 200
    assert "Neko Gate" in data.decode()
    assert "__GATE_TOKEN__" not in data.decode()


def test_unknown_path(gateway):
    status, _, _ = request(gateway["port"], "GET", "/nope")
    assert status == 404


def test_chinese_path(gateway):
    token = gateway["devices"].add("laptop")["token"]
    path = "/guarded/" + quote("笔记.md")
    status, _, data = request(gateway["port"], "GET", path, {"X-Neko-Gate-Token": token})
    assert status == 200


def test_policy_deny_rule(gateway):
    from nekogate.config import PolicyRule

    gateway["config"].policy_rules.append(
        PolicyRule(device="*", service="open", path="/open/secret*", action="deny")
    )
    status, _, _ = request(gateway["port"], "GET", "/open/secret/x")
    assert status == 403
    status, _, _ = request(gateway["port"], "GET", "/open/ok")
    assert status == 200


def test_rate_limit_returns_429(gateway):
    gateway["gateway"].limiter.requests = 1
    status, _, _ = request(gateway["port"], "GET", "/open/a")
    assert status == 200
    status, _, _ = request(gateway["port"], "GET", "/open/b")
    assert status == 429

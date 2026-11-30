import base64
import json
import threading
import time
import urllib.request

import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from nekogate.agent import execute
from nekogate.audit import AuditStore
from nekogate.config import GateConfig
from nekogate.db import connect, migrate
from nekogate.devices import DeviceStore
from nekogate.errors import UpstreamError
from nekogate.server import Gateway, make_server
from nekogate.tunnel import AgentHub


def _http(port, path, method="GET", token=None, data=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=data, method=method)
    if token:
        req.add_header("X-Neko-Gate-Token", token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, err.read(), dict(err.headers or {})


class Upstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b"tunnel-ok:" + self.path.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def env(tmp_path):
    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    threading.Thread(target=upstream.serve_forever, daemon=True).start()
    upstream_url = "http://127.0.0.1:%d" % upstream.server_address[1]

    config = GateConfig(tmp_path)
    config.admin_token = "gate_admin"
    config.add_service("cloud", upstream_url, via="agent", agent_device="laptop")
    conn = connect(tmp_path / "gate.db")
    migrate(conn)
    devices = DeviceStore(conn)
    devices.add("laptop", token="gate_agenttoken")
    audit = AuditStore(conn)
    gate = Gateway(config, devices, audit)
    gate.hub.poll_timeout = 1.0
    gate.hub.request_timeout = 10
    server = make_server(gate, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {
        "port": server.server_address[1],
        "services": {"cloud": upstream_url},
        "stop": threading.Event(),
        "gate": gate,
    }
    server.shutdown()
    server.server_close()
    upstream.shutdown()
    upstream.server_close()
    conn.close()


def _fake_agent(base, token, services, stop):
    while not stop.is_set():
        try:
            req = urllib.request.Request(
                base + "/api/v1/agent/poll", headers={"X-Neko-Gate-Token": token}
            )
            with urllib.request.urlopen(req, timeout=30) as resp:
                if resp.status == 204:
                    continue
                payload = json.loads(resp.read().decode("utf-8"))
            result = execute(payload, services)
            data = json.dumps(result).encode("utf-8")
            req = urllib.request.Request(
                base + "/api/v1/agent/respond",
                data=data,
                method="POST",
                headers={"X-Neko-Gate-Token": token, "Content-Type": "application/json"},
            )
            urllib.request.urlopen(req, timeout=10).read()
        except Exception:
            return


def test_hub_forward_roundtrip():
    hub = AgentHub(poll_timeout=0.5)
    seen = {}

    def worker():
        payload = hub.poll("laptop", timeout=3)
        seen.update(payload)
        hub.submit("laptop", {"id": payload["id"], "status": 200, "body": ""})

    thread = threading.Thread(target=worker)
    thread.start()
    result = hub.forward("laptop", {"service": "cloud", "method": "GET", "path": "/x"})
    thread.join(3)
    assert result["status"] == 200
    assert seen["service"] == "cloud"
    assert seen["path"] == "/x"


def test_hub_forward_timeout():
    hub = AgentHub()
    with pytest.raises(UpstreamError):
        hub.forward("laptop", {"service": "cloud", "method": "GET", "path": "/x"}, timeout=0.2)


def test_hub_connected():
    hub = AgentHub(poll_timeout=0.1)
    assert not hub.connected("laptop")
    hub.poll("laptop", timeout=0.1)
    assert hub.connected("laptop")
    assert hub.online() == ["laptop"]


def test_agent_poll_requires_token(env):
    status, body, _ = _http(env["port"], "/api/v1/agent/poll")
    assert status == 401


def test_agent_poll_empty_and_respond(env):
    status, _, _ = _http(env["port"], "/api/v1/agent/poll", token="gate_agenttoken")
    assert status == 204
    payload = {"id": "no-such", "status": 200}
    status, body, _ = _http(
        env["port"],
        "/api/v1/agent/respond",
        method="POST",
        token="gate_agenttoken",
        data=json.dumps(payload).encode(),
    )
    assert status == 404


def test_tunnel_roundtrip(env):
    base = "http://127.0.0.1:%d" % env["port"]
    thread = threading.Thread(
        target=_fake_agent, args=(base, "gate_agenttoken", env["services"], env["stop"])
    )
    thread.start()
    try:
        for _ in range(100):
            if env["gate"].hub.connected("laptop"):
                break
            time.sleep(0.05)
        assert env["gate"].hub.connected("laptop")
        status, body, _ = _http(env["port"], "/cloud/hello", token="gate_agenttoken")
        assert status == 200
        assert body == b"tunnel-ok:/hello"
    finally:
        env["stop"].set()
        thread.join(5)


def test_tunnel_offline_device(env):
    status, body, _ = _http(env["port"], "/cloud/hello", token="gate_agenttoken")
    assert status == 502
    assert "不在线" in body.decode("utf-8")

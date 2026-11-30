import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nekogate.audit import AuditStore
from nekogate.config import GateConfig
from nekogate.db import connect, migrate
from nekogate.devices import DeviceStore
from nekogate.health import HealthChecker, probe
from nekogate.server import Gateway, make_server


class Ok(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = b"backup:" + self.path.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _get(port, path, token=None):
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path))
    if token:
        req.add_header("X-Neko-Gate-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


@pytest.fixture
def env(tmp_path):
    good = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    threading.Thread(target=good.serve_forever, daemon=True).start()
    dead = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
    dead_port = dead.server_address[1]
    dead.server_close()

    config = GateConfig(tmp_path)
    config.admin_token = "gate_admin"
    config.add_service(
        "svc",
        "http://127.0.0.1:%d" % dead_port,
        backups=["http://127.0.0.1:%d" % good.server_address[1]],
    )
    conn = connect(tmp_path / "gate.db")
    migrate(conn)
    devices = DeviceStore(conn)
    devices.add("laptop", token="gate_t")
    gate = Gateway(config, devices, AuditStore(conn))
    server = make_server(gate, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield {
        "port": server.server_address[1],
        "gate": gate,
        "dead_port": dead_port,
        "good_port": good.server_address[1],
    }
    server.shutdown()
    server.server_close()
    good.shutdown()
    good.server_close()
    conn.close()


def test_failover_to_backup(env):
    status, body = _get(env["port"], "/svc/x", token="gate_t")
    assert status == 200
    assert body == b"backup:/x"


def test_probe(env):
    assert probe("http://127.0.0.1:%d" % env["good_port"], timeout=1)[0]
    assert not probe("http://127.0.0.1:%d" % env["dead_port"], timeout=1)[0]


def test_health_check_updates_registry(env):
    env["gate"].health_check(timeout=1)
    dead = env["gate"].health.get("svc", "http://127.0.0.1:%d" % env["dead_port"])
    good = env["gate"].health.get("svc", "http://127.0.0.1:%d" % env["good_port"])
    assert dead["ok"] is False
    assert good["ok"] is True


def test_health_services_api(env):
    env["gate"].health_check(timeout=1)
    status, body = _get(env["port"], "/api/v1/health/services", token="gate_admin")
    assert status == 200
    payload = __import__("json").loads(body)
    service = payload["services"][0]
    assert service["name"] == "svc"
    ups = {item["url"]: item["ok"] for item in service["upstreams"]}
    assert ups["http://127.0.0.1:%d" % env["dead_port"]] is False
    assert ups["http://127.0.0.1:%d" % env["good_port"]] is True


def test_health_checker_thread(env):
    checker = HealthChecker(env["gate"], 1)
    checker.start()
    time.sleep(0.4)
    checker.stop()
    assert env["gate"].health.snapshot()

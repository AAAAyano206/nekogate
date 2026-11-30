import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from nekogate.config import Service
from nekogate.proxy import forward, target_path


class EchoHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        payload = json.dumps(
            {
                "path": self.path,
                "device": self.headers.get("X-Neko-Gate-Device"),
                "service": self.headers.get("X-Neko-Gate-Service"),
                "auth": self.headers.get("Authorization"),
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("X-Upstream", "yes")
        self.end_headers()
        self.wfile.write(payload)

    def do_PUT(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.send_response(201)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def upstream():
    server = ThreadingHTTPServer(("127.0.0.1", 0), EchoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % server.server_address[1]
    server.shutdown()
    server.server_close()


def test_target_path_strip():
    service = Service(name="cloud", upstream="http://127.0.0.1:8787")
    assert target_path(service, "/cloud/a/b") == "/a/b"
    assert target_path(service, "/cloud") == "/"


def test_target_path_keep():
    service = Service(name="cloud", upstream="http://127.0.0.1:8787", strip_prefix=False)
    assert target_path(service, "/cloud/a") == "/cloud/a"


def test_target_path_upstream_base():
    service = Service(name="x", upstream="http://127.0.0.1:8787/base")
    assert target_path(service, "/x/a") == "/base/a"


def test_forward_roundtrip(upstream):
    service = Service(name="cloud", upstream=upstream)
    conn, response = forward(
        service,
        "GET",
        "/cloud/hello?q=1",
        {"Authorization": "Bearer upstream-token", "X-Neko-Gate-Device": "laptop"},
        b"",
    )
    try:
        assert response.status == 200
        data = json.loads(response.read())
        assert data["path"] == "/hello?q=1"
        assert data["device"] == "laptop"
        assert data["service"] == "cloud"
        assert data["auth"] == "Bearer upstream-token"
        assert response.getheader("X-Upstream") == "yes"
    finally:
        conn.close()


def test_forward_body(upstream):
    service = Service(name="cloud", upstream=upstream)
    conn, response = forward(
        service, "PUT", "/cloud/put", {"Content-Length": "5"}, b"hello"
    )
    try:
        assert response.status == 201
        assert response.read() == b"hello"
    finally:
        conn.close()


def test_forward_unreachable():
    from nekogate.errors import UpstreamError

    service = Service(name="dead", upstream="http://127.0.0.1:1")
    with pytest.raises(UpstreamError):
        forward(service, "GET", "/dead/", {}, b"")

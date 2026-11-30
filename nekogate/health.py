"""上游健康检查：后台定期探测，状态只用于展示和排查。"""

import socket
import threading
import time
from urllib.parse import urlsplit


class HealthRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._items = {}

    def set(self, service: str, url: str, ok: bool, detail: str = "") -> None:
        with self._lock:
            self._items[(service, url)] = {
                "ok": bool(ok),
                "checked_at": int(time.time()),
                "detail": detail,
            }

    def get(self, service: str, url: str):
        with self._lock:
            return dict(self._items.get((service, url)) or {})

    def snapshot(self):
        with self._lock:
            return {key: dict(value) for key, value in self._items.items()}


def probe(url: str, timeout: float = 2.0):
    parsed = urlsplit(url)
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((parsed.hostname, port), timeout=timeout):
            return True, ""
    except OSError as exc:
        return False, str(exc)


class HealthChecker(threading.Thread):
    def __init__(self, gateway, interval: float) -> None:
        super().__init__(name="nekogate-health", daemon=True)
        self.gateway = gateway
        self.interval = max(float(interval), 1.0)
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        while not self._stop.is_set():
            try:
                self.gateway.health_check()
            except Exception:  # pragma: no cover - 健康检查不能把进程带崩
                pass
            if self._stop.wait(self.interval):
                break

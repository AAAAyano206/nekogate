"""HTTP 长轮询隧道。

agent 主动出站连接入口（所以不需要公网 IP），入口把要转发的请求放进队列，
agent 轮询取走、执行、再把响应提交回来。全程只用标准库 HTTP。
"""

import queue
import threading
import time
import uuid
from typing import Dict, Optional

from .errors import UpstreamError

MAX_AGENT_BODY = 64 * 1024 * 1024


class AgentHub:
    def __init__(self, poll_timeout: float = 25.0, request_timeout: float = 90.0) -> None:
        self.poll_timeout = poll_timeout
        self.request_timeout = request_timeout
        self._lock = threading.Lock()
        self._queues: Dict[str, queue.Queue] = {}
        self._waiters: Dict[str, threading.Event] = {}
        self._results: Dict[str, dict] = {}
        self._last_seen: Dict[str, float] = {}

    # -- 在线状态 ---------------------------------------------------------
    def _touch(self, device: str) -> None:
        with self._lock:
            self._last_seen[device] = time.time()

    def connected(self, device: str, ttl: float = 90.0) -> bool:
        with self._lock:
            last = self._last_seen.get(device)
        return last is not None and (time.time() - last) <= ttl

    def online(self) -> list:
        with self._lock:
            now = time.time()
            return sorted(
                name for name, last in self._last_seen.items() if now - last <= 90.0
            )

    # -- 队列 -------------------------------------------------------------
    def _queue(self, device: str) -> queue.Queue:
        with self._lock:
            q = self._queues.get(device)
            if q is None:
                q = queue.Queue()
                self._queues[device] = q
            return q

    def poll(self, device: str, timeout: Optional[float] = None) -> Optional[dict]:
        # 长轮询一进来就算在线，不用等它超时返回
        self._touch(device)
        wait = self.poll_timeout if timeout is None else timeout
        try:
            payload = self._queue(device).get(timeout=wait)
        except queue.Empty:
            self._touch(device)
            return None
        self._touch(device)
        return payload

    # -- 请求/响应 --------------------------------------------------------
    def submit(self, device: str, payload: dict) -> bool:
        rid = payload.get("id")
        if not rid:
            raise ValueError("响应缺少 id")
        with self._lock:
            event = self._waiters.get(rid)
        if event is None:
            return False
        with self._lock:
            self._results[rid] = payload
        event.set()
        return True

    def forward(self, device: str, request: dict, timeout: Optional[float] = None) -> dict:
        rid = uuid.uuid4().hex
        event = threading.Event()
        with self._lock:
            self._waiters[rid] = event
        try:
            self._queue(device).put(dict(request, id=rid))
            if not event.wait(self.request_timeout if timeout is None else timeout):
                raise UpstreamError("隧道超时：设备 %s 没有回话" % device)
        finally:
            with self._lock:
                self._waiters.pop(rid, None)
        with self._lock:
            result = self._results.pop(rid, None)
        if result is None:
            raise UpstreamError("隧道响应丢失")
        return result

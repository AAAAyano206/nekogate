"""访问策略：设备 × 服务 × 路径 × 方法，先命中先返回；外加简单的滑动窗口限流。"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Deque, Dict, List

from .config import GateConfig, PolicyRule


@dataclass
class Decision:
    allowed: bool
    reason: str


class PolicyEngine:
    def __init__(self, config: GateConfig) -> None:
        self.config = config

    def decide(self, device: str, service: str, method: str, path: str) -> Decision:
        for index, rule in enumerate(self.config.policy_rules):
            if self._matches(rule, device, service, method, path):
                return Decision(rule.action == "allow", "规则 #%d" % index)
        return Decision(
            self.config.policy_default == "allow",
            "默认策略（%s）" % self.config.policy_default,
        )

    @staticmethod
    def _matches(rule: PolicyRule, device: str, service: str, method: str, path: str) -> bool:
        if rule.device not in ("", "*") and not fnmatchcase(device, rule.device):
            return False
        if rule.service not in ("", "*") and not fnmatchcase(service, rule.service):
            return False
        if rule.path not in ("", "*") and not fnmatchcase(path, rule.path):
            return False
        if rule.methods and method.upper() not in [item.upper() for item in rule.methods]:
            return False
        return True


class RateLimiter:
    """按 key（设备|服务）做滑动窗口计数。requests<=0 表示不限。"""

    def __init__(self, requests: int, window_seconds: int = 60) -> None:
        self.requests = max(0, int(requests))
        self.window = max(1, int(window_seconds))
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        if self.requests <= 0:
            return True
        now = time.monotonic()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.requests:
                return False
            hits.append(now)
            return True

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


def from_config(config: GateConfig) -> tuple:
    engine = PolicyEngine(config)
    limiter = RateLimiter(config.rate_limit_requests, config.rate_limit_window)
    return engine, limiter

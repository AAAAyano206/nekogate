"""网关配置：`<home>/gate.json`，服务注册表与监听地址。"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlsplit

from .errors import BadRequest, Conflict, NotFound

CONFIG_NAME = "gate.json"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9090
ADMIN_PREFIX = "gate_"
AUTH_MODES = ("device", "none", "admin")


def _check_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise BadRequest("上游必须是 http(s)://host:port 形式：%s" % url)


@dataclass
class Service:
    name: str
    upstream: str
    prefix: str = ""
    strip_prefix: bool = True
    auth: str = "device"
    enabled: bool = True
    via: str = "direct"
    agent_device: str = ""
    backups: List[str] = field(default_factory=list)

    def all_upstreams(self) -> List[str]:
        return [self.upstream] + list(self.backups)

    def __post_init__(self) -> None:
        if not self.prefix:
            self.prefix = "/" + self.name
        if not self.prefix.startswith("/"):
            self.prefix = "/" + self.prefix
        self.prefix = self.prefix.rstrip("/") or "/"
        if self.auth not in AUTH_MODES:
            raise BadRequest("auth 只能是 %s" % " / ".join(AUTH_MODES))
        if self.via not in ("direct", "agent"):
            raise BadRequest("via 只能是 direct / agent")
        if self.via == "agent" and not self.agent_device:
            raise BadRequest("via=agent 的服务必须指定 agent_device")

    @classmethod
    def from_dict(cls, raw: Dict) -> "Service":
        return cls(
            name=str(raw["name"]),
            upstream=str(raw["upstream"]),
            prefix=str(raw.get("prefix", "")),
            strip_prefix=bool(raw.get("strip_prefix", True)),
            auth=str(raw.get("auth", "device")),
            enabled=bool(raw.get("enabled", True)),
            via=str(raw.get("via", "direct")),
            agent_device=str(raw.get("agent_device", "")),
            backups=[str(url) for url in (raw.get("backups") or [])],
        )

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "upstream": self.upstream,
            "prefix": self.prefix,
            "strip_prefix": self.strip_prefix,
            "auth": self.auth,
            "enabled": self.enabled,
            "via": self.via,
            "agent_device": self.agent_device,
            "backups": list(self.backups),
        }

    def validate(self) -> None:
        for url in self.all_upstreams():
            _check_url(url)


@dataclass
class PolicyRule:
    """一条策略：device/service/path 用 fnmatch 通配，methods 为空表示全部。"""

    device: str = "*"
    service: str = "*"
    path: str = "*"
    methods: List[str] = field(default_factory=list)
    action: str = "allow"
    note: str = ""

    def __post_init__(self) -> None:
        if self.action not in ("allow", "deny"):
            raise BadRequest("action 只能是 allow / deny")

    @classmethod
    def from_dict(cls, raw: Dict) -> "PolicyRule":
        methods = raw.get("methods") or []
        if isinstance(methods, str):
            methods = [methods]
        return cls(
            device=str(raw.get("device", "*")),
            service=str(raw.get("service", "*")),
            path=str(raw.get("path", "*")),
            methods=[str(item) for item in methods],
            action=str(raw.get("action", "allow")),
            note=str(raw.get("note", "")),
        )

    def to_dict(self) -> Dict:
        return {
            "device": self.device,
            "service": self.service,
            "path": self.path,
            "methods": list(self.methods),
            "action": self.action,
            "note": self.note,
        }


class GateConfig:
    """`gate.json` 的读写。文件不存在时给默认值。"""

    def __init__(self, home: Path) -> None:
        self.home = Path(home)
        self.path = self.home / CONFIG_NAME
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.admin_token = ""
        self.services: List[Service] = []
        self.policy_default = "allow"
        self.policy_rules: List[PolicyRule] = []
        self.rate_limit_requests = 0
        self.rate_limit_window = 60
        self.health_interval = 30
        self.version = 1

    @classmethod
    def load(cls, home: Path) -> "GateConfig":
        cfg = cls(home)
        if cfg.path.exists():
            raw = json.loads(cfg.path.read_text("utf-8"))
            listen = raw.get("listen") or {}
            cfg.host = str(listen.get("host", cfg.host))
            cfg.port = int(listen.get("port", cfg.port))
            cfg.admin_token = str(raw.get("admin_token", cfg.admin_token))
            cfg.version = int(raw.get("version", cfg.version))
            cfg.services = [Service.from_dict(item) for item in raw.get("services", [])]
            policy = raw.get("policy") or {}
            cfg.policy_default = str(policy.get("default", cfg.policy_default))
            cfg.policy_rules = [
                PolicyRule.from_dict(item) for item in policy.get("rules", [])
            ]
            rate = policy.get("rate_limit") or {}
            cfg.rate_limit_requests = int(rate.get("requests", cfg.rate_limit_requests))
            cfg.rate_limit_window = int(rate.get("window_seconds", cfg.rate_limit_window))
            cfg.health_interval = int(raw.get("health_interval", cfg.health_interval))
        return cfg

    def save(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.version,
            "listen": {"host": self.host, "port": self.port},
            "admin_token": self.admin_token,
            "services": [service.to_dict() for service in self.services],
            "policy": {
                "default": self.policy_default,
                "rules": [rule.to_dict() for rule in self.policy_rules],
                "rate_limit": {
                    "requests": self.rate_limit_requests,
                    "window_seconds": self.rate_limit_window,
                },
            },
            "health_interval": self.health_interval,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", "utf-8")
        os.replace(tmp, self.path)

    def ensure_admin_token(self) -> str:
        if not self.admin_token:
            self.admin_token = ADMIN_PREFIX + secrets.token_urlsafe(32)
            self.save()
        return self.admin_token

    # ---- 服务注册表 -------------------------------------------------

    def get_service(self, name: str) -> Service:
        for service in self.services:
            if service.name == name:
                return service
        raise NotFound("没有这个服务：%s" % name)

    def add_service(
        self,
        name: str,
        upstream: str,
        prefix: str = "",
        auth: str = "device",
        strip_prefix: bool = True,
        enabled: bool = True,
        via: str = "direct",
        agent_device: str = "",
        backups: Optional[List[str]] = None,
    ) -> Service:
        if not name or not name.strip():
            raise BadRequest("服务名不能为空")
        if any(s.name == name for s in self.services):
            raise Conflict("服务已存在：%s" % name)
        service = Service(
            name=name.strip(),
            upstream=upstream.strip(),
            prefix=prefix,
            auth=auth,
            strip_prefix=strip_prefix,
            enabled=enabled,
            via=via,
            agent_device=agent_device,
            backups=list(backups or []),
        )
        service.validate()
        for other in self.services:
            if other.prefix == service.prefix:
                raise Conflict("前缀已被占用：%s" % service.prefix)
        self.services.append(service)
        self.save()
        return service

    def remove_service(self, name: str) -> None:
        service = self.get_service(name)
        self.services.remove(service)
        self.save()

    def match(self, path: str) -> Optional[Service]:
        """按最长前缀匹配，要求边界（/a 匹配 /a 与 /a/x，不匹配 /ab）。"""
        best: Optional[Service] = None
        for service in self.services:
            if not service.enabled:
                continue
            prefix = service.prefix
            if path == prefix or path.startswith(prefix + "/"):
                if best is None or len(prefix) > len(best.prefix):
                    best = service
        return best

    # ---- 策略 -------------------------------------------------------

    def add_rule(self, rule: PolicyRule) -> None:
        self.policy_rules.append(rule)
        self.save()

    def remove_rule(self, index: int) -> PolicyRule:
        if index < 0 or index >= len(self.policy_rules):
            raise NotFound("没有这条策略：%d" % index)
        rule = self.policy_rules.pop(index)
        self.save()
        return rule

    def set_policy_default(self, action: str) -> None:
        if action not in ("allow", "deny"):
            raise BadRequest("默认策略只能是 allow / deny")
        self.policy_default = action
        self.save()

    def set_rate_limit(self, requests: int, window: int = 60) -> None:
        if requests < 0 or window <= 0:
            raise BadRequest("限流参数不合法")
        self.rate_limit_requests = requests
        self.rate_limit_window = window
        self.save()

    def bind_url(self) -> str:
        host = self.host
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        return "http://%s:%d" % (host, self.port)

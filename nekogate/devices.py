"""设备身份：每台设备一个 token，库里只存哈希。"""

from __future__ import annotations

import hashlib
import secrets
from typing import Dict, List, Optional

from .db import now
from .errors import BadRequest, Conflict, NotFound

TOKEN_PREFIX = "gate_"


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class DeviceStore:
    def __init__(self, conn) -> None:
        self.conn = conn

    def add(self, name: str, token: Optional[str] = None) -> Dict:
        name = (name or "").strip()
        if not name:
            raise BadRequest("设备名不能为空")
        existing = self.conn.execute(
            "SELECT id FROM devices WHERE name=?", (name,)
        ).fetchone()
        if existing is not None:
            raise Conflict("设备已存在：%s" % name)
        token = token or new_token()
        self.conn.execute(
            "INSERT INTO devices(name, token_hash, created_at, revoked) VALUES(?,?,?,0)",
            (name, hash_token(token), now()),
        )
        return {"name": name, "token": token}

    def ensure(self, name: str, token: str) -> None:
        """幂等注册（启动时用）。"""
        if self.conn.execute("SELECT id FROM devices WHERE name=?", (name,)).fetchone() is None:
            self.add(name, token)

    def verify(self, token: str) -> Optional[str]:
        if not token:
            return None
        row = self.conn.execute(
            "SELECT name FROM devices WHERE token_hash=? AND revoked=0",
            (hash_token(token),),
        ).fetchone()
        if row is None:
            return None
        self.conn.execute(
            "UPDATE devices SET last_seen=? WHERE name=?", (now(), row["name"])
        )
        return str(row["name"])

    def revoke(self, name: str) -> None:
        row = self.conn.execute("SELECT id FROM devices WHERE name=?", (name,)).fetchone()
        if row is None:
            raise NotFound("没有这个设备：%s" % name)
        self.conn.execute("UPDATE devices SET revoked=1 WHERE name=?", (name,))

    def list(self) -> List[Dict]:
        rows = self.conn.execute(
            "SELECT name, created_at, last_seen, revoked FROM devices ORDER BY name"
        )
        return [dict(row) for row in rows]

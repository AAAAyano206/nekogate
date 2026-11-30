"""审计日志：每次经过网关的请求一条记录。"""

from __future__ import annotations

from typing import Dict, List, Optional

from .db import now


class AuditStore:
    def __init__(self, conn) -> None:
        self.conn = conn

    def record(
        self,
        device: str,
        service: str,
        method: str,
        path: str,
        status: int,
        bytes_out: int = 0,
        duration_ms: int = 0,
        remote: str = "",
    ) -> None:
        self.conn.execute(
            "INSERT INTO audit(ts, device, service, method, path, status, bytes_out, duration_ms, remote)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (now(), device, service, method, path, status, bytes_out, duration_ms, remote),
        )

    def recent(
        self,
        limit: int = 100,
        service: Optional[str] = None,
        device: Optional[str] = None,
    ) -> List[Dict]:
        limit = max(1, min(1000, int(limit)))
        sql = "SELECT * FROM audit WHERE 1=1"
        params: List[object] = []
        if service:
            sql += " AND service=?"
            params.append(service)
        if device:
            sql += " AND device=?"
            params.append(device)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = self.conn.execute(sql, params)
        return [dict(row) for row in rows]

    def stats(self) -> Dict:
        total = self.conn.execute("SELECT COUNT(*) AS n FROM audit").fetchone()["n"]
        errors = self.conn.execute(
            "SELECT COUNT(*) AS n FROM audit WHERE status >= 400"
        ).fetchone()["n"]
        today = self.conn.execute(
            "SELECT COUNT(*) AS n FROM audit WHERE ts >= date('now')"
        ).fetchone()["n"]
        by_service = [
            dict(row)
            for row in self.conn.execute(
                "SELECT service, COUNT(*) AS requests,"
                " SUM(CASE WHEN status >= 400 THEN 1 ELSE 0 END) AS errors"
                " FROM audit GROUP BY service ORDER BY requests DESC"
            )
        ]
        return {
            "total": total,
            "errors": errors,
            "today": today,
            "by_service": by_service,
        }

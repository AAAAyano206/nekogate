import pytest

from nekogate.audit import AuditStore
from nekogate.db import connect, migrate


@pytest.fixture
def audit(tmp_path):
    conn = connect(tmp_path / "gate.db")
    migrate(conn)
    yield AuditStore(conn)
    conn.close()


def test_record_and_recent(audit):
    audit.record("laptop", "cloud", "GET", "/cloud/x", 200, 12, 3, "127.0.0.1")
    audit.record("laptop", "cloud", "GET", "/cloud/y", 404, 0, 1, "127.0.0.1")
    rows = audit.recent()
    assert len(rows) == 2
    assert rows[0]["status"] == 404
    assert rows[0]["method"] == "GET"


def test_filter(audit):
    audit.record("a", "cloud", "GET", "/cloud/1", 200)
    audit.record("b", "shelf", "GET", "/shelf/1", 200)
    assert len(audit.recent(service="cloud")) == 1
    assert len(audit.recent(device="b")) == 1


def test_stats(audit):
    audit.record("a", "cloud", "GET", "/cloud/1", 200)
    audit.record("a", "cloud", "GET", "/cloud/2", 500)
    stats = audit.stats()
    assert stats["total"] == 2
    assert stats["errors"] == 1
    assert stats["by_service"][0]["service"] == "cloud"
    assert stats["by_service"][0]["requests"] == 2

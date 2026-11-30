import pytest

from nekogate.db import connect, migrate
from nekogate.devices import DeviceStore
from nekogate.errors import BadRequest, Conflict, NotFound


@pytest.fixture
def store(tmp_path):
    conn = connect(tmp_path / "gate.db")
    migrate(conn)
    yield DeviceStore(conn)
    conn.close()


def test_add_returns_one_time_token(store):
    result = store.add("laptop")
    assert result["name"] == "laptop"
    assert result["token"].startswith("gate_")
    assert store.verify(result["token"]) == "laptop"


def test_duplicate_name(store):
    store.add("laptop")
    with pytest.raises(Conflict):
        store.add("laptop")


def test_empty_name(store):
    with pytest.raises(BadRequest):
        store.add("   ")


def test_revoke(store):
    token = store.add("laptop")["token"]
    store.revoke("laptop")
    assert store.verify(token) is None
    with pytest.raises(NotFound):
        store.revoke("ghost")


def test_bad_token(store):
    assert store.verify("gate_nope") is None
    assert store.verify("") is None


def test_list_has_no_token(store):
    store.add("a")
    store.add("b")
    rows = store.list()
    assert [row["name"] for row in rows] == ["a", "b"]
    assert all("token" not in row for row in rows)


def test_last_seen_updated(store):
    token = store.add("laptop")["token"]
    store.verify(token)
    row = store.list()[0]
    assert row["last_seen"] is not None

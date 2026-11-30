import json
from pathlib import Path

import pytest

from nekogate.config import GateConfig, Service
from nekogate.errors import BadRequest, Conflict, NotFound


def test_default_prefix():
    service = Service(name="cloud", upstream="http://127.0.0.1:8787")
    assert service.prefix == "/cloud"
    assert service.auth == "device"
    assert service.strip_prefix is True


def test_prefix_normalized():
    service = Service(name="x", upstream="http://h:1", prefix="api/")
    assert service.prefix == "/api"


def test_bad_auth():
    with pytest.raises(BadRequest):
        Service(name="x", upstream="http://h:1", auth="nope")


def test_bad_upstream():
    service = Service(name="x", upstream="ftp://h")
    with pytest.raises(BadRequest):
        service.validate()


def test_add_remove(tmp_path):
    config = GateConfig(tmp_path)
    config.add_service("cloud", "http://127.0.0.1:8787")
    assert config.get_service("cloud").prefix == "/cloud"
    with pytest.raises(Conflict):
        config.add_service("cloud", "http://h:1")
    config.remove_service("cloud")
    with pytest.raises(NotFound):
        config.get_service("cloud")


def test_duplicate_prefix(tmp_path):
    config = GateConfig(tmp_path)
    config.add_service("a", "http://h:1")
    with pytest.raises(Conflict):
        config.add_service("b", "http://h:2", prefix="/a")


def test_match_boundary(tmp_path):
    config = GateConfig(tmp_path)
    config.add_service("a", "http://h:1")
    assert config.match("/a").name == "a"
    assert config.match("/a/x").name == "a"
    assert config.match("/ab") is None
    assert config.match("/") is None


def test_match_longest(tmp_path):
    config = GateConfig(tmp_path)
    config.add_service("a", "http://h:1", prefix="/a")
    config.add_service("b", "http://h:2", prefix="/a/b")
    assert config.match("/a/b/c").name == "b"
    assert config.match("/a/x").name == "a"


def test_disabled_not_matched(tmp_path):
    config = GateConfig(tmp_path)
    config.add_service("a", "http://h:1")
    config.services[0].enabled = False
    assert config.match("/a") is None


def test_roundtrip(tmp_path):
    config = GateConfig(tmp_path)
    config.ensure_admin_token()
    config.add_service("cloud", "http://127.0.0.1:8787", auth="none")
    config.save()
    loaded = GateConfig.load(tmp_path)
    assert loaded.admin_token == config.admin_token
    assert loaded.services[0].to_dict() == config.services[0].to_dict()


def test_admin_token_is_gate_prefixed(tmp_path):
    config = GateConfig(tmp_path)
    token = config.ensure_admin_token()
    assert token.startswith("gate_")
    assert len(token) > 20
    assert config.ensure_admin_token() == token

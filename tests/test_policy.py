import pytest

from nekogate.config import GateConfig, PolicyRule
from nekogate.policy import PolicyEngine, RateLimiter


def test_default_allow(tmp_path):
    engine = PolicyEngine(GateConfig(tmp_path))
    assert engine.decide("laptop", "cloud", "GET", "/cloud/x").allowed


def test_deny_rule(tmp_path):
    config = GateConfig(tmp_path)
    config.policy_rules = [PolicyRule(device="phone", service="cloud", action="deny")]
    engine = PolicyEngine(config)
    assert not engine.decide("phone", "cloud", "GET", "/cloud/x").allowed
    assert engine.decide("laptop", "cloud", "GET", "/cloud/x").allowed


def test_method_restriction(tmp_path):
    config = GateConfig(tmp_path)
    config.policy_rules = [
        PolicyRule(service="cloud", path="/cloud/notes/*", methods=["GET"], action="deny")
    ]
    engine = PolicyEngine(config)
    assert not engine.decide("laptop", "cloud", "GET", "/cloud/notes/a").allowed
    assert engine.decide("laptop", "cloud", "PUT", "/cloud/notes/a").allowed


def test_path_glob(tmp_path):
    config = GateConfig(tmp_path)
    config.policy_rules = [PolicyRule(path="/cloud/private/*", action="deny")]
    engine = PolicyEngine(config)
    assert not engine.decide("laptop", "cloud", "GET", "/cloud/private/key").allowed
    assert engine.decide("laptop", "cloud", "GET", "/cloud/public/key").allowed


def test_first_match_wins(tmp_path):
    config = GateConfig(tmp_path)
    config.policy_rules = [
        PolicyRule(device="phone", action="deny"),
        PolicyRule(device="*", action="allow"),
    ]
    engine = PolicyEngine(config)
    decision = engine.decide("phone", "cloud", "GET", "/cloud/x")
    assert not decision.allowed
    assert "规则 #0" in decision.reason
    assert engine.decide("unknown-device", "cloud", "GET", "/cloud/x").allowed


def test_default_deny(tmp_path):
    config = GateConfig(tmp_path)
    config.policy_default = "deny"
    config.policy_rules = [PolicyRule(device="laptop", action="allow")]
    engine = PolicyEngine(config)
    assert engine.decide("laptop", "cloud", "GET", "/cloud/x").allowed
    assert not engine.decide("phone", "cloud", "GET", "/cloud/x").allowed


def test_bad_action():
    with pytest.raises(Exception):
        PolicyRule(action="maybe")


def test_rate_limiter():
    limiter = RateLimiter(requests=2, window_seconds=60)
    assert limiter.allow("laptop|cloud")
    assert limiter.allow("laptop|cloud")
    assert not limiter.allow("laptop|cloud")
    assert limiter.allow("phone|cloud")


def test_rate_limiter_disabled():
    limiter = RateLimiter(0)
    for _ in range(100):
        assert limiter.allow("x")

import json
import os
import subprocess
import sys
from pathlib import Path


def run(home, *args, check=True):
    env = os.environ.copy()
    env["NEKOGATE_HOME"] = str(home)
    proc = subprocess.run(
        [sys.executable, "-m", "nekogate", *args],
        capture_output=True,
        text=True,
        env=env,
    )
    if check and proc.returncode != 0:
        raise AssertionError(
            "命令失败 %s\nstdout:\n%s\nstderr:\n%s" % (args, proc.stdout, proc.stderr)
        )
    return proc


def test_version(tmp_path):
    proc = run(tmp_path, "--version")
    assert "nekogate" in proc.stdout


def test_help_lists_commands(tmp_path):
    proc = run(tmp_path, "--help")
    for word in ("init", "add", "serve", "audit", "check", "dev"):
        assert word in proc.stdout


def test_init_creates_config(tmp_path):
    proc = run(tmp_path, "init")
    assert "admin token" in proc.stdout
    raw = json.loads((tmp_path / "gate.json").read_text())
    assert raw["admin_token"].startswith("gate_")
    assert (tmp_path / "gate.db").exists()


def test_add_ls_rm(tmp_path):
    run(tmp_path, "init")
    run(tmp_path, "add", "cloud", "--upstream", "http://127.0.0.1:8787")
    proc = run(tmp_path, "ls")
    assert "cloud" in proc.stdout
    assert "/cloud" in proc.stdout
    run(tmp_path, "rm", "cloud")
    proc = run(tmp_path, "ls")
    assert "还没有服务" in proc.stdout


def test_dev_add_ls_rm(tmp_path):
    run(tmp_path, "init")
    proc = run(tmp_path, "dev", "add", "laptop")
    assert "gate_" in proc.stdout
    proc = run(tmp_path, "dev", "ls")
    assert "laptop" in proc.stdout
    run(tmp_path, "dev", "rm", "laptop")
    proc = run(tmp_path, "dev", "ls")
    assert "已吊销" in proc.stdout


def test_duplicate_service_fails(tmp_path):
    run(tmp_path, "init")
    run(tmp_path, "add", "cloud", "--upstream", "http://127.0.0.1:8787")
    proc = run(
        tmp_path, "add", "cloud", "--upstream", "http://127.0.0.1:8787", check=False
    )
    assert proc.returncode == 1
    assert "错误" in proc.stderr


def test_token_command(tmp_path):
    run(tmp_path, "init")
    proc = run(tmp_path, "token")
    assert proc.stdout.strip().startswith("gate_")


def test_check_unreachable(tmp_path):
    run(tmp_path, "init")
    run(tmp_path, "add", "dead", "--upstream", "http://127.0.0.1:1")
    proc = run(tmp_path, "check", check=False)
    assert proc.returncode == 1
    assert "失败" in proc.stdout


def test_policy_commands(tmp_path):
    run(tmp_path, "init")
    run(tmp_path, "policy", "add", "--device", "laptop", "--service", "cloud", "--action", "deny")
    proc = run(tmp_path, "policy", "ls")
    assert "laptop" in proc.stdout and "deny" in proc.stdout
    run(tmp_path, "policy", "default", "deny")
    proc = run(tmp_path, "policy", "ls")
    assert "默认策略：deny" in proc.stdout
    run(tmp_path, "policy", "limit", "--requests", "10", "--window", "30")
    proc = run(tmp_path, "policy", "ls")
    assert "每 30 秒最多 10 次" in proc.stdout
    run(tmp_path, "policy", "rm", "0")
    proc = run(tmp_path, "policy", "ls")
    assert "还没有策略规则" in proc.stdout


def test_add_agent_service(tmp_path):
    run(tmp_path, "init")
    proc = run(
        tmp_path,
        "add",
        "cloud",
        "--upstream",
        "http://127.0.0.1:8787",
        "--via",
        "agent",
        "--agent-device",
        "laptop",
    )
    assert "隧道" in proc.stdout and "laptop" in proc.stdout


def test_add_agent_requires_device(tmp_path):
    run(tmp_path, "init")
    proc = run(
        tmp_path,
        "add",
        "cloud",
        "--upstream",
        "http://127.0.0.1:8787",
        "--via",
        "agent",
        check=False,
    )
    assert proc.returncode == 1
    assert "agent-device" in proc.stderr


def test_add_backup(tmp_path):
    run(tmp_path, "init")
    proc = run(
        tmp_path,
        "add",
        "cloud",
        "--upstream",
        "http://127.0.0.1:8787",
        "--backup",
        "http://127.0.0.1:8788",
    )
    assert "备用" in proc.stdout

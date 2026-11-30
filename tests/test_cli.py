import subprocess
import sys


def test_version():
    out = subprocess.run(
        [sys.executable, "-m", "nekogate", "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "nekogate 0.1.0" in out.stdout


def test_runs():
    out = subprocess.run(
        [sys.executable, "-m", "nekogate"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "就绪" in out.stdout

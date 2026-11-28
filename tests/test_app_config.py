"""Test cấu hình: thiếu FLASK_SECRET_KEY thì app từ chối khởi động khi FLASK_DEBUG=0."""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _import_app(*, debug: str | None, secret: str | None) -> subprocess.CompletedProcess:
    """Chạy ``import app`` trong tiến trình mới với môi trường chỉ định."""
    env = os.environ.copy()
    env.pop("FLASK_SECRET_KEY", None)
    env.pop("FLASK_DEBUG", None)
    if debug is not None:
        env["FLASK_DEBUG"] = debug
    if secret is not None:
        env["FLASK_SECRET_KEY"] = secret
    return subprocess.run(
        [sys.executable, "-c", "import app"],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_refuses_to_start_without_secret_in_production():
    proc = _import_app(debug="0", secret=None)
    assert proc.returncode != 0, "app phải từ chối khởi động khi thiếu FLASK_SECRET_KEY"
    assert "FLASK_SECRET_KEY" in proc.stderr
    assert "FLASK_DEBUG=0" in proc.stderr


def test_starts_with_secret_in_production():
    proc = _import_app(debug="0", secret="khoa-that-ngau-nhien-123")
    assert proc.returncode == 0, proc.stderr


def test_starts_without_secret_in_debug_mode():
    """Chế độ dev (FLASK_DEBUG=1) vẫn chạy được để không chặn người mới cài đặt."""
    proc = _import_app(debug="1", secret=None)
    assert proc.returncode == 0, proc.stderr


def test_starts_without_secret_when_debug_not_set():
    """Mặc định FLASK_DEBUG=1 (dev) — thiếu khoá vẫn chạy, có cảnh báo."""
    proc = _import_app(debug=None, secret=None)
    assert proc.returncode == 0, proc.stderr
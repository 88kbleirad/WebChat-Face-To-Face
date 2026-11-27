"""Test chốt an toàn: bộ test PHẢI từ chối chạy trên database thật ai_chat_personal."""
import os
import subprocess
import sys

from conftest import REPO_ROOT


def test_refuses_to_run_on_production_database():
    """DB_NAME=ai_chat_personal -> pytest dừng ngay, không chạm database thật."""
    env = {**os.environ, "DB_NAME": "ai_chat_personal"}
    proc = subprocess.run(
        [
            sys.executable, "-m", "pytest", "tests/test_schema.py",
            "-p", "no:cacheprovider", "-q", "--no-header",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120, check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode != 0, "phải dừng, không được chạy trên DB thật"
    assert "CẤM" in out
    assert "ai_chat_personal_test" in out

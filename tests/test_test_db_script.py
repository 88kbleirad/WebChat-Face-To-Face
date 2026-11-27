"""Test test_db.py (script kiểm thử thủ công) chạy đúng trên database test."""

import os
import subprocess
import sys

from conftest import REPO_ROOT, TEST_DB, count_rows


def test_test_db_script_runs_and_writes_expected_rows():
    env = {**os.environ, "DB_NAME": TEST_DB}
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "test_db.py")],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=180, check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    assert "[OK]" in proc.stdout
    assert "friend_requests" in proc.stdout
    assert "messages" in proc.stdout
    assert "chat_states" in proc.stdout
    assert "typing_state" in proc.stdout
    assert "Hộp thư" in proc.stdout
    assert "Kích thước các bảng" in proc.stdout

    assert count_rows("users") == 2
    assert count_rows("friend_requests") == 1
    assert count_rows("messages") == 2  # 1 tin + 1 tin trả lời
    assert count_rows("chat_states") == 1
    assert count_rows("typing_state") == 1

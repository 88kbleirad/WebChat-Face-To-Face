"""Test test_db.py (script kiểm thử thủ công) chạy đúng trên database test."""
import os
import subprocess
import sys

from conftest import REPO_ROOT, TEST_DB, _admin_connect


def _counts():
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.conversations")
            conv = cur.fetchone()[0]
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.api_logs")
            api = cur.fetchone()[0]
            cur.execute(f"SELECT total_tokens FROM `{TEST_DB}`.api_logs ORDER BY id DESC LIMIT 1")
            total = cur.fetchone()
        return conv, api, (total[0] if total else None)
    finally:
        conn.close()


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
    assert "api_logs" in proc.stdout
    assert "total_tokens" in proc.stdout
    assert "200" in proc.stdout  # 120 + 80

    conv, api, total = _counts()
    assert conv == 1
    assert api == 1
    assert total == 200

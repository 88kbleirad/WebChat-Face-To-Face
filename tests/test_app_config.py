"""Test cấu hình bảo mật: khoá phiên, chế độ debug, cookie, giới hạn thân request.

Quy tắc mới: app KHÔNG từ chối khởi động khi thiếu khoá yếu — nó sinh khoá ngẫu nhiên cho
tiến trình này và ghi cảnh báo (đăng nhập cũ bị mất khi khởi động lại). Chế độ dev chỉ bật
khi đặt rõ ``FLASK_DEBUG=1``.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STRONG_KEY = "khoa-that-ngau-nhien-123"


def _run(code: str, *, debug: str | None = None, secret: str | None = None,
         secure: str | None = None) -> subprocess.CompletedProcess:
    """Chạy ``code`` trong tiến trình mới với môi trường chỉ định."""
    env = os.environ.copy()
    for name in ("FLASK_SECRET_KEY", "FLASK_DEBUG", "SESSION_COOKIE_SECURE"):
        env.pop(name, None)
    if debug is not None:
        env["FLASK_DEBUG"] = debug
    if secret is not None:
        env["FLASK_SECRET_KEY"] = secret
    if secure is not None:
        env["SESSION_COOKIE_SECURE"] = secure
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_import_app(*args, **kwargs):
    """Chỉ cần import thành công (mọi ca dưới đây đều chạy qua hàm này)."""
    proc = _run("import app", **kwargs)
    assert proc.returncode == 0, proc.stderr


def test_missing_weak_or_short_secret_is_replaced_with_a_random_key():
    for secret in (None, "ngan", "doi-secret-key-nay-trong-file-env"):
        proc = _run("import app; print(len(app.app.secret_key))", debug="0", secret=secret)
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip().splitlines()[-1] == "64", (secret, proc.stdout)
        # cảnh báo nói rõ chuyện gì xảy ra với phiên đăng nhập
        assert "FLASK_SECRET_KEY" in proc.stderr
        assert "ngẫu nhiên" in proc.stderr


def test_strong_secret_is_used_as_is():
    proc = _run("import app; print(app.app.secret_key)", debug="0", secret=STRONG_KEY)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == STRONG_KEY
    assert "FLASK_SECRET_KEY" not in proc.stderr


def test_debug_mode_defaults_to_off():
    proc = _run("import app; print(app.DEBUG_MODE)")
    assert proc.stdout.strip().splitlines()[-1] == "False"

    proc = _run("import app; print(app.DEBUG_MODE)", debug="1")
    assert proc.stdout.strip().splitlines()[-1] == "True"


def test_session_cookie_secure_reads_environment():
    proc = _run("import app; print(app.app.config['SESSION_COOKIE_SECURE'])", secure="1")
    assert proc.stdout.strip().splitlines()[-1] == "True"

    proc = _run("import app; print(app.app.config['SESSION_COOKIE_SECURE'])")
    assert proc.stdout.strip().splitlines()[-1] == "False"


def test_max_content_length_is_256_kb():
    proc = _run("import app; print(app.MAX_CONTENT_LENGTH, app.app.config['MAX_CONTENT_LENGTH'])")
    assert proc.stdout.strip().splitlines()[-1] == "262144 262144"
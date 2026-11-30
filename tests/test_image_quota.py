"""Hạn mức dung lượng ảnh theo từng người — test này ĐỎ khi chưa có trần.

Trần cấu hình bằng ``IMAGE_QUOTA_MB`` (số nguyên MB, mặc định 100) để test dùng ảnh nhỏ.
Đo thật trên HEAD trước khi có trần: một tài khoản gửi liên tục nhận 29 ảnh 4 MiB = 116,0 MiB
rồi ảnh thứ 30 mới bị chặn bởi hạn mức *tần suất* (30 ảnh/5 phút) — không có trần tổng nào.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import app as webapp
import db
from conftest import count_rows
from test_images import PNG, _csrf, _login, _pair, _upload

MB = 1024 * 1024
CHUNK = PNG + b"\x00" * (400 * 1024)  # ~400 KiB


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture()
def quota(monkeypatch):
    """Trần 1 MiB cho test (mặc định thật là 100 MiB)."""
    monkeypatch.setenv("IMAGE_QUOTA_MB", "1")
    return MB


def _files(upload_dir: Path) -> list[Path]:
    return [p for p in upload_dir.rglob("*") if p.is_file()]


def test_uploads_over_the_user_quota_are_rejected(client, upload_dir, quota):
    """Hai ảnh 400 KiB vừa 1 MiB; ảnh thứ ba bị 413 và KHÔNG ghi tệp/hàng nào.

    (Trên HEAD không có trần: ảnh thứ ba trả 201 ⇒ test này đỏ.)
    """
    _, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302

    for index in (1, 2):
        resp = _upload(client, binh["id"], CHUNK)
        assert resp.status_code == 201, f"ảnh {index}: {resp.get_data(as_text=True)[:200]}"

    third = _upload(client, binh["id"], CHUNK)
    assert third.status_code == 413, third.get_data(as_text=True)[:200]
    assert "dung lượng" in third.get_json()["error"]
    assert len(_files(upload_dir)) == 2, "ảnh bị từ chối vẫn ghi ra đĩa"
    assert count_rows("message_attachments") == 2


def test_quota_is_per_user_not_global(client, upload_dir, quota):
    """A hết hạn mức không ảnh hưởng B."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    for _ in range(2):
        assert _upload(client, binh["id"], CHUNK).status_code == 201
    assert _upload(client, binh["id"], CHUNK).status_code == 413
    assert db.image_storage_bytes(an["id"]) == 2 * len(CHUNK)

    client_b = webapp.app.test_client()  # phiên riêng: đăng nhập lại trên client đang có phiên bị redirect
    assert _login(client_b, "b@example.com").status_code == 302
    ok = _upload(client_b, an["id"], CHUNK)
    assert ok.status_code == 201, ok.get_data(as_text=True)[:200]
    assert db.image_storage_bytes(binh["id"]) == len(CHUNK)


def test_recall_frees_quota_again(client, upload_dir, quota):
    """Thu hồi một ảnh trả lại dung lượng cho người gửi."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    first = _upload(client, binh["id"], CHUNK)
    assert first.status_code == 201
    assert _upload(client, binh["id"], CHUNK).status_code == 201
    assert _upload(client, binh["id"], CHUNK).status_code == 413

    message_id = first.get_json()["message"]["id"]
    removed = client.delete(
        f"/api/messages/{binh['id']}/{message_id}",
        headers={"X-CSRF-Token": _csrf(client, "/"), "Accept": "application/json"},
    )
    assert removed.status_code in (200, 204), removed.get_data(as_text=True)[:200]
    assert db.image_storage_bytes(an["id"]) == len(CHUNK), "thu hồi chưa trả lại dung lượng"

    again = _upload(client, binh["id"], CHUNK)
    assert again.status_code == 201, again.get_data(as_text=True)[:200]
    assert db.image_storage_bytes(an["id"]) == 2 * len(CHUNK)


def test_quota_allows_filling_up_to_the_limit_and_blocks_beyond_it(client, upload_dir, quota):
    """Đúng bằng trần thì cho qua; vượt một chút thì 413."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    for _ in range(2):
        assert _upload(client, binh["id"], CHUNK).status_code == 201

    small = PNG + b"\x00" * (200 * 1024)  # ~200 KiB → tổng 1000 KiB < 1 MiB
    exact = _upload(client, binh["id"], small)
    assert exact.status_code == 201, exact.get_data(as_text=True)[:200]
    used = db.image_storage_bytes(an["id"])
    assert used == 2 * len(CHUNK) + len(small) <= quota

    over = _upload(client, binh["id"], PNG + b"\x00" * (100 * 1024))  # 1100 KiB > 1 MiB
    assert over.status_code == 413, over.get_data(as_text=True)[:200]
    assert db.image_storage_bytes(an["id"]) == used, "lần vượt trần vẫn ghi thêm dung lượng"

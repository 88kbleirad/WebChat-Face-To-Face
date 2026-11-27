"""Test tầng người dùng: tạo tài khoản, chuẩn hoá email, lưu hồ sơ."""

import pytest
from conftest import make_user
from werkzeug.security import check_password_hash, generate_password_hash

import db


def test_create_user_normalizes_email_and_stores_hash():
    user_id = db.create_user("  An@Example.com ", generate_password_hash("matkhau123"), "  Nguyễn Văn An ")

    assert user_id > 0
    user = db.get_user_by_email("an@example.com")
    assert user is not None
    assert user["id"] == user_id
    assert user["email"] == "an@example.com"  # hạ chữ thường + cắt khoảng trắng
    assert user["full_name"] == "Nguyễn Văn An"
    assert user["password_hash"] != "matkhau123"  # không lưu mật khẩu thô
    assert check_password_hash(user["password_hash"], "matkhau123")
    assert user["is_onboarded"] == 0  # chưa khai báo hồ sơ


def test_create_user_rejects_duplicate_email():
    db.create_user("an@example.com", "hash", "An")
    with pytest.raises(ValueError, match="đã được đăng ký"):
        db.create_user("AN@example.com", "hash", "An lần hai")


@pytest.mark.parametrize(
    "email",
    ["khong-co-a-cong", "a@b", "a b@example.com", "", "an@example.", "  ", None, 123],
)
def test_create_user_rejects_invalid_email(email):
    with pytest.raises(ValueError):
        db.create_user(email, "hash", "An")


@pytest.mark.parametrize("name", ["", "   ", None, "x" * (db.MAX_NAME_LEN + 1)])
def test_create_user_rejects_invalid_full_name(name):
    with pytest.raises(ValueError):
        db.create_user("an@example.com", "hash", name)


def test_create_user_rejects_too_long_password_hash():
    with pytest.raises(ValueError, match="password_hash"):
        db.create_user("an@example.com", "h" * (db.MAX_PASSWORD_HASH_LEN + 1), "An")


def test_get_user_never_returns_password_hash():
    user = make_user("an@example.com", "Nguyễn Văn An")
    stored = db.get_user(user["id"])
    assert stored is not None
    assert "password_hash" not in stored
    assert "email" not in stored
    assert stored["is_onboarded"] == 1


def test_get_user_and_get_user_by_email_return_none_when_missing():
    assert db.get_user(999) is None
    assert db.get_user_by_email("khong-ai@example.com") is None


def test_get_user_rejects_invalid_id():
    with pytest.raises(ValueError):
        db.get_user(0)


def test_save_onboarding_updates_profile_and_flag():
    user_id = db.create_user("an@example.com", "hash", "An")
    db.save_onboarding(
        user_id,
        full_name="Nguyễn Văn An",
        bio="Thích đọc sách",
        location="Đà Nẵng",
        native_language="Vietnamese",
        learning_language="English",
        profile_pic="https://example.com/a.png",
    )

    user = db.get_user(user_id)
    assert user is not None
    assert user["is_onboarded"] == 1
    assert user["bio"] == "Thích đọc sách"
    assert user["native_language"] == "Vietnamese"
    assert user["learning_language"] == "English"
    assert user["profile_pic"] == "https://example.com/a.png"


def test_save_onboarding_stores_null_for_empty_optional_fields():
    user_id = db.create_user("an@example.com", "hash", "An")
    db.save_onboarding(
        user_id,
        full_name="An",
        bio="   ",
        location="",
        native_language="Vietnamese",
        learning_language="English",
    )
    user = db.get_user(user_id)
    assert user is not None
    assert user["bio"] is None
    assert user["location"] is None
    assert user["profile_pic"] is None


def test_save_onboarding_unknown_user_raises():
    with pytest.raises(ValueError, match="Không tìm thấy người dùng"):
        db.save_onboarding(999, full_name="An")


def test_touch_last_seen_sets_timestamp():
    user = make_user("an@example.com")
    assert user["last_seen_at"] is None
    db.touch_last_seen(user["id"])
    updated = db.get_user(user["id"])
    assert updated is not None
    assert updated["last_seen_at"] is not None


def test_update_password_and_read_hash():
    user = make_user("an@example.com", "Nguyễn Văn An", password="matkhau123")
    stored = db.get_password_hash(user["id"])
    assert stored is not None
    assert check_password_hash(stored, "matkhau123")

    new_hash = generate_password_hash("matkhaumoi123")
    db.update_password(user["id"], new_hash)

    assert db.get_password_hash(user["id"]) == new_hash
    assert check_password_hash(db.get_password_hash(user["id"]), "matkhaumoi123")
    assert not check_password_hash(db.get_password_hash(user["id"]), "matkhau123")

    with pytest.raises(ValueError, match="Không tìm thấy người dùng"):
        db.update_password(999, new_hash)
    assert db.get_password_hash(999) is None

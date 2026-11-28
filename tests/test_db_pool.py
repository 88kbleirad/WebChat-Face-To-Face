"""Test pool kết nối MySQL: tái sử dụng connection, giới hạn kích thước, hợp đồng lỗi giữ nguyên."""

import pytest

import db


def test_connections_come_from_one_shared_pool():
    with db.connection_scope() as first:
        pool_name = first.pool_name
    with db.connection_scope() as second:
        assert second.pool_name == pool_name
    assert len(db._pools) == 1, "cấu hình không đổi thì chỉ được có một pool"


def test_connections_are_reused_across_calls():
    ids = set()
    for _ in range(db.POOL_SIZE * 4):
        with db.connection_scope() as conn:
            ids.add(conn.connection_id)
    assert len(ids) <= db.POOL_SIZE, f"pool mở quá nhiều connection: {ids}"


def test_pool_is_created_only_when_config_changes(monkeypatch):
    with db.connection_scope():
        pass
    pools_before = len(db._pools)

    monkeypatch.setenv("DB_NAME", "khong_ton_tai_xyz")
    with pytest.raises(db.DatabaseConnectionError):
        db.get_connection()
    assert len(db._pools) == pools_before, "pool tạo lỗi không được lưu lại"


def test_pool_exhaustion_raises_database_connection_error(monkeypatch):
    monkeypatch.setattr(db, "POOL_SIZE", 1)
    monkeypatch.setattr(db, "POOL_WAIT_ATTEMPTS", 2)
    monkeypatch.setattr(db, "POOL_WAIT_SECONDS", 0.01)
    saved_pools = dict(db._pools)
    db._pools.clear()
    try:
        held = db.get_connection()
        with pytest.raises(db.DatabaseConnectionError, match="pool"):
            db.get_connection()

        held.close()  # trả về pool -> dùng lại được
        again = db.get_connection()
        assert again.is_connected()
        again.close()
    finally:
        db._pools.clear()
        db._pools.update(saved_pools)

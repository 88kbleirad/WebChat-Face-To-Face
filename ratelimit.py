"""Giới hạn tần suất trong RAM cho một tiến trình Flask.

Mỗi khoá (ví dụ ``login:1.2.3.4:an@example.com``) giữ mốc thời gian của các lần gọi còn
nằm trong cửa sổ — cửa sổ trượt, không phải bộ đếm cố định, nên hết hạn là dùng lại được
ngay chứ không phải chờ hết khung.

Mọi thao tác đi qua một ``threading.Lock`` vì Flask phục vụ nhiều request song song trong
cùng tiến trình. Bộ nhớ bị chặn trên: tối đa ``MAX_KEYS`` khoá, quá thì bỏ khoá **ít được
chạm tới nhất** — kẻ tấn công đổi email/IP liên tục không làm phình bộ nhớ.

Giới hạn nằm trong RAM của **một** tiến trình: chạy nhiều worker thì mỗi worker đếm riêng
(giới hạn thực tế nhân theo số worker). Cần chia sẻ giữa các tiến trình thì phải dùng
Redis — xem README.
"""
from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections import deque
from typing import Callable, Deque

MAX_KEYS = 50_000


class RateLimiter:
    """Cửa sổ trượt theo từng khoá, an toàn khi nhiều luồng cùng gọi."""

    def __init__(self, max_keys: int = MAX_KEYS, clock: Callable[[], float] = time.monotonic) -> None:
        self._lock = threading.Lock()
        self._events: "OrderedDict[str, Deque[float]]" = OrderedDict()
        self._max_keys = max_keys
        self._clock = clock

    # ------------------------------------------------------------------ #
    # Nội bộ (đã giữ lock)
    # ------------------------------------------------------------------ #
    @staticmethod
    def _prune(stamps: Deque[float], now: float, window: float) -> None:
        """Bỏ các mốc đã ra khỏi cửa sổ (giữ nguyên thứ tự tăng dần)."""
        while stamps and now - stamps[0] >= window:
            stamps.popleft()

    @staticmethod
    def _retry(stamps: Deque[float], now: float, window: float) -> int:
        """Số giây phải chờ để có chỗ trống (làm tròn lên, tối thiểu 1)."""
        if not stamps:
            return 0
        return max(1, math.ceil(stamps[0] + window - now))

    def _bucket(self, key: str) -> Deque[float]:
        stamps = self._events.get(key)
        if stamps is None:
            if len(self._events) >= self._max_keys:
                self._events.popitem(last=False)  # bỏ khoá ít được chạm tới nhất
            stamps = self._events[key] = deque()
        else:
            self._events.move_to_end(key)
        return stamps

    def _allow_locked(self, key: str, limit: int, window: float, now: float) -> tuple[bool, int, Deque[float] | None]:
        """Kiểm tra lượt mà không ghi nhận; trả kèm bucket đã dọn (None nếu khoá mới)."""
        stamps = self._events.get(key)
        if stamps is None:
            return True, 0, None
        self._prune(stamps, now, window)
        self._events.move_to_end(key)
        if len(stamps) >= limit:
            return False, self._retry(stamps, now, window), stamps
        return True, 0, stamps

    # ------------------------------------------------------------------ #
    # Công khai
    # ------------------------------------------------------------------ #
    def allow(self, key: str, limit: int, window: float) -> tuple[bool, int]:
        """Còn lượt không (KHÔNG ghi nhận lần gọi).

        Returns:
            ``(ok, retry_after)`` — ``retry_after`` là số giây phải chờ khi ``ok`` sai.
        """
        with self._lock:
            ok, retry, _stamps = self._allow_locked(key, limit, window, self._clock())
        return ok, retry

    def hit(self, key: str, limit: int, window: float) -> tuple[bool, int]:
        """Như :meth:`allow` nhưng ghi nhận luôn lần gọi khi còn lượt (dùng cho route)."""
        with self._lock:
            now = self._clock()
            ok, retry, stamps = self._allow_locked(key, limit, window, now)
            if not ok:
                return False, retry
            if stamps is None:
                stamps = self._bucket(key)
            stamps.append(now)
            return True, 0

    def record(self, key: str, window: float) -> None:
        """Ghi một lần gọi vào khoá, bỏ các mốc đã hết hạn."""
        with self._lock:
            now = self._clock()
            stamps = self._bucket(key)
            self._prune(stamps, now, window)
            stamps.append(now)

    def retry_after(self, key: str, window: float) -> int:
        """Số giây cho tới khi khoá hết bị chặn (0 nếu đang rảnh)."""
        with self._lock:
            stamps = self._events.get(key)
            if not stamps:
                return 0
            self._prune(stamps, self._clock(), window)
            return self._retry(stamps, self._clock(), window) if stamps else 0

    def clear(self, key: str) -> None:
        """Xoá bộ đếm của một khoá (ví dụ đăng nhập đúng)."""
        with self._lock:
            self._events.pop(key, None)

    def reset(self) -> None:
        """Xoá toàn bộ (test dùng để cách ly các ca)."""
        with self._lock:
            self._events.clear()

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)


#: Bộ đếm dùng chung của tiến trình (app.py dùng, test reset mỗi ca).
LIMITER = RateLimiter()
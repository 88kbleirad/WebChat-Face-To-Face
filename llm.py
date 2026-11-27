"""Tầng gọi mô hình ngôn ngữ lớn (LLM) cho WebChat AI.

Provider chọn qua biến môi trường LLM_PROVIDER:
- ``mock``   : trả lời giả lập, chạy offline (mặc định — dùng khi demo/bảo vệ).
- ``openai`` : mọi API tương thích OpenAI (OpenAI, Groq, DeepSeek, LM Studio...).
- ``gemini`` : Google Gemini (generativelanguage.googleapis.com).

Quy ước lỗi: hàm :func:`generate` KHÔNG raise khi lỗi mạng/API. Lỗi được trả về
trong :class:`LlmResult` với ``status="error"`` để tầng app ghi được một dòng
``status='error'`` vào bảng ``api_logs`` (phục vụ dashboard giám sát).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from typing import Any

import requests
from dotenv import load_dotenv

load_dotenv()

VALID_PROVIDERS = ("mock", "openai", "gemini")


@dataclass(slots=True)
class LlmResult:
    """Kết quả một lượt gọi mô hình, kèm số liệu để ghi vào bảng api_logs."""

    text: str = ""
    provider: str = "mock"
    model: str = "mock"
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    request_bytes: int = 0
    response_bytes: int = 0
    status: str = "success"
    error_message: str | None = None

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _provider() -> str:
    name = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    if name not in VALID_PROVIDERS:
        raise ValueError(
            f"LLM_PROVIDER không hợp lệ: {name!r}. Chỉ nhận: {', '.join(VALID_PROVIDERS)}."
        )
    return name


def _timeout() -> float:
    try:
        return float(os.getenv("LLM_TIMEOUT", "60"))
    except ValueError:
        return 60.0


def _estimate_tokens(text: str) -> int:
    """Ước lượng token khi provider không trả về usage (~4 ký tự/token).

    Chỉ dùng cho provider ``mock`` và cho trường hợp API thiếu trường usage.
    """
    return max(1, round(len(text) / 4)) if text else 0


def _payload_size(payload: Any) -> int:
    """Số byte thực gửi lên mạng (dùng cho cột request_size_bytes)."""
    return len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _messages(prompt: str, history: list[dict[str, str]] | None) -> list[dict[str, str]]:
    """Ghép lịch sử hội thoại với tin nhắn mới thành mảng messages."""
    messages: list[dict[str, str]] = []
    for item in history or []:
        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": prompt})
    return messages


def _call_openai(prompt: str, history: list[dict[str, str]] | None) -> LlmResult:
    """Gọi endpoint /chat/completions (chuẩn OpenAI)."""
    model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    base_url = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
    api_key = os.getenv("OPENAI_API_KEY", "").strip()

    payload = {
        "model": model,
        "messages": _messages(prompt, history),
        "temperature": float(os.getenv("LLM_TEMPERATURE", "0.7")),
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    response = requests.post(
        f"{base_url}/chat/completions",
        json=payload,
        headers=headers,
        timeout=_timeout(),
    )
    response.raise_for_status()
    data = response.json()

    text = data["choices"][0]["message"]["content"] or ""
    usage = data.get("usage") or {}
    return LlmResult(
        text=text,
        provider="openai",
        model=model,
        prompt_tokens=int(usage.get("prompt_tokens") or _estimate_tokens(prompt)),
        completion_tokens=int(usage.get("completion_tokens") or _estimate_tokens(text)),
        request_bytes=_payload_size(payload),
        response_bytes=len(response.content),
    )


def _call_gemini(prompt: str, history: list[dict[str, str]] | None) -> LlmResult:
    """Gọi Gemini generateContent."""
    model = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")
    api_key = os.getenv("GEMINI_API_KEY", "").strip()

    contents = [
        {
            "role": "model" if item["role"] == "assistant" else "user",
            "parts": [{"text": item["content"]}],
        }
        for item in _messages(prompt, history)
    ]
    payload = {"contents": contents}
    response = requests.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        params={"key": api_key},
        json=payload,
        headers={"Content-Type": "application/json"},
        timeout=_timeout(),
    )
    response.raise_for_status()
    data = response.json()

    candidates = data.get("candidates") or []
    if not candidates:
        raise ValueError(f"Gemini không trả về candidate nào: {data!r}")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    text = "".join(part.get("text", "") for part in parts)

    usage = data.get("usageMetadata") or {}
    return LlmResult(
        text=text,
        provider="gemini",
        model=model,
        prompt_tokens=int(usage.get("promptTokenCount") or _estimate_tokens(prompt)),
        completion_tokens=int(usage.get("candidatesTokenCount") or _estimate_tokens(text)),
        request_bytes=_payload_size(payload),
        response_bytes=len(response.content),
    )


def _call_mock(prompt: str, history: list[dict[str, str]] | None) -> LlmResult:
    """Provider giả lập: trả lời tất định, nghỉ một khoảng để có số liệu độ trễ."""
    model = os.getenv("MOCK_MODEL", "mock-llm")
    try:
        delay_ms = float(os.getenv("MOCK_DELAY_MS", "300"))
    except ValueError:
        delay_ms = 300.0
    time.sleep(max(0.0, delay_ms) / 1000.0)

    turn = len(history or []) // 2 + 1
    short = prompt if len(prompt) <= 120 else prompt[:120] + "…"
    text = (
        f"[mock-llm] Lượt {turn}: mình đã nhận được «{short}». "
        "Đây là câu trả lời giả lập để thử luồng chat và dashboard; "
        "đặt LLM_PROVIDER=openai hoặc gemini trong .env để dùng model thật."
    )
    payload = {"prompt": prompt, "history": history or [], "model": model}
    return LlmResult(
        text=text,
        provider="mock",
        model=model,
        prompt_tokens=_estimate_tokens(prompt),
        completion_tokens=_estimate_tokens(text),
        request_bytes=_payload_size(payload),
        response_bytes=len(text.encode("utf-8")),
    )


def generate(prompt: str, history: list[dict[str, str]] | None = None) -> LlmResult:
    """Gọi mô hình theo provider trong .env và trả về :class:`LlmResult`.

    Args:
        prompt: Tin nhắn mới của người dùng.
        history: Lịch sử các lượt trước, dạng ``[{"role": "user"|"assistant", "content": ...}]``.

    Returns:
        LlmResult với đầy đủ số liệu token/độ trễ/byte. Khi lỗi mạng hoặc API,
        ``status="error"`` và ``error_message`` được điền, hàm vẫn KHÔNG raise.
    """
    provider = _provider()
    started = time.perf_counter()
    try:
        if provider == "openai":
            result = _call_openai(prompt, history)
        elif provider == "gemini":
            result = _call_gemini(prompt, history)
        else:
            result = _call_mock(prompt, history)
    except (requests.RequestException, KeyError, IndexError, ValueError, TypeError) as e:
        result = LlmResult(
            text="",
            provider=provider,
            model=os.getenv(f"{provider.upper()}_MODEL", provider),
            status="error",
            error_message=f"{type(e).__name__}: {e}"[:600],
            request_bytes=len(prompt.encode("utf-8")),
        )
    result.latency_ms = int(round((time.perf_counter() - started) * 1000))
    return result

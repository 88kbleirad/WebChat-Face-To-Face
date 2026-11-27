# WebChat AI — Flask + MySQL

Thesis: **Building a WebChat AI with Flask connected to a MySQL database**

An LLM chat website (Flask + Jinja2) that stores conversations and logs API usage
(tokens, latency, bandwidth) in MySQL, with a dashboard built on pandas + matplotlib.

## Run

```bash
pip install -r requirements.txt
# start MySQL (XAMPP) → import schema.sql
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

`LLM_PROVIDER=mock` by default — runs offline, no network, no cost.
Switch to `openai` or `gemini` with an API key in `.env` to use a real model.

## Layout

| File | Role |
|---|---|
| `app.py` | Flask: chat page, `/api/chat`, dashboard, error handling |
| `llm.py` | Model calls (mock/openai/gemini), measures tokens – latency – bytes |
| `db.py` | MySQL layer: connect, read/write `conversations`, `api_logs` |
| `schema.sql` | Creates database `ai_chat_personal` + 2 tables |
| `templates/`, `static/` | UI |

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET | `/` | Chat page + current session history |
| POST | `/api/chat` | `{"message": "..."}` → `{"status", "reply", "usage"}` |
| POST | `/api/session` | Start a new conversation |
| GET | `/dashboard` | Token/latency/bandwidth stats, filtered by `start_date`, `end_date` |

Error codes: `400` empty message, `502` provider error, `503` MySQL unreachable.

## Database

- `conversations` — `session_id`, `role`, `message`, `created_at`.
- `api_logs` — tokens, `latency_ms`, `request_size_bytes`, `response_size_bytes`, `status`, `error_message`.

## Database tests

```bash
export DB_NAME=ai_chat_personal_test    # Windows: set DB_NAME=ai_chat_personal_test
pytest -q
```

Tests build the test database from `schema.sql` and never touch the real `ai_chat_personal`.

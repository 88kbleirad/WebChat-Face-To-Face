# WebChat — Flask + MySQL

Thesis: **Building a WebChat with Flask and MySQL database administration**

A person-to-person chat website (no AI/model involved). Flask + Jinja2 on the front end,
MySQL stores accounts, friendships, messages, read pointers and typing signals; a dashboard
renders database statistics with pandas + matplotlib.

## Features

| Area | What it does |
|---|---|
| Accounts | Sign up, log in, log out, change password; `werkzeug.security` hashes, session cookie `HttpOnly` + `SameSite=Lax`, CSRF token on every POST/PATCH/DELETE |
| Profile | Onboarding (full name, native/learning language, location, bio, avatar URL), editable at `/profile` |
| Friends | Recommend learners (language match first, pending invitations first), send / accept / reject invitations, friend list with unread counters, unfriend |
| Inbox | `/inbox` — one row per conversation: last message, time, unread count, online dot; navbar badge polls every 10 s |
| Chat | One-to-one chat stored in `messages`: reply with quote, edit, recall (soft delete, body wiped), load older messages, search inside the conversation, “Đã xem” marker, “đang nhập…” indicator, online heartbeat |
| Themes | 6 colour themes in the navbar, kept in `localStorage`, applied before first paint |
| Dashboard | User/message/invitation counters, messages per day, top senders, table sizes from `information_schema` (server-side matplotlib → base64 PNG) |

## Run

```bash
pip install -r requirements.txt
# start MySQL (XAMPP) → import schema.sql (phpMyAdmin → Import) → creates webchat_db
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

Register the first account in the browser; the second account shows up under “Kết nối người học mới”.
`schema.sql` is written for a fresh database — if an old `webchat_db` exists, drop it before importing.

## Layout

| File | Role |
|---|---|
| `app.py` | Flask routes: auth, profile, friends, inbox, chat + JSON API, dashboard, error handling |
| `db.py` | MySQL layer: users, friend requests, messages, read state, typing, statistics |
| `schema.sql` | Creates database `webchat_db` + 5 tables |
| `templates/`, `static/` | Jinja2 pages, stylesheet with themes, small vanilla JS |
| `test_db.py` | Manual smoke script (creates 2 users, a friendship, a reply, read state, typing) |

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET/POST | `/signup`, `/login` | Create account / start session |
| POST | `/logout` | End session |
| GET/POST | `/onboarding`, `/profile`, `/password` | Profile setup, profile edit, password change |
| GET | `/`, `/friends`, `/inbox`, `/notifications` | Home, friends, conversations, invitations |
| POST | `/friend-request/<user_id>` | Send a friend request |
| POST | `/friend-request/<id>/accept` , `/reject` | Answer a friend request |
| POST | `/friends/<peer_id>/remove` | Unfriend (message history stays in MySQL) |
| GET | `/chat/<peer_id>` | Chat window (`?q=` search, `?before=<id>` older messages) |
| GET | `/api/messages/<peer_id>` | Poll: new messages, 20 recent (edited/recalled state), typing, online, peer read pointer |
| POST | `/api/messages/<peer_id>` | Send a message (`body`, optional `reply_to`) |
| PATCH/DELETE | `/api/messages/<peer_id>/<message_id>` | Edit / recall an own message |
| POST | `/api/messages/<peer_id>/read` | Mark the conversation read |
| POST | `/api/typing/<peer_id>` | “typing…” signal |
| POST | `/api/presence` | Presence heartbeat |
| GET | `/api/notifications/count` | `{pending, unread}` for the navbar badges |
| GET | `/dashboard` | Database statistics, filtered by `start_date`, `end_date` |

Error codes: `400` invalid input or missing CSRF token, `302` to `/login` when anonymous,
`401` wrong credentials / API without session, `403` chat with a non-friend, `404` editing a
message that is not yours, `503` MySQL unreachable (HTML page or JSON for `/api/*`).

## Database

- `users` — account (`email` unique, `password_hash`), profile, `is_onboarded`, `last_seen_at`.
- `friend_requests` — one row per pair (`UNIQUE(sender_id, recipient_id)`), `status` ENUM, both ids are foreign keys.
- `messages` — `user_a_id < user_b_id` (CHECK) so a pair always shares one conversation,
  `reply_to_id` self foreign key, `edited_at`, `deleted_at` (soft delete).
- `chat_states` — per user and peer: `last_read_message_id` (unread counters, “Đã xem”).
- `typing_state` — one row per user with `typing_at`; considered expired after a few seconds.

Indexes cover the conversation pair (`user_a_id, user_b_id, id`), date filters
(`created_at`), senders, reply targets and unread lookups.

## Database tests

```bash
export DB_NAME=webchat_db_test    # Windows: set DB_NAME=webchat_db_test
pytest -q
```

Tests build the test database from `schema.sql`, `TRUNCATE` between tests, and refuse to run
when `DB_NAME=webchat_db`. They cover the schema (columns, indexes, foreign keys, utf8mb4),
the data layer (users, friendships, messages, read state, typing, statistics), connection and
resource handling, SQL-injection attempts, index usage at 10 000 rows, and the browser flows
through Flask's test client: signup → onboarding → invitations → chat (reply, edit, recall,
search, pagination) → inbox badges → unfriend → password change.
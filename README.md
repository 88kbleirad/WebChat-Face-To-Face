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
| Chat | One-to-one chat stored in `messages`: reply with quote, edit, recall (soft delete, body wiped), load older messages, search inside the conversation, “Đã xem” marker, “đang nhập...” indicator, online heartbeat |
| Cảm xúc | Reaction emoji trên từng tin nhắn (`message_reactions`): mỗi người **một** cảm xúc cho mỗi tin (thả emoji khác là đổi, bấm lại chính nó là bỏ), chip hiện emoji + số người, thu hồi tin thì cảm xúc biến mất, và cảm xúc **không** tính vào số tin chưa đọc |
| Themes | 6 colour themes in the navbar, kept in `localStorage`, applied before first paint |
| Dashboard | **Admin only** (`users.role = 'admin'`): counters, messages per day, top senders, table sizes from `information_schema` (server-side matplotlib → base64 PNG). Never shows message content (`body` is not even selected from MySQL) |
| Security | Login `next` must be an internal path (open redirect blocked), 5 failed logins per email + IP in 10 min → `429`, production refuses to start without `FLASK_SECRET_KEY` |

## Run

```bash
pip install -r requirements.txt
# start MySQL (XAMPP) → import schema.sql (phpMyAdmin → Import) → creates webchat_db
# database created with an older schema.sql? run the migrations instead of dropping it:
#   mysql -u root webchat_db < migrations/001_add_users_role.sql
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

Register the first account in the browser; the second account shows up under “Kết nối người học mới”.
`schema.sql` is written for a fresh database — if an old `webchat_db` exists, run the migrations in
`migrations/` or drop it before importing.

To open `/dashboard`, make your account an admin once:

```sql
UPDATE users SET role = 'admin' WHERE email = 'ban@example.com';
```

## Layout

| File | Role |
|---|---|
| `app.py` | Flask routes: auth, profile, friends, inbox, chat + JSON API, dashboard, error handling |
| `db.py` | MySQL layer: users, friend requests, messages, read state, typing, statistics |
| `schema.sql` | Creates database `webchat_db` + 6 tables |
| `templates/`, `static/` | Jinja2 pages, stylesheet with themes, small vanilla JS |
| `migrations/` | Incremental SQL for databases created with an earlier `schema.sql` |
| `test_db.py` | Manual smoke script (creates 2 users, a friendship, a reply, read state, typing) |

## Endpoints

| Method | Path | Description |
|---|---|---|
| GET/POST | `/signup`, `/login` | Create account / start session (`?next=` must be an internal path) |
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
| PUT/DELETE | `/api/messages/<peer_id>/<message_id>/reaction` | Set/change (`{"emoji": "👍"}`) or remove your reaction to a message; returns the message JSON with its `reactions` |
| POST | `/api/messages/<peer_id>/read` | Mark the conversation read |
| POST | `/api/typing/<peer_id>` | “typing…” signal |
| POST | `/api/presence` | Presence heartbeat |
| GET | `/api/notifications/count` | `{pending, unread}` for the navbar badges |
| GET | `/dashboard` | Admin-only (`role = 'admin'`) database statistics, filtered by `start_date`, `end_date`; aggregate figures only |

JSON bodies: every route that takes a body (send, edit, reaction) reads it with
`app._json_object()`, which accepts **only a JSON object** and treats anything else — `[1, 2]`,
`"abc"`, `123`, `true`, a missing or malformed body — as empty, so the route answers with its usual
`400` and nothing is written. Do not use `request.get_json(silent=True) or {}` instead:
`get_json` returns the raw value for valid non-object JSON (it only maps missing/broken JSON to
`None`), so `payload.get(...)` raises `AttributeError` → `500`. Text fields are read with
`app._text_field()`, which refuses anything but a string: `{"body": [1, 2]}`, `123` or an object is
`400` — it is not `str()`-coerced into the message.

Error codes: `400` invalid input (including a JSON body that is not an object) or missing CSRF token,
`302` to `/login` when anonymous,
`401` wrong credentials / API without session, `403` chat with a non-friend or `/dashboard` as a
normal user, `404` editing a message that is not yours (also for a reaction on a message outside the
conversation), `429` too many failed logins
(5 per email + IP per 10 minutes), `503` MySQL unreachable (HTML page or JSON for `/api/*`).

## Database

- `users` — account (`email` unique, `password_hash`, `role` ENUM(`user`/`admin`)), profile,
  `is_onboarded`, `last_seen_at` (written at most once every 30 seconds).
- `friend_requests` — one row per pair (`UNIQUE(sender_id, recipient_id)`), `status` ENUM, both ids are foreign keys.
- `messages` — `user_a_id < user_b_id` (CHECK) so a pair always shares one conversation,
  `reply_to_id` self foreign key, `edited_at`, `deleted_at` (soft delete).
- `chat_states` — per user and peer: `last_read_message_id` (unread counters, “Đã xem”).
- `message_reactions` — one row per person and message (`PRIMARY KEY (message_id, user_id)`), so the
  database itself blocks duplicates when someone changes their emoji; `emoji` is limited to
  `db.VALID_REACTIONS` and only the two people in the conversation may react. Recall deletes the rows.
- `typing_state` — one row per user with `typing_at`; considered expired after a few seconds.

Indexes cover the conversation pair (`user_a_id, user_b_id, id`), date filters
(`created_at`), senders, reply targets and unread lookups.

Connections come from a small pool (`db.POOL_SIZE`, reset on lease return); a full poll of
`/api/messages` issues at most 3 statements (session user + merged chat context
+ merged messages/recent), and presence is written only when `last_seen_at` is older than 30 s.

## Database tests

```bash
export DB_NAME=webchat_db_test    # Windows: set DB_NAME=webchat_db_test
pytest -q
```

Tests build the test database from `schema.sql`, `TRUNCATE` between tests, and refuse to run
when `DB_NAME=webchat_db`. They cover the schema (columns, indexes, foreign keys, utf8mb4),
the data layer (users, friendships, messages, read state, typing, statistics), connection and
resource handling, SQL-injection attempts, index usage at 10 000 rows, the browser flows
through Flask's test client: signup → onboarding → invitations → chat (reply, edit, recall,
search, pagination) → inbox badges → unfriend → password change — plus the security and
performance rules added later: admin-only dashboard without message content
(`tests/test_dashboard_admin.py`), open-redirect blocking (`tests/test_login_redirect.py`),
the `FLASK_SECRET_KEY` startup rule (`tests/test_app_config.py`), login rate limiting
(`tests/test_login_rate_limit.py`), the connection pool (`tests/test_db_pool.py`) and the
query budget of one poll (`tests/test_poll_queries.py`). Reactions have their own suite
(`tests/test_reactions.py`: one emoji per person per message, recalled messages, other conversations,
emoji outside the allowlist), and `tests/test_webapp.py` checks that a JSON body which is not an
object gives `400` — never `500` — on send, edit and reaction.
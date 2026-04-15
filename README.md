# Agency Bot – Multi-Platform Chatbot

Multi-platform chatbot for **Telegram**, **Instagram Direct**, and **Threads** that captures leads, records interaction history, and pushes tasks to **ClickUp**.

---

## Architecture

```
┌─────────────┐   webhook    ┌──────────────────────────────────────┐
│  Telegram   │ ──────────► │                                      │
├─────────────┤             │   FastAPI app  (app/main.py)         │
│  Instagram  │ ──────────► │                                      │
│   Direct    │             │  ┌─────────────────────────────────┐ │
├─────────────┤             │  │  Contact Service (shared layer) │ │
│   Threads   │ ──────────► │  └────────────┬────────────────────┘ │
└─────────────┘             │               │                      │
                            │  ┌────────────▼────────────────────┐ │
                            │  │  PostgreSQL / SQLite DB          │ │
                            │  │  contacts | interactions |       │ │
                            │  │  requests                        │ │
                            │  └─────────────────────────────────┘ │
                            │               │                      │
                            │  ┌────────────▼────────────────────┐ │
                            │  │  ClickUp API connector           │ │
                            │  │  (tasks for contacts/requests)  │ │
                            │  └─────────────────────────────────┘ │
                            └──────────────────────────────────────┘
                                            │
                                   REST API (for staff)
                            GET  /api/contacts
                            GET  /api/contacts/{id}   (+ full history)
                            GET  /api/requests
                            PATCH /api/requests/{id}/status
```

---

## Bot Menu

All three platforms present the same 4 actions:

| Button | Action |
|--------|--------|
| 🔑 Авторизуватися | Collects name, email, phone, company → marks contact as `authorized` |
| ❓ Задати безкоштовне питання | Free-text question → creates ClickUp task (Normal priority) |
| 📊 Замовити консалтинг | Brief → creates ClickUp task (High priority) |
| 📱 Замовити управління діджитал каналами | Brief → creates ClickUp task (High priority) |

### Platform notes
- **Telegram** – native `InlineKeyboardMarkup` buttons + FSM via aiogram
- **Instagram Direct** – `quick_replies` (Meta Send API) + in-memory session
- **Threads** – text-based navigation (type `1`–`4` or keyword) + in-memory session

---

## Quick Start (local dev with SQLite)

```bash
# 1. Clone & enter repo
git clone https://github.com/b4k-cpu/agency_bot.git
cd agency_bot

# 2. Create venv & install deps
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 3. Configure
cp .env.example .env
# Edit .env – at minimum set TELEGRAM_BOT_TOKEN
# Leave DATABASE_URL as sqlite+aiosqlite:///./agency_bot.db for local dev

# 4. Run
uvicorn app.main:app --reload --port 8000

# 5. Expose via ngrok (needed for webhooks)
ngrok http 8000
# Copy the https URL into .env → WEBHOOK_BASE_URL
# Restart uvicorn
```

---

## Docker Compose (production)

```bash
cp .env.example .env
# Fill in all tokens and set:
#   DATABASE_URL=postgresql+asyncpg://agency:changeme@db:5432/agency_bot
#   WEBHOOK_BASE_URL=https://your-domain.com

docker compose up -d
```

---

## ClickUp Setup

1. Create two **Lists** in ClickUp:
   - **Contacts** – one card per authorized contact
   - **Requests** – incoming requests (questions, consulting, digital)

2. Copy the List IDs (from the URL: `app.clickup.com/…/v/li/**<LIST_ID>**`)

3. Add to `.env`:
   ```
   CLICKUP_API_TOKEN=pk_...
   CLICKUP_LIST_ID_REQUESTS=<list_id>
   CLICKUP_LIST_ID_CONTACTS=<list_id>
   ```

4. (Optional) Set up a ClickUp **Automation** → Webhook → POST to
   `https://your-domain.com/api/clickup/webhook` to sync status changes back to the DB.

---

## Meta (Instagram & Threads) Webhook Setup

1. Go to **Meta for Developers** → your App → Webhooks
2. Add webhook URL:
   - Instagram: `https://your-domain.com/webhooks/instagram`
   - Threads: `https://your-domain.com/webhooks/threads`
3. Set verify token = value of `META_VERIFY_TOKEN` in `.env`
4. Subscribe to:
   - Instagram: `messages`, `messaging_postbacks`
   - Threads: `threads_mention`, `threads_reply`

---

## Staff REST API

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/contacts` | List contacts (`?platform=telegram&status=authorized&limit=50`) |
| `GET` | `/api/contacts/{id}` | Contact detail + full interaction history + requests |
| `GET` | `/api/requests` | List requests (`?request_type=consulting&status=new`) |
| `PATCH` | `/api/requests/{id}/status` | Update status (`{"status": "in_progress"}`) |
| `POST` | `/api/clickup/webhook` | ClickUp automation webhook (status sync) |

Interactive docs available at `http://localhost:8000/docs`.

---

## Database Migrations (Alembic)

```bash
# Apply migrations
alembic upgrade head

# Auto-generate after model changes
alembic revision --autogenerate -m "description"
```

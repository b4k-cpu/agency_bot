"""
Threads handler via Meta Threads API.

Threads API (as of 2024) supports:
  - Receiving mentions/replies via webhooks (threads_mention, threads_reply)
  - Sending replies via POST /threads + POST /threads/publish

Webhook endpoint: POST /webhooks/threads
Verification:     GET  /webhooks/threads?hub.mode=subscribe&hub.verify_token=...

Since Threads doesn't support interactive menus (no quick replies / buttons),
the bot uses text-based keyword navigation and keeps per-user session state.

Keyword triggers (case-insensitive):
  "меню" / "start" / "hi"          → show main menu options as text
  "1" / "авторизація" / "auth"     → start auth flow
  "2" / "питання" / "question"     → ask free question
  "3" / "консалтинг" / "consulting" → order consulting
  "4" / "діджитал" / "digital"     → order digital management
"""

import logging

import httpx

from app.config import settings
from app.database import AsyncSessionLocal, Platform, RequestType
from app.handlers.contact_service import (
    authorize_contact,
    create_request,
    get_or_create_contact,
    log_interaction,
)
from app.integrations.clickup import clickup

logger = logging.getLogger(__name__)

THREADS_API = "https://graph.threads.net/v1.0"

# In-memory session store {platform_user_id: {"state": str, "data": dict}}
_sessions: dict[str, dict] = {}

MENU_TEXT = (
    "👋 Вітаємо в Agency Bot!\n\n"
    "Оберіть дію (відправте цифру або ключове слово):\n\n"
    "1️⃣ Авторизуватися\n"
    "2️⃣ Задати безкоштовне питання\n"
    "3️⃣ Замовити консалтинг\n"
    "4️⃣ Замовити управління діджитал каналами"
)


# ── Threads Send API ──────────────────────────────────────────────────────────

async def _create_reply(reply_to_id: str, text: str) -> str | None:
    """
    Create a Threads media object (reply) and publish it.
    Returns the published thread ID or None on error.
    """
    user_id = settings.meta_threads_user_id
    token = settings.meta_threads_access_token
    if not user_id or not token:
        logger.warning("Threads credentials not configured – skipping send")
        return None

    async with httpx.AsyncClient(timeout=15) as client:
        # Step 1: create media container
        create_resp = await client.post(
            f"{THREADS_API}/{user_id}/threads",
            params={
                "media_type": "TEXT",
                "text": text,
                "reply_to_id": reply_to_id,
                "access_token": token,
            },
        )
        if create_resp.status_code != 200:
            logger.error("Threads create failed: %s", create_resp.text)
            return None
        container_id = create_resp.json().get("id")

        # Step 2: publish the container
        pub_resp = await client.post(
            f"{THREADS_API}/{user_id}/threads_publish",
            params={"creation_id": container_id, "access_token": token},
        )
        if pub_resp.status_code != 200:
            logger.error("Threads publish failed: %s", pub_resp.text)
            return None
        return pub_resp.json().get("id")


async def send_reply(reply_to_id: str, text: str) -> None:
    await _create_reply(reply_to_id, text)


# ── Main dispatcher ───────────────────────────────────────────────────────────

async def handle_threads_event(data: dict) -> None:
    """Entry point called from the FastAPI route."""
    for entry in data.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            field = change.get("field", "")

            if field not in ("threads_mention", "threads_reply", "message"):
                continue

            sender_id: str = (
                value.get("from", {}).get("id")
                or value.get("sender_id")
                or ""
            )
            thread_id: str = value.get("id") or value.get("thread_id") or ""
            text: str = (value.get("text") or "").strip()

            if not sender_id:
                continue

            # Skip own messages
            if sender_id == settings.meta_threads_user_id:
                continue

            await _dispatch(sender_id, thread_id, text)


async def _dispatch(sender_id: str, thread_id: str, text: str) -> None:
    session = _sessions.setdefault(sender_id, {"state": "menu", "data": {}})
    state = session["state"]
    text_lower = text.lower()

    # Global reset to menu
    if text_lower in ("меню", "menu", "start", "/start", "hi", "hello", "привіт"):
        session["state"] = "menu"
        session["data"] = {}
        await send_reply(thread_id, MENU_TEXT)
        return

    async with AsyncSessionLocal() as db:
        contact, is_new = await get_or_create_contact(
            db=db,
            platform=Platform.THREADS,
            platform_user_id=sender_id,
        )

        if state == "menu":
            await log_interaction(db, contact, text, "inbound")

            if text_lower in ("1", "авторизуватися", "авторизація", "auth", "authorize"):
                session["state"] = "auth:name"
                await send_reply(thread_id, "📝 Введіть ваше ім'я та прізвище:")
            elif text_lower in ("2", "питання", "question", "запитання"):
                session["state"] = "question"
                await send_reply(thread_id, "❓ Напишіть ваше питання:")
            elif text_lower in ("3", "консалтинг", "consulting"):
                session["state"] = "consulting"
                await send_reply(thread_id, "📊 Опишіть задачу для консалтингу:")
            elif text_lower in ("4", "діджитал", "digital", "управління"):
                session["state"] = "digital"
                await send_reply(
                    thread_id,
                    "📱 Розкажіть про ваш бізнес та які канали потребують управління:"
                )
            else:
                await send_reply(thread_id, MENU_TEXT)

        elif state == "auth:name":
            parts = text.split(maxsplit=1)
            session["data"]["first_name"] = parts[0]
            session["data"]["last_name"] = parts[1] if len(parts) > 1 else None
            session["state"] = "auth:email"
            await send_reply(thread_id, "✉️ Введіть ваш email:")

        elif state == "auth:email":
            session["data"]["email"] = text
            session["state"] = "auth:phone"
            await send_reply(thread_id, "📞 Введіть номер телефону (або 'пропустити'):")

        elif state == "auth:phone":
            phone = None if text_lower in ("пропустити", "skip", "-") else text
            session["data"]["phone"] = phone
            session["state"] = "auth:company"
            await send_reply(thread_id, "🏢 Назва вашої компанії (або 'пропустити'):")

        elif state == "auth:company":
            company = None if text_lower in ("пропустити", "skip", "-") else text
            d = session["data"]
            contact = await authorize_contact(
                db=db,
                contact=contact,
                phone=d.get("phone"),
                email=d.get("email"),
                company=company,
                first_name=d.get("first_name"),
                last_name=d.get("last_name"),
            )
            await create_request(db, contact, RequestType.AUTHORIZATION)
            await log_interaction(db, contact, "Authorization completed", "inbound")
            try:
                task = await clickup.create_contact_task(contact)
                if task:
                    contact.clickup_contact_task_id = task.get("id")
                    await db.commit()
            except Exception as exc:
                logger.warning("ClickUp sync failed: %s", exc)

            session["state"] = "menu"
            session["data"] = {}
            await send_reply(
                thread_id,
                f"✅ Дякуємо, {contact.display_name()}! Ви успішно авторизовані.\n\n" + MENU_TEXT,
            )

        elif state == "question":
            req = await create_request(db, contact, RequestType.FREE_QUESTION, body=text)
            await log_interaction(db, contact, text, "inbound", {"request_id": req.id})
            try:
                task = await clickup.create_request_task(contact, req)
                if task:
                    req.clickup_task_id = task.get("id")
                    req.clickup_task_url = task.get("url")
                    await db.commit()
            except Exception as exc:
                logger.warning("ClickUp task creation failed: %s", exc)

            session["state"] = "menu"
            await send_reply(thread_id, "✅ Ваше питання прийнято! Відповімо протягом 24 годин.")

        elif state == "consulting":
            req = await create_request(db, contact, RequestType.CONSULTING, body=text)
            await log_interaction(db, contact, text, "inbound", {"request_id": req.id})
            try:
                task = await clickup.create_request_task(contact, req)
                if task:
                    req.clickup_task_id = task.get("id")
                    req.clickup_task_url = task.get("url")
                    await db.commit()
            except Exception as exc:
                logger.warning("ClickUp task creation failed: %s", exc)

            session["state"] = "menu"
            await send_reply(thread_id, "✅ Заявку на консалтинг прийнято!")

        elif state == "digital":
            req = await create_request(db, contact, RequestType.DIGITAL_MANAGEMENT, body=text)
            await log_interaction(db, contact, text, "inbound", {"request_id": req.id})
            try:
                task = await clickup.create_request_task(contact, req)
                if task:
                    req.clickup_task_id = task.get("id")
                    req.clickup_task_url = task.get("url")
                    await db.commit()
            except Exception as exc:
                logger.warning("ClickUp task creation failed: %s", exc)

            session["state"] = "menu"
            await send_reply(thread_id, "✅ Заявку на управління діджитал каналами прийнято!")

        else:
            session["state"] = "menu"
            await send_reply(thread_id, MENU_TEXT)

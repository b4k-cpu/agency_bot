"""
Instagram Direct handler via Meta Messenger Platform (Webhooks + Send API).

Webhook endpoint: POST /webhooks/instagram
Verification:     GET  /webhooks/instagram?hub.mode=subscribe&hub.verify_token=...

Flow mirrors Telegram: text-based FSM stored in a lightweight in-memory dict
(suitable for single-process deployments; swap for Redis for multi-process).

Menu is delivered as Quick Reply buttons (Meta's native UX primitive for DMs).
"""

import hashlib
import hmac
import json
import logging
from typing import Any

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

GRAPH_API = "https://graph.facebook.com/v19.0"

# In-memory session store  {platform_user_id: {"state": str, "data": dict}}
_sessions: dict[str, dict] = {}


# ── Meta Send API helpers ─────────────────────────────────────────────────────

async def _send_message(recipient_id: str, payload: dict) -> None:
    url = f"{GRAPH_API}/me/messages"
    params = {"access_token": settings.meta_page_access_token}
    body = {"recipient": {"id": recipient_id}, **payload}
    async with httpx.AsyncClient(timeout=10) as client:
        resp = await client.post(url, params=params, json=body)
        if resp.status_code != 200:
            logger.error("Instagram send failed %s: %s", resp.status_code, resp.text)


async def send_text(recipient_id: str, text: str) -> None:
    await _send_message(recipient_id, {"message": {"text": text}})


async def send_menu(recipient_id: str) -> None:
    """Send the main action menu as Quick Replies."""
    await _send_message(
        recipient_id,
        {
            "message": {
                "text": "👋 Вітаємо! Оберіть дію:",
                "quick_replies": [
                    {"content_type": "text", "title": "🔑 Авторизуватися", "payload": "action:authorize"},
                    {"content_type": "text", "title": "❓ Безкоштовне питання", "payload": "action:free_question"},
                    {"content_type": "text", "title": "📊 Консалтинг", "payload": "action:consulting"},
                    {"content_type": "text", "title": "📱 Управління каналами", "payload": "action:digital_management"},
                ],
            }
        },
    )


# ── Signature verification ────────────────────────────────────────────────────

def verify_signature(body: bytes, x_hub_signature: str) -> bool:
    if not settings.meta_app_secret:
        return True  # Skip in dev when secret not configured
    expected = "sha256=" + hmac.new(
        settings.meta_app_secret.encode(), body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, x_hub_signature or "")


# ── Main dispatcher ───────────────────────────────────────────────────────────

async def handle_instagram_event(data: dict) -> None:
    """Entry point called from the FastAPI route."""
    for entry in data.get("entry", []):
        for messaging in entry.get("messaging", []):
            sender_id: str = messaging.get("sender", {}).get("id", "")
            if not sender_id:
                continue

            # Ignore echo messages sent by the page itself
            if messaging.get("message", {}).get("is_echo"):
                continue

            message_obj = messaging.get("message", {})
            postback = messaging.get("postback", {})

            # Determine intent
            payload: str | None = None
            text: str | None = None

            if postback:
                payload = postback.get("payload", "")
            elif message_obj:
                # Quick reply
                if message_obj.get("quick_reply"):
                    payload = message_obj["quick_reply"].get("payload", "")
                else:
                    text = message_obj.get("text", "").strip()

            await _dispatch(sender_id, payload=payload, text=text)


async def _dispatch(
    sender_id: str,
    payload: str | None,
    text: str | None,
) -> None:
    session = _sessions.setdefault(sender_id, {"state": "menu", "data": {}})
    state = session["state"]

    # ── Handle action payloads (Quick Reply / Postback) ──
    if payload:
        if payload == "action:authorize":
            session["state"] = "auth:name"
            await send_text(sender_id, "📝 Введіть ваше ім'я та прізвище:")
            return
        elif payload == "action:free_question":
            session["state"] = "question"
            await send_text(sender_id, "❓ Напишіть ваше питання:")
            return
        elif payload == "action:consulting":
            session["state"] = "consulting"
            await send_text(sender_id, "📊 Опишіть задачу для консалтингу:")
            return
        elif payload == "action:digital_management":
            session["state"] = "digital"
            await send_text(
                sender_id,
                "📱 Розкажіть про ваш бізнес та які канали потребують управління:"
            )
            return
        elif payload == "action:menu":
            session["state"] = "menu"
            await send_menu(sender_id)
            return

    # ── Handle free-text based on current state ──
    if not text:
        await send_menu(sender_id)
        return

    async with AsyncSessionLocal() as db:
        contact, is_new = await get_or_create_contact(
            db=db,
            platform=Platform.INSTAGRAM,
            platform_user_id=sender_id,
        )

        if state == "menu":
            await log_interaction(db, contact, text, "inbound")
            await send_menu(sender_id)

        elif state == "auth:name":
            parts = text.split(maxsplit=1)
            session["data"]["first_name"] = parts[0]
            session["data"]["last_name"] = parts[1] if len(parts) > 1 else None
            session["state"] = "auth:email"
            await send_text(sender_id, "✉️ Введіть ваш email:")

        elif state == "auth:email":
            session["data"]["email"] = text
            session["state"] = "auth:phone"
            await send_text(sender_id, "📞 Введіть номер телефону (або напишіть 'пропустити'):")

        elif state == "auth:phone":
            phone = None if text.lower() in ("пропустити", "skip", "-") else text
            session["data"]["phone"] = phone
            session["state"] = "auth:company"
            await send_text(sender_id, "🏢 Назва вашої компанії (або 'пропустити'):")

        elif state == "auth:company":
            company = None if text.lower() in ("пропустити", "skip", "-") else text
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
            await send_text(
                sender_id,
                f"✅ Дякуємо, {contact.display_name()}! Ви успішно авторизовані.",
            )
            await send_menu(sender_id)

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
            await send_text(sender_id, "✅ Ваше питання прийнято! Відповімо протягом 24 годин.")
            await send_menu(sender_id)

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
            await send_text(sender_id, "✅ Заявку на консалтинг прийнято!")
            await send_menu(sender_id)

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
            await send_text(sender_id, "✅ Заявку на управління діджитал каналами прийнято!")
            await send_menu(sender_id)

        else:
            session["state"] = "menu"
            await send_menu(sender_id)

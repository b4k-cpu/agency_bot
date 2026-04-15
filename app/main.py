"""
FastAPI application – entry point.

Routes:
  GET  /health                                  – liveness probe
  GET  /webhooks/instagram                      – Meta webhook verification
  POST /webhooks/instagram                      – Instagram Direct events
  GET  /webhooks/threads                        – Meta webhook verification (Threads)
  POST /webhooks/threads                        – Threads mention/reply events
  POST /webhooks/telegram/{token}               – Telegram webhook (if using webhook mode)

  # Internal API used by ClickUp (optional – incoming webhook from ClickUp
  # to sync task status back to the DB)
  POST /api/clickup/webhook                     – ClickUp automation webhook

  # Staff read-only REST API (lightweight – a full frontend would consume this)
  GET  /api/contacts                            – list contacts
  GET  /api/contacts/{id}                       – contact detail + history
  GET  /api/requests                            – list requests
  PATCH /api/requests/{id}/status               – update request status
"""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.bots.instagram_bot import handle_instagram_event, verify_signature
from app.bots.telegram_bot import create_bot, create_dispatcher
from app.bots.threads_bot import handle_threads_event
from app.config import settings
from app.database import (
    AsyncSessionLocal,
    Contact,
    Interaction,
    Request as RequestModel,
    RequestStatus,
    get_db,
    init_db,
)

logging.basicConfig(
    level=logging.DEBUG if settings.debug else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── Telegram bot globals ──────────────────────────────────────────────────────
_bot = None
_dp = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _bot, _dp
    # Init DB
    await init_db()
    logger.info("Database initialised")

    # Set up Telegram webhook (if token is configured)
    if settings.telegram_bot_token:
        _bot = create_bot()
        _dp = create_dispatcher()
        webhook_url = (
            f"{settings.webhook_base_url}/webhooks/telegram/{settings.telegram_bot_token}"
        )
        await _bot.set_webhook(webhook_url)
        logger.info("Telegram webhook set to %s", webhook_url)
    else:
        logger.warning("TELEGRAM_BOT_TOKEN not set – Telegram bot disabled")

    yield

    # Cleanup
    if _bot:
        await _bot.delete_webhook()
        await _bot.session.close()


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Agency Bot",
    version="1.0.0",
    description="Multi-platform chatbot: Telegram, Instagram Direct, Threads → ClickUp",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok"}


# ── Telegram webhook ──────────────────────────────────────────────────────────

@app.post("/webhooks/telegram/{token}")
async def telegram_webhook(token: str, request: Request):
    if token != settings.telegram_bot_token:
        raise HTTPException(status_code=403, detail="Invalid token")
    if _bot is None or _dp is None:
        raise HTTPException(status_code=503, detail="Telegram bot not initialised")

    from aiogram.types import Update

    data = await request.json()
    update = Update.model_validate(data)
    await _dp.feed_update(_bot, update)
    return Response(status_code=200)


# ── Instagram Direct webhooks ─────────────────────────────────────────────────

@app.get("/webhooks/instagram")
async def instagram_verify(
    hub_mode: str | None = None,
    hub_verify_token: str | None = None,
    hub_challenge: str | None = None,
):
    """Meta sends this GET to verify the webhook endpoint."""
    if hub_mode == "subscribe" and hub_verify_token == settings.meta_verify_token:
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Verification failed")


@app.post("/webhooks/instagram")
async def instagram_events(request: Request, x_hub_signature_256: str | None = Header(None)):
    body = await request.body()
    if not verify_signature(body, x_hub_signature_256 or ""):
        raise HTTPException(status_code=403, detail="Invalid signature")

    data = await request.json()
    await handle_instagram_event(data)
    return Response(status_code=200)


# ── Threads webhooks ──────────────────────────────────────────────────────────

@app.get("/webhooks/threads")
async def threads_verify(
    hub_mode: str | None = None,
    hub_verify_token: str | None = None,
    hub_challenge: str | None = None,
):
    if hub_mode == "subscribe" and hub_verify_token == settings.meta_verify_token:
        return Response(content=hub_challenge, media_type="text/plain")
    raise HTTPException(status_code=403, detail="Verification failed")


@app.post("/webhooks/threads")
async def threads_events(request: Request):
    data = await request.json()
    await handle_threads_event(data)
    return Response(status_code=200)


# ── ClickUp incoming webhook (optional) ──────────────────────────────────────

@app.post("/api/clickup/webhook")
async def clickup_webhook(request: Request, db: AsyncSession = Depends(get_db)):
    """
    ClickUp can call this endpoint via Automation when a task status changes.
    We update the corresponding Request record in the DB.
    """
    data = await request.json()
    event = data.get("event", "")
    task_id = data.get("task_id", "")
    new_status = data.get("history_items", [{}])[0].get("after", {}).get("status", "")

    if not task_id or not new_status:
        return {"ok": False, "reason": "missing task_id or status"}

    # Map ClickUp status to our RequestStatus
    status_map = {
        "open": RequestStatus.NEW,
        "in progress": RequestStatus.IN_PROGRESS,
        "resolved": RequestStatus.RESOLVED,
        "closed": RequestStatus.CLOSED,
        "complete": RequestStatus.RESOLVED,
    }
    db_status = status_map.get(new_status.lower())

    if db_status:
        stmt = select(RequestModel).where(RequestModel.clickup_task_id == task_id)
        result = await db.execute(stmt)
        req = result.scalar_one_or_none()
        if req:
            req.status = db_status
            await db.commit()
            logger.info("Request %s status updated to %s via ClickUp webhook", req.id, db_status)

    return {"ok": True}


# ── Staff REST API ────────────────────────────────────────────────────────────

@app.get("/api/contacts")
async def list_contacts(
    platform: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Contact).order_by(Contact.created_at.desc()).limit(limit).offset(offset)
    if platform:
        stmt = stmt.where(Contact.platform == platform)
    if status:
        stmt = stmt.where(Contact.status == status)

    result = await db.execute(stmt)
    contacts = result.scalars().all()

    return [
        {
            "id": c.id,
            "platform": c.platform.value,
            "platform_user_id": c.platform_user_id,
            "first_name": c.first_name,
            "last_name": c.last_name,
            "username": c.username,
            "phone": c.phone,
            "email": c.email,
            "company": c.company,
            "status": c.status.value,
            "clickup_contact_task_id": c.clickup_contact_task_id,
            "created_at": c.created_at.isoformat(),
            "updated_at": c.updated_at.isoformat(),
        }
        for c in contacts
    ]


@app.get("/api/contacts/{contact_id}")
async def get_contact(contact_id: int, db: AsyncSession = Depends(get_db)):
    stmt = (
        select(Contact)
        .where(Contact.id == contact_id)
        .options(
            selectinload(Contact.interactions),
            selectinload(Contact.requests),
        )
    )
    result = await db.execute(stmt)
    c = result.scalar_one_or_none()
    if not c:
        raise HTTPException(status_code=404, detail="Contact not found")

    return {
        "id": c.id,
        "platform": c.platform.value,
        "platform_user_id": c.platform_user_id,
        "first_name": c.first_name,
        "last_name": c.last_name,
        "username": c.username,
        "phone": c.phone,
        "email": c.email,
        "company": c.company,
        "status": c.status.value,
        "clickup_contact_task_id": c.clickup_contact_task_id,
        "created_at": c.created_at.isoformat(),
        "updated_at": c.updated_at.isoformat(),
        "interactions": [
            {
                "id": i.id,
                "direction": i.direction,
                "content": i.content,
                "meta": i.meta,
                "created_at": i.created_at.isoformat(),
            }
            for i in sorted(c.interactions, key=lambda x: x.created_at)
        ],
        "requests": [
            {
                "id": r.id,
                "request_type": r.request_type.value,
                "status": r.status.value,
                "body": r.body,
                "clickup_task_id": r.clickup_task_id,
                "clickup_task_url": r.clickup_task_url,
                "created_at": r.created_at.isoformat(),
                "updated_at": r.updated_at.isoformat(),
            }
            for r in sorted(c.requests, key=lambda x: x.created_at)
        ],
    }


@app.get("/api/requests")
async def list_requests(
    request_type: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
):
    stmt = (
        select(RequestModel)
        .options(selectinload(RequestModel.contact))
        .order_by(RequestModel.created_at.desc())
        .limit(limit)
        .offset(offset)
    )
    if request_type:
        stmt = stmt.where(RequestModel.request_type == request_type)
    if status:
        stmt = stmt.where(RequestModel.status == status)

    result = await db.execute(stmt)
    reqs = result.scalars().all()

    return [
        {
            "id": r.id,
            "request_type": r.request_type.value,
            "status": r.status.value,
            "body": r.body,
            "clickup_task_id": r.clickup_task_id,
            "clickup_task_url": r.clickup_task_url,
            "created_at": r.created_at.isoformat(),
            "contact": {
                "id": r.contact.id,
                "display_name": r.contact.display_name(),
                "platform": r.contact.platform.value,
                "email": r.contact.email,
                "phone": r.contact.phone,
            },
        }
        for r in reqs
    ]


@app.patch("/api/requests/{request_id}/status")
async def update_request_status(
    request_id: int,
    body: dict,
    db: AsyncSession = Depends(get_db),
):
    new_status = body.get("status")
    if not new_status:
        raise HTTPException(status_code=400, detail="status field required")

    try:
        status_enum = RequestStatus(new_status)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid status: {new_status}")

    stmt = select(RequestModel).where(RequestModel.id == request_id)
    result = await db.execute(stmt)
    req = result.scalar_one_or_none()
    if not req:
        raise HTTPException(status_code=404, detail="Request not found")

    req.status = status_enum
    await db.commit()

    # Optionally sync back to ClickUp
    if req.clickup_task_id:
        from app.integrations.clickup import clickup
        try:
            await clickup.update_task_status(req.clickup_task_id, new_status)
        except Exception as exc:
            logger.warning("ClickUp status sync failed: %s", exc)

    return {"id": req.id, "status": req.status.value}

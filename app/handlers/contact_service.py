"""
Shared service layer used by all bot adapters.
Handles contact upsert, interaction logging, and request creation.
"""

import json
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models import (
    Contact,
    ContactStatus,
    Interaction,
    Platform,
    Request,
    RequestStatus,
    RequestType,
)


async def get_or_create_contact(
    db: AsyncSession,
    platform: Platform,
    platform_user_id: str,
    first_name: str | None = None,
    last_name: str | None = None,
    username: str | None = None,
) -> tuple[Contact, bool]:
    """
    Return (contact, created).
    created=True means this is a brand-new contact.
    """
    stmt = select(Contact).where(
        Contact.platform == platform,
        Contact.platform_user_id == str(platform_user_id),
    )
    result = await db.execute(stmt)
    contact = result.scalar_one_or_none()

    if contact:
        # Refresh profile data if we have richer info
        updated = False
        if first_name and not contact.first_name:
            contact.first_name = first_name
            updated = True
        if last_name and not contact.last_name:
            contact.last_name = last_name
            updated = True
        if username and not contact.username:
            contact.username = username
            updated = True
        if updated:
            await db.commit()
            await db.refresh(contact)
        return contact, False

    contact = Contact(
        platform=platform,
        platform_user_id=str(platform_user_id),
        first_name=first_name,
        last_name=last_name,
        username=username,
        status=ContactStatus.NEW,
    )
    db.add(contact)
    await db.commit()
    await db.refresh(contact)
    return contact, True


async def authorize_contact(
    db: AsyncSession,
    contact: Contact,
    phone: str | None = None,
    email: str | None = None,
    company: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> Contact:
    """Mark a contact as authorized and enrich their profile."""
    if phone:
        contact.phone = phone
    if email:
        contact.email = email
    if company:
        contact.company = company
    if first_name:
        contact.first_name = first_name
    if last_name:
        contact.last_name = last_name
    contact.status = ContactStatus.AUTHORIZED
    await db.commit()
    await db.refresh(contact)
    return contact


async def log_interaction(
    db: AsyncSession,
    contact: Contact,
    content: str,
    direction: str = "inbound",
    meta: dict | None = None,
) -> Interaction:
    interaction = Interaction(
        contact_id=contact.id,
        direction=direction,
        content=content,
        meta=json.dumps(meta, ensure_ascii=False) if meta else None,
    )
    db.add(interaction)
    await db.commit()
    await db.refresh(interaction)
    return interaction


async def create_request(
    db: AsyncSession,
    contact: Contact,
    request_type: RequestType,
    body: str | None = None,
) -> Request:
    req = Request(
        contact_id=contact.id,
        request_type=request_type,
        status=RequestStatus.NEW,
        body=body,
    )
    db.add(req)
    await db.commit()
    await db.refresh(req)
    return req


async def get_contact_history(
    db: AsyncSession,
    contact_id: int,
    limit: int = 50,
) -> list[Interaction]:
    stmt = (
        select(Interaction)
        .where(Interaction.contact_id == contact_id)
        .order_by(Interaction.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(stmt)
    return list(result.scalars().all())

"""
ClickUp API connector.

Responsibilities:
  1. create_contact_task  – creates a "Contact" card in ClickUp when a new
                            contact is authorized (syncs name, email, phone, etc.)
  2. create_request_task  – creates a task for every inbound request
                            (free question, consulting, digital management)
  3. update_request_status – called optionally to sync status back from ClickUp

ClickUp Custom Fields expected (configure in your ClickUp Space):
  - Platform (dropdown)
  - Email
  - Phone
  - Company
  - Request Type (dropdown)

If the list IDs are not configured, methods return None silently so the bot
continues working without ClickUp.
"""

import logging
from typing import Any

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

CLICKUP_API = "https://api.clickup.com/api/v2"

REQUEST_TYPE_LABELS = {
    "free_question": "❓ Безкоштовне питання",
    "consulting": "📊 Консалтинг",
    "digital_management": "📱 Управління діджитал каналами",
    "authorization": "🔑 Авторизація",
}

PLATFORM_LABELS = {
    "telegram": "Telegram",
    "instagram": "Instagram",
    "threads": "Threads",
}

PRIORITY_MAP = {
    "free_question": 3,        # Normal
    "consulting": 2,           # High
    "digital_management": 2,   # High
    "authorization": 4,        # Low
}


class ClickUpClient:
    def __init__(self) -> None:
        self._headers = {
            "Authorization": settings.clickup_api_token,
            "Content-Type": "application/json",
        }

    def _is_configured(self, list_id: str) -> bool:
        return bool(settings.clickup_api_token and list_id)

    async def _post(self, path: str, payload: dict) -> dict | None:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(
                f"{CLICKUP_API}{path}",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code not in (200, 201):
                logger.error("ClickUp POST %s failed %s: %s", path, resp.status_code, resp.text)
                return None
            return resp.json()

    async def _put(self, path: str, payload: dict) -> dict | None:
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.put(
                f"{CLICKUP_API}{path}",
                headers=self._headers,
                json=payload,
            )
            if resp.status_code != 200:
                logger.error("ClickUp PUT %s failed %s: %s", path, resp.status_code, resp.text)
                return None
            return resp.json()

    async def create_contact_task(self, contact: Any) -> dict | None:
        """
        Create or update a ClickUp task representing a contact.
        Returns the task dict or None.
        """
        list_id = settings.clickup_list_id_contacts
        if not self._is_configured(list_id):
            logger.debug("ClickUp contacts list not configured, skipping")
            return None

        platform_label = PLATFORM_LABELS.get(contact.platform.value, contact.platform.value)
        name = contact.display_name()

        description = (
            f"**Platform:** {platform_label}\n"
            f"**Platform ID:** {contact.platform_user_id}\n"
            f"**Email:** {contact.email or '—'}\n"
            f"**Phone:** {contact.phone or '—'}\n"
            f"**Company:** {contact.company or '—'}\n"
            f"**Status:** {contact.status.value}\n"
        )

        payload: dict = {
            "name": f"[Contact] {name} ({platform_label})",
            "description": description,
            "priority": 4,  # Low – informational card
            "tags": ["contact", platform_label.lower()],
            "custom_fields": [],
        }

        task = await self._post(f"/list/{list_id}/task", payload)
        if task:
            logger.info("ClickUp contact task created: %s", task.get("id"))
        return task

    async def create_request_task(self, contact: Any, request: Any) -> dict | None:
        """
        Create a ClickUp task for an inbound request.
        Returns the task dict or None.
        """
        list_id = settings.clickup_list_id_requests
        if not self._is_configured(list_id):
            logger.debug("ClickUp requests list not configured, skipping")
            return None

        req_type = request.request_type.value
        type_label = REQUEST_TYPE_LABELS.get(req_type, req_type)
        platform_label = PLATFORM_LABELS.get(contact.platform.value, contact.platform.value)
        contact_name = contact.display_name()

        description = (
            f"## Контакт\n"
            f"**Ім'я:** {contact_name}\n"
            f"**Платформа:** {platform_label}\n"
            f"**Platform ID:** {contact.platform_user_id}\n"
            f"**Email:** {contact.email or '—'}\n"
            f"**Phone:** {contact.phone or '—'}\n"
            f"**Company:** {contact.company or '—'}\n\n"
            f"## Запит\n"
            f"**Тип:** {type_label}\n\n"
        )

        if request.body:
            description += f"**Текст:**\n{request.body}\n"

        priority = PRIORITY_MAP.get(req_type, 3)

        payload: dict = {
            "name": f"{type_label} – {contact_name} ({platform_label})",
            "description": description,
            "priority": priority,
            "tags": ["request", req_type.replace("_", "-"), platform_label.lower()],
        }

        task = await self._post(f"/list/{list_id}/task", payload)
        if task:
            logger.info(
                "ClickUp request task created: %s (type=%s)", task.get("id"), req_type
            )
        return task

    async def update_task_status(self, task_id: str, status: str) -> dict | None:
        """Update the status of an existing ClickUp task."""
        if not settings.clickup_api_token:
            return None
        return await self._put(f"/task/{task_id}", {"status": status})

    async def get_task(self, task_id: str) -> dict | None:
        """Fetch a single task by ID."""
        if not settings.clickup_api_token:
            return None
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{CLICKUP_API}/task/{task_id}",
                headers=self._headers,
            )
            if resp.status_code != 200:
                logger.error("ClickUp GET task %s failed: %s", task_id, resp.status_code)
                return None
            return resp.json()


# Singleton used across the app
clickup = ClickUpClient()

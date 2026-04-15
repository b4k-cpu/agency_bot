"""
ORM models:
  Contact     – one row per unique person (across all platforms)
  Interaction – full history of every message/event per contact
  Request     – structured inbound request (consulting, question, etc.)
"""

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.connection import Base


# ── Enumerations ──────────────────────────────────────────────────────────────

class Platform(str, enum.Enum):
    TELEGRAM = "telegram"
    INSTAGRAM = "instagram"
    THREADS = "threads"


class ContactStatus(str, enum.Enum):
    NEW = "new"
    AUTHORIZED = "authorized"
    ACTIVE = "active"
    BLOCKED = "blocked"


class RequestType(str, enum.Enum):
    FREE_QUESTION = "free_question"
    CONSULTING = "consulting"
    DIGITAL_MANAGEMENT = "digital_management"
    AUTHORIZATION = "authorization"


class RequestStatus(str, enum.Enum):
    NEW = "new"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    CLOSED = "closed"


# ── Models ────────────────────────────────────────────────────────────────────

class Contact(Base):
    """A person who has interacted with the bot on at least one platform."""
    __tablename__ = "contacts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)

    # Platform-specific identifiers – stored as strings to cover all platforms
    platform: Mapped[Platform] = mapped_column(Enum(Platform), nullable=False)
    platform_user_id: Mapped[str] = mapped_column(String(256), nullable=False)

    # Profile data (filled in during authorization flow)
    first_name: Mapped[str | None] = mapped_column(String(128))
    last_name: Mapped[str | None] = mapped_column(String(128))
    username: Mapped[str | None] = mapped_column(String(128))
    phone: Mapped[str | None] = mapped_column(String(32))
    email: Mapped[str | None] = mapped_column(String(256))
    company: Mapped[str | None] = mapped_column(String(256))

    status: Mapped[ContactStatus] = mapped_column(
        Enum(ContactStatus), default=ContactStatus.NEW, nullable=False
    )

    # ClickUp reference so we can deep-link
    clickup_contact_task_id: Mapped[str | None] = mapped_column(String(64))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    interactions: Mapped[list["Interaction"]] = relationship(
        back_populates="contact", cascade="all, delete-orphan"
    )
    requests: Mapped[list["Request"]] = relationship(
        back_populates="contact", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint("platform", "platform_user_id", name="uq_contact_platform_id"),
    )

    def display_name(self) -> str:
        parts = filter(None, [self.first_name, self.last_name])
        name = " ".join(parts)
        return name or self.username or self.platform_user_id


class Interaction(Base):
    """Every message or bot event is stored here for full audit trail."""
    __tablename__ = "interactions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), nullable=False)

    # Direction: "inbound" (from user) or "outbound" (bot reply)
    direction: Mapped[str] = mapped_column(String(16), nullable=False, default="inbound")
    # Raw text or description of the event
    content: Mapped[str | None] = mapped_column(Text)
    # Extra metadata (JSON blob stored as text for portability)
    meta: Mapped[str | None] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    contact: Mapped["Contact"] = relationship(back_populates="interactions")


class Request(Base):
    """A structured business request submitted through the bot menu."""
    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    contact_id: Mapped[int] = mapped_column(ForeignKey("contacts.id"), nullable=False)

    request_type: Mapped[RequestType] = mapped_column(Enum(RequestType), nullable=False)
    status: Mapped[RequestStatus] = mapped_column(
        Enum(RequestStatus), default=RequestStatus.NEW, nullable=False
    )

    # Free-text body (question, brief, etc.)
    body: Mapped[str | None] = mapped_column(Text)

    # ClickUp task created for this request
    clickup_task_id: Mapped[str | None] = mapped_column(String(64))
    clickup_task_url: Mapped[str | None] = mapped_column(String(512))

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    contact: Mapped["Contact"] = relationship(back_populates="requests")

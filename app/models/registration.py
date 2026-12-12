"""Remote email registrations (SQLite- and PostgreSQL-compatible).

Only the registration fields needed to contact an operator are stored. The
client IP and user agent are never persisted in raw form; a short digest is kept
so an operator can correlate abuse without retaining network identifiers.

This table is intentionally separate from ``security_users``: a registration is
a stored expression of interest, not an account and not a credential.
"""

from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now():
    return datetime.now(UTC)


def _iso(value):
    return value.isoformat() if value else None


class EmailRegistration(Base):
    __tablename__ = "email_registrations"
    __table_args__ = (
        Index("ix_email_registrations_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    email_domain: Mapped[str] = mapped_column(String(255), default="", index=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True)
    source: Mapped[str] = mapped_column(String(40), default="remote")
    consent: Mapped[bool] = mapped_column(Boolean, default=False)
    client_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)

    def public(self):
        return {
            "id": self.id,
            "email": self.email,
            "email_domain": self.email_domain,
            "status": self.status,
            "source": self.source,
            "consent": bool(self.consent),
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "verified_at": _iso(self.verified_at),
            "notes_redacted": self.notes_redacted,
        }


__all__ = ["EmailRegistration"]

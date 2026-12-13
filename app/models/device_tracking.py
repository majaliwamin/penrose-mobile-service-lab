"""Owner-bound device identity and carrier assistance records.

IMEIs are never stored in plaintext. A keyed digest supports duplicate detection
and owner verification; only the final four digits are retained for display.
Carrier requests are workflow records, not direct access to operator location
systems.
"""
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _now():
    return datetime.now(UTC)


class TrackedDevice(Base):
    __tablename__ = "tracked_devices"
    __table_args__ = (
        Index("ix_tracked_devices_owner_status", "owner_user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("security_users.id"), index=True)
    imei_digest: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    imei_last4: Mapped[str] = mapped_column(String(4))
    sim_slot: Mapped[int] = mapped_column(Integer, default=1)
    manufacturer: Mapped[str] = mapped_column(String(80), default="")
    model: Mapped[str] = mapped_column(String(100), default="")
    carrier: Mapped[str] = mapped_column(String(40), default="unknown")
    status: Mapped[str] = mapped_column(String(24), default="active", index=True)
    consent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_checkin_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)


class CarrierTraceRequest(Base):
    __tablename__ = "carrier_trace_requests"
    __table_args__ = (
        Index("ix_carrier_trace_owner_status", "owner_user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(ForeignKey("tracked_devices.id"), index=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("security_users.id"), index=True)
    carrier: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(String(40), default="lost_device")
    status: Mapped[str] = mapped_column(String(32), default="prepared")
    operator_reference: Mapped[str] = mapped_column(String(120), default="")
    response_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

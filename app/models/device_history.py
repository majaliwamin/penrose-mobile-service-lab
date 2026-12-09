"""Redacted, persistent device observation history."""

from datetime import UTC, datetime

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class DeviceObservationEvent(Base):
    __tablename__ = "device_observation_events"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(36), index=True)
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    event: Mapped[str] = mapped_column(String(40), index=True)
    device_id: Mapped[str] = mapped_column(String(64), default="", index=True)
    transport: Mapped[str] = mapped_column(String(40), default="")
    endpoint_masked: Mapped[str] = mapped_column(String(160), default="")
    connection_state: Mapped[str] = mapped_column(String(40), default="")
    freshness: Mapped[str] = mapped_column(String(20), default="")
    detail_redacted: Mapped[str] = mapped_column(Text, default="")


Index("ix_device_observation_time_event", DeviceObservationEvent.observed_at, DeviceObservationEvent.event)

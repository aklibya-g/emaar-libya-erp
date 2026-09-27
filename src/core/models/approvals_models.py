from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import String, Text, DateTime
from sqlalchemy.orm import Mapped, mapped_column

from src.core.database.connection import Base


def generate_uuid() -> str:
    return str(uuid.uuid4())


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=datetime.utcnow, nullable=False
    )
    updated_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime, default=None, onupdate=datetime.utcnow
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(36), default=None)
    updated_by: Mapped[Optional[str]] = mapped_column(String(36), default=None)


# ============================================================
# EXECUTIVE MEETING (اجتماعات المدير التنفيذي) - قسم الاعتمادات
# ============================================================

class ExecutiveMeeting(Base, TimestampMixin):
    __tablename__ = "executive_meetings"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    meeting_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    attendees: Mapped[Optional[str]] = mapped_column(Text, default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)
    result: Mapped[Optional[str]] = mapped_column(Text, default=None)  # نتائج الاجتماع بعد انتهائه
    status: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled, done, cancelled

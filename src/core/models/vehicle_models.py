from __future__ import annotations

from datetime import datetime, date, time
from typing import Optional, List

from sqlalchemy import Float, Index, ForeignKey, String, Text, Date, Time, DateTime, Integer, Boolean
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.core.database.connection import Base
from src.core.models.base_models import generate_uuid, TimestampMixin, SoftDeleteMixin, VehicleType


class Vehicle(Base, TimestampMixin, SoftDeleteMixin):
    """السيارات والمركبات"""
    __tablename__ = "vehicles"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    plate_number: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    city: Mapped[Optional[str]] = mapped_column(String(100), default=None)
    emaar_number: Mapped[Optional[str]] = mapped_column(String(20), default=None, unique=True)
    vehicle_type_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicle_types.id"), nullable=False
    )
    brand: Mapped[Optional[str]] = mapped_column(String(50), default=None)
    model: Mapped[Optional[str]] = mapped_column(String(50), default=None)
    year: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    color: Mapped[Optional[str]] = mapped_column(String(30), default=None)
    engine_number: Mapped[Optional[str]] = mapped_column(String(50), default=None)
    chassis_number: Mapped[Optional[str]] = mapped_column(String(50), default=None)
    has_vehicle_manual: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    fuel_type: Mapped[Optional[str]] = mapped_column(String(20), default="gasoline")
    tank_capacity: Mapped[Optional[float]] = mapped_column(Float, default=None)
    horsepower: Mapped[Optional[int]] = mapped_column(Integer, default=None)               # القوة بالحصان
    country_of_manufacture: Mapped[Optional[str]] = mapped_column(String(50), default=None)  # بلد الصنع
    seats_count: Mapped[Optional[int]] = mapped_column(Integer, default=None)
    current_km: Mapped[Optional[float]] = mapped_column(Float, default=0)
    insurance_expiry: Mapped[Optional[date]] = mapped_column(Date, default=None)
    insurance_company: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    registration_expiry: Mapped[Optional[date]] = mapped_column(Date, default=None)
    status: Mapped[str] = mapped_column(String(20), default="active")
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)
    image_path: Mapped[Optional[str]] = mapped_column(String(500), default=None)
    driver_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("drivers.id"), default=None
    )

    vehicle_type: Mapped["VehicleType"] = relationship(back_populates="vehicles")
    driver: Mapped[Optional["Driver"]] = relationship(foreign_keys=[driver_id])
    maintenance_records: Mapped[List["VehicleMaintenance"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    expenses: Mapped[List["VehicleExpense"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    fuel_records: Mapped[List["VehicleFuel"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    spare_parts: Mapped[List["VehicleSparePart"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    documents: Mapped[List["VehicleDocument"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )
    driver_logs: Mapped[List["VehicleDriverLog"]] = relationship(
        back_populates="vehicle", cascade="all, delete-orphan"
    )


class InsuranceCompany(Base, TimestampMixin):
    """شركات التأمين المتاحة للاختيار في بيانات المركبات."""
    __tablename__ = "insurance_companies"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    name: Mapped[str] = mapped_column(String(200), unique=True, nullable=False, index=True)


class VehicleMaintenance(Base, TimestampMixin):
    """سجل الصيانة"""
    __tablename__ = "vehicle_maintenance"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    maintenance_type: Mapped[str] = mapped_column(String(50), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    maintenance_date: Mapped[date] = mapped_column(Date, nullable=False)
    next_maintenance_date: Mapped[Optional[date]] = mapped_column(Date, default=None)
    next_maintenance_km: Mapped[Optional[float]] = mapped_column(Float, default=None)
    cost: Mapped[Optional[float]] = mapped_column(Float, default=0)
    performed_by: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(20), default="completed")
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="maintenance_records")


class VehicleBreakdown(Base, TimestampMixin):
    """الأعطال"""
    __tablename__ = "vehicle_breakdowns"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    breakdown_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(20), default="minor")
    resolved: Mapped[bool] = mapped_column(Boolean, default=False)
    resolution_date: Mapped[Optional[date]] = mapped_column(Date, default=None)
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text, default=None)
    cost: Mapped[Optional[float]] = mapped_column(Float, default=0)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle = relationship("Vehicle")


class VehicleExpense(Base, TimestampMixin):
    """المصاريف"""
    __tablename__ = "vehicle_expenses"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    expense_type: Mapped[str] = mapped_column(String(50), nullable=False)
    amount: Mapped[float] = mapped_column(Float, nullable=False)
    expense_date: Mapped[date] = mapped_column(Date, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, default=None)
    receipt_number: Mapped[Optional[str]] = mapped_column(String(50), default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="expenses")


class VehicleFuel(Base, TimestampMixin):
    """سجل الوقود"""
    __tablename__ = "vehicle_fuel"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    fuel_date: Mapped[date] = mapped_column(Date, nullable=False)
    liters: Mapped[float] = mapped_column(Float, nullable=False)
    cost_per_liter: Mapped[float] = mapped_column(Float, nullable=False)
    total_cost: Mapped[float] = mapped_column(Float, nullable=False)
    odometer_km: Mapped[Optional[float]] = mapped_column(Float, default=None)
    fuel_station: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="fuel_records")


class VehicleSparePart(Base, TimestampMixin):
    """قطع الغيار المستخدمة"""
    __tablename__ = "vehicle_spare_parts"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    item_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("items.id"), nullable=False
    )
    quantity: Mapped[float] = mapped_column(Float, nullable=False)
    unit_price: Mapped[float] = mapped_column(Float, nullable=False)
    total_price: Mapped[float] = mapped_column(Float, nullable=False)
    usage_date: Mapped[date] = mapped_column(Date, nullable=False)
    maintenance_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("vehicle_maintenance.id"), default=None
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="spare_parts")
    item = relationship("Item")


class VehicleDocument(Base, TimestampMixin):
    """مستندات المركبة"""
    __tablename__ = "vehicle_documents"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    doc_type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    file_path: Mapped[Optional[str]] = mapped_column(String(500), default=None)
    issue_date: Mapped[Optional[date]] = mapped_column(Date, default=None)
    expiry_date: Mapped[Optional[date]] = mapped_column(Date, default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="documents")


class VehicleDriverLog(Base, TimestampMixin):
    """سجل تعيين السائقين على المركبات"""
    __tablename__ = "vehicle_driver_logs"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False
    )
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("drivers.id"), nullable=False
    )
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    end_date: Mapped[Optional[date]] = mapped_column(Date, default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)

    vehicle: Mapped["Vehicle"] = relationship(back_populates="driver_logs")
    driver = relationship("Driver")


class DrivingPermit(Base, TimestampMixin):
    """تصريح قيادة مركبة — v2.201

    يُصدر تلقائيًا عند ربط سائق بمركبة (خطّاف assign)، ويُلغى تلقائيًا عند الفصل
    (خطّاف unassign) مع تحويل «الى تاريخ» إلى تاريخ الفصل، ويُصدَّر تصريح جديد
    للسائق حسب ربطه الحالي مع أي مركبة أخرى.
    الطباعة = التسليم: عند تسجيل الطباعة (printed_at) يتوقف التنبيه عنه.
    """
    __tablename__ = "driving_permits"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    permit_number: Mapped[str] = mapped_column(String(30), unique=True, index=True)
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("drivers.id"), nullable=False, index=True
    )
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id"), nullable=False, index=True
    )
    log_id: Mapped[Optional[str]] = mapped_column(String(36), default=None)  # سجل الربط
    # issued=صدر (بانتظار التسليم) | printed=طُبع (سُلِّم) | cancelled=ملغي
    status: Mapped[str] = mapped_column(String(20), default="issued", index=True)
    issue_date: Mapped[date] = mapped_column(Date, default=date.today)
    valid_from: Mapped[date] = mapped_column(Date, default=date.today)
    valid_to: Mapped[Optional[date]] = mapped_column(Date, default=None)
    duration_days: Mapped[int] = mapped_column(Integer, default=30)
    # auto=إصدار تلقائي من الربط | manual=إصدار يدوي (v2.203 — اليدوي مستقل)
    source: Mapped[str] = mapped_column(String(10), default="auto", index=True)
    printed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime, default=None)
    cancel_reason: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    # لقطة بيانات ليبقى السجل مقروءًا حتى لو حُذف السائق/المركبة
    driver_name: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    vehicle_plate: Mapped[Optional[str]] = mapped_column(String(50), default=None)

    driver = relationship("Driver", foreign_keys=[driver_id])
    vehicle = relationship("Vehicle", foreign_keys=[vehicle_id])


class DriverSuspension(Base, TimestampMixin):
    """سجل ايقاف و تفعيل السائقين"""
    __tablename__ = "driver_suspensions"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    driver_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("drivers.id"), nullable=False
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    suspension_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, default=None)
    notes: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_by: Mapped[Optional[str]] = mapped_column(String(100), default=None)

    driver: Mapped["Driver"] = relationship()


class VehicleStoppage(Base, TimestampMixin):
    """سجل إيقاف السيارات عن العمل (حوادث/أعطال/خارج الخدمة) — v2.57

    سجل رسمي لحصر السيارات العاطلة: نوع الإيقاف (دائم/مؤقت)، السبب،
    تاريخ الإيقاف، التاريخ المتوقع للعودة، الصور، وحالة الإغلاق.
    عند الفتح تتحول الحالة إلى inactive وتُفكّ ارتباط السائق تلقائياً.
    """
    __tablename__ = "vehicle_stoppages"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    vehicle_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(10), default="temporary")  # temporary | permanent
    cause: Mapped[str] = mapped_column(String(30), nullable=False)
    cause_other: Mapped[Optional[str]] = mapped_column(String(200), default=None)
    details: Mapped[Optional[str]] = mapped_column(Text, default=None)
    stop_date: Mapped[date] = mapped_column(Date, nullable=False)
    expected_return: Mapped[Optional[date]] = mapped_column(Date, default=None)
    actual_return: Mapped[Optional[date]] = mapped_column(Date, default=None)
    return_notes: Mapped[Optional[str]] = mapped_column(Text, default=None)
    closed: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    bound_driver_name: Mapped[Optional[str]] = mapped_column(String(100), default=None)
    reported_by: Mapped[Optional[str]] = mapped_column(String(100), default=None)
    closed_by: Mapped[Optional[str]] = mapped_column(String(100), default=None)

    vehicle = relationship("Vehicle")
    photos: Mapped[List["VehicleStoppagePhoto"]] = relationship(
        back_populates="stoppage", cascade="all, delete-orphan",
        order_by="VehicleStoppagePhoto.created_at",
    )

    @property
    def cause_label(self):
        return STOPPAGE_CAUSES_MAP.get(self.cause, self.cause)


class VehicleStoppagePhoto(Base, TimestampMixin):
    """صور الإيقاف (حوادث/أعطال) — مسار نسبي داخل data/uploads"""
    __tablename__ = "vehicle_stoppage_photos"
    __table_args__ = {'extend_existing': True}

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    stoppage_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("vehicle_stoppages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    path: Mapped[str] = mapped_column(String(500), nullable=False)

    stoppage: Mapped["VehicleStoppage"] = relationship(back_populates="photos")


STOPPAGE_CAUSES = [
    ("accident", "حادث مروري"),
    ("mechanical", "عطل ميكانيكي"),
    ("electrical", "عطل كهربائي"),
    ("maintenance", "صيانة"),
    ("docs", "تراخيص/تأمين منتهي"),
    ("management", "طلب الإدارة"),
    ("other", "أخرى"),
]
STOPPAGE_CAUSES_MAP = dict(STOPPAGE_CAUSES)

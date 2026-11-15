from flask import Blueprint, render_template, redirect, url_for, request, flash, jsonify, send_file, abort
from flask_login import login_required, current_user
from src.core.database.connection import get_web_session
from src.core.models.vehicle_models import (
    Vehicle, VehicleDriverLog, VehicleStoppage, VehicleStoppagePhoto, STOPPAGE_CAUSES,
    VehicleMaintenance, VehicleBreakdown, VehicleExpense, VehicleFuel, VehicleSparePart,
    VehicleDocument, DrivingPermit,
)
from src.core.models.maintenance_models import MaintenanceRequest, MaintenanceLog
from src.core.models.base_models import Driver, VehicleType, Setting
from src.web.routes.marketing import WorkOrder, Trip, WorkOrderBus
from src.core.utils.uploads import save_image_upload, resolve_upload, delete_upload
from sqlalchemy import func, and_, or_
from datetime import date, datetime, time, timedelta

movement_bp = Blueprint("movement", __name__, url_prefix="/movement")


def _pending_movement_orders(session):
    """v2.76: الأوامر بانتظار اعتماد الحركة — مصدر واحد للعدّاد والبلاطة
    (يمنع اختلاف رقم البطاقة عن محتوى لوحة التنبيهات)."""
    return session.query(WorkOrder).filter(
        WorkOrder.status == "marketing_approved",
        WorkOrder.is_deleted == False,
    ).order_by(WorkOrder.created_at.desc()).all()


# ============================================================
# v2.201 — تصاريح القيادة (تُصدر تلقائيًا عند الربط وتُلغى عند الفصل)
# ============================================================

PERMIT_DURATIONS = (30, 60, 90)


def _next_permit_number(session):
    """رقم تصريح تسلسلي: PRM-2026-0001"""
    year = date.today().year
    prefix = f"PRM-{year}-"
    max_num = session.query(func.max(DrivingPermit.permit_number)).filter(
        DrivingPermit.permit_number.like(f"{prefix}%")
    ).scalar()
    n = 1
    if max_num:
        try:
            n = int(str(max_num).rsplit("-", 1)[-1]) + 1
        except (ValueError, IndexError):
            n = 1
    return f"{prefix}{n:04d}"


def _cancel_active_permits(session, driver_id=None, vehicle_id=None,
                           reason=None, valid_to=None):
    """إلغاء التصاريح الفعالة (صدر/طُبع) — عند الفصل أو الاستبدال.
    «الى تاريخ» تتحول إلى تاريخ الفصل كما طلب المستخدم (v2.201).
    v2.203: التصاريح اليدوية مستقلة — لا تُلغى هنا إطلاقًا (تُلغى يدويًا فقط)."""
    q = session.query(DrivingPermit).filter(
        DrivingPermit.status.in_(("issued", "printed")),
        DrivingPermit.source != "manual",
    )
    if driver_id:
        q = q.filter(DrivingPermit.driver_id == driver_id)
    if vehicle_id:
        q = q.filter(DrivingPermit.vehicle_id == vehicle_id)
    end = valid_to or date.today()
    count = 0
    for p in q.all():
        p.status = "cancelled"
        p.cancelled_at = datetime.now()
        p.cancel_reason = reason or "فصل السائق عن المركبة"
        p.valid_to = end
        count += 1
    return count


def _active_permit_for(session, driver_id, vehicle_id, source=None):
    """أول تصريح فعال (صدر/طُبع) للزوج — لحماية التصريح اليدوي من التكرار (v2.203)."""
    q = session.query(DrivingPermit).filter(
        DrivingPermit.driver_id == driver_id,
        DrivingPermit.vehicle_id == vehicle_id,
        DrivingPermit.status.in_(("issued", "printed")),
    )
    if source:
        q = q.filter(DrivingPermit.source == source)
    return q.first()


def _issue_permit(session, driver, vehicle, log=None, duration_days=30, reason=None):
    """إصدار تصريح قيادة جديد للزوج (سائق × مركبة).
    حارس إداري: لا تصريح لسائق غير معتمد أو غير نشط (v2.201)."""
    if not driver or not vehicle:
        return None
    if driver.approval_status != "approved" or driver.status != "active":
        return None
    today0 = date.today()
    # تصريح الزوج السابق (إعادة ربط) يُلغى ويبقى ملغى في السجل
    _cancel_active_permits(
        session, driver_id=driver.id, vehicle_id=vehicle.id,
        reason=reason or "إعادة ربط السائق بالمركبة", valid_to=today0,
    )
    try:
        duration = int(duration_days)
    except (TypeError, ValueError):
        duration = 30
    if duration not in PERMIT_DURATIONS:
        duration = 30
    permit = DrivingPermit(
        permit_number=_next_permit_number(session),
        driver_id=driver.id,
        vehicle_id=vehicle.id,
        log_id=(log.id if log else None),
        status="issued",
        issue_date=today0,
        valid_from=today0,
        duration_days=duration,
        valid_to=today0 + timedelta(days=duration),
        driver_name=driver.full_name_ar,
        vehicle_plate=vehicle.plate_number,
    )
    session.add(permit)
    return permit


def _ensure_driver_permits(session, driver_id):
    """يضمن وجود تصريح فعال لكل ربط مفتوح متبقٍ للسائق (بعد الفصل/الاستبدال).
    يعيد قائمة التصاريح الصادرة الجديدة."""
    driver = session.query(Driver).get(driver_id)
    if not driver:
        return []
    # مدة التصريح: آخر تصريح للسائق ثم 30 يومًا
    last = session.query(DrivingPermit).filter(
        DrivingPermit.driver_id == driver_id
    ).order_by(DrivingPermit.created_at.desc()).first()
    duration = last.duration_days if last else 30
    created = []
    open_logs = session.query(VehicleDriverLog).filter(
        VehicleDriverLog.driver_id == driver_id,
        VehicleDriverLog.end_date == None,
    ).all()
    for lg in open_logs:
        has = session.query(DrivingPermit.id).filter(
            DrivingPermit.driver_id == driver_id,
            DrivingPermit.vehicle_id == lg.vehicle_id,
            DrivingPermit.status.in_(("issued", "printed")),
        ).first()
        if not has:
            vehicle = session.query(Vehicle).get(lg.vehicle_id)
            if vehicle:
                p = _issue_permit(
                    session, driver, vehicle, log=lg,
                    duration_days=duration, reason="إصدار تصريح لربط قائم",
                )
                if p:
                    created.append(p)
    return created


def _movement_marks_user(session):
    """صاحب التوقيع والختم في التصريح: مستخدم من قسم الحركة (v2.201).
    يُفضَّل من لديه الصورتين، ثم من لديه توقيع، ثم أي مستخدم للقسم،
    ثم المستخدم الحالي (بديل أخير)."""
    from src.core.models.base_models import Department, User
    try:
        depts = session.query(Department).filter(
            (Department.code == "OPS") |
            (Department.name_ar.like("%حركة%")) |
            (Department.name_ar.like("%عمليات%"))
        ).all()
        ids = [d.id for d in depts]
        if not ids:
            return current_user if current_user.is_authenticated else None
        users = session.query(User).filter(
            User.is_deleted == False,
            User.is_active == True,
            User.department_id.in_(ids),
        ).all()
        users.sort(key=lambda u: (not bool(u.signature_path), not bool(u.stamp_path)))
        for u in users:
            if u.signature_path and u.stamp_path:
                return u
        if users:
            return users[0]
    except Exception:
        pass
    return current_user if current_user.is_authenticated else None


@movement_bp.route("/")
@login_required
def movement_dashboard():
    with get_web_session() as session:
        total_vehicles = session.query(func.count(Vehicle.id)).scalar() or 0
        active_vehicles = session.query(func.count(Vehicle.id)).filter(Vehicle.status == "active").scalar() or 0
        maintenance_vehicles = session.query(func.count(Vehicle.id)).filter(Vehicle.status == "maintenance").scalar() or 0
        inactive_vehicles = session.query(func.count(Vehicle.id)).filter(Vehicle.status == "inactive").scalar() or 0

        total_drivers = session.query(func.count(Driver.id)).filter(Driver.is_deleted == False).scalar() or 0
        active_drivers = session.query(func.count(Driver.id)).filter(Driver.status == "active", Driver.is_deleted == False).scalar() or 0
        inactive_drivers = session.query(func.count(Driver.id)).filter(Driver.status == "inactive", Driver.is_deleted == False).scalar() or 0
        today_str = date.today().strftime('%Y-%m-%d')
        new_drivers_today = session.query(func.count(Driver.id)).filter(
            func.date(Driver.created_at) == date.today()
        ).scalar() or 0

        active_orders = session.query(func.count(WorkOrder.id)).filter(WorkOrder.status == "active", WorkOrder.is_deleted == False).scalar() or 0
        today_trips = session.query(func.count(Trip.id)).filter(Trip.trip_date == date.today()).scalar() or 0
        # v2.76: عدّاد «بانتظار اعتماد الحركة» على بطاقة امور التشغيل
        pending_movement_count = len(_pending_movement_orders(session))

        recent_orders = session.query(WorkOrder).filter(WorkOrder.is_deleted == False).order_by(WorkOrder.created_at.desc()).limit(10).all()
        recent_trips = session.query(Trip).order_by(Trip.created_at.desc()).limit(10).all()

        today = date.today()

        from datetime import timedelta
        from src.core.models.hr_models import DriverContract

        alert_settings = {
            s.key: s.value for s in session.query(Setting).filter(
                Setting.key.in_([
                    "vehicle_license_alert_days",
                    "vehicle_inspection_alert_days",
                    "vehicle_insurance_alert_days",
                ])
            ).all()
        }

        def alert_days(key):
            try:
                return max(0, min(int(alert_settings.get(key, 7)), 3650))
            except (TypeError, ValueError):
                return 7

        license_alert_limit = today + timedelta(days=alert_days("vehicle_license_alert_days"))
        inspection_alert_limit = today + timedelta(days=alert_days("vehicle_inspection_alert_days"))
        insurance_alert_limit = today + timedelta(days=alert_days("vehicle_insurance_alert_days"))
        contract_alert_limit = today + timedelta(days=7)

        expired_licenses_count = 0
        for d in session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").all():
            if d.license_expiry_date and d.license_expiry_date <= license_alert_limit:
                expired_licenses_count += 1

        expired_contracts_count = session.query(func.count(DriverContract.id)).filter(
            DriverContract.status == "active",
            DriverContract.end_date.isnot(None),
            DriverContract.end_date <= contract_alert_limit,
        ).scalar() or 0

        expired_insurance_count = session.query(func.count(Vehicle.id)).filter(
            Vehicle.status == "active",
            Vehicle.insurance_expiry.isnot(None),
            Vehicle.insurance_expiry <= insurance_alert_limit,
        ).scalar() or 0

        expiring_registration_count = session.query(func.count(Vehicle.id)).filter(
            Vehicle.registration_expiry.isnot(None),
            Vehicle.registration_expiry <= inspection_alert_limit,
        ).scalar() or 0

        approval_pending_count = session.query(func.count(Driver.id)).filter(
            Driver.is_deleted == False,
            Driver.approval_status == "pending",
        ).scalar() or 0
        approval_rejected_count = session.query(func.count(Driver.id)).filter(
            Driver.is_deleted == False,
            Driver.approval_status == "rejected",
        ).scalar() or 0

        # v2.201: صندوق «تصاريح القيادة» — بانتظار التسليم + سجل حديث + روابط بلا تصريح
        permits_pending_count = session.query(func.count(DrivingPermit.id)).filter(
            DrivingPermit.status == "issued"
        ).scalar() or 0
        permits_pending = (
            session.query(DrivingPermit)
            .filter(DrivingPermit.status == "issued")
            .order_by(DrivingPermit.created_at.desc())
            .limit(20)
            .all()
        )
        permits_recent = (
            session.query(DrivingPermit)
            .filter(DrivingPermit.status != "issued")
            .order_by(DrivingPermit.created_at.desc())
            .limit(15)
            .all()
        )
        # روابط مفتوحة بلا تصريح (سائق غير معتمد) — تنبيه إداري داخل الصندوق
        permits_missing = []
        for lg in session.query(VehicleDriverLog).filter(VehicleDriverLog.end_date == None).all():
            has = session.query(DrivingPermit.id).filter(
                DrivingPermit.driver_id == lg.driver_id,
                DrivingPermit.vehicle_id == lg.vehicle_id,
                DrivingPermit.status.in_(("issued", "printed")),
            ).first()
            if not has:
                d = session.query(Driver).get(lg.driver_id)
                v = session.query(Vehicle).get(lg.vehicle_id)
                if d and v:
                    permits_missing.append({"driver": d, "vehicle": v})

        # v2.203: قوائم نافذة «إصدار تصريح يدوي» (المعتمدون النشطون والمركبات النشطة)
        permit_drivers = (
            session.query(Driver)
            .filter(Driver.is_deleted == False,
                    Driver.approval_status == "approved",
                    Driver.status == "active")
            .order_by(Driver.full_name_ar)
            .all()
        )
        permit_vehicles = (
            session.query(Vehicle)
            .filter(Vehicle.is_deleted == False, Vehicle.status == "active")
            .order_by(Vehicle.plate_number)
            .all()
        )

        return render_template("movement/dashboard.html",
                             page_title="قسم الحركة",
                             pending_movement_count=pending_movement_count,
                             total_vehicles=total_vehicles,
                             active_vehicles=active_vehicles,
                             maintenance_vehicles=maintenance_vehicles,
                             inactive_vehicles=inactive_vehicles,
                             total_drivers=total_drivers,
                             active_drivers=active_drivers,
                             inactive_drivers=inactive_drivers,
                             new_drivers_today=new_drivers_today,
                             active_orders=active_orders,
                             today_trips=today_trips,
                             recent_orders=recent_orders,
                             recent_trips=recent_trips,
                             expired_licenses_count=expired_licenses_count,
                             expired_contracts_count=expired_contracts_count,
                             expired_insurance_count=expired_insurance_count,
                             approval_pending_count=approval_pending_count,
                             approval_rejected_count=approval_rejected_count,
                             expiring_registration_count=expiring_registration_count,
                             license_alert_days=alert_days("vehicle_license_alert_days"),
                             inspection_alert_days=alert_days("vehicle_inspection_alert_days"),
                             permits_pending_count=permits_pending_count,
                             permits_pending=permits_pending,
                             permits_recent=permits_recent,
                             permits_missing=permits_missing,
                             permit_drivers=permit_drivers,
                             permit_vehicles=permit_vehicles,
                             insurance_alert_days=alert_days("vehicle_insurance_alert_days"),
                             today=today)


@movement_bp.route("/binding")
@login_required
def driver_vehicle_binding():
    with get_web_session() as session:
        vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False).order_by(Vehicle.plate_number).all()
        drivers = session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.full_name_ar).all()
        logs = session.query(VehicleDriverLog).order_by(VehicleDriverLog.created_at.desc()).limit(50).all()
        open_stops = session.query(VehicleStoppage).filter(VehicleStoppage.closed == False).all()
        open_stop_map = {s.vehicle_id: s for s in open_stops}
        # v2.201: شارة تصاريح بانتظار التسليم
        permits_pending_count = session.query(func.count(DrivingPermit.id)).filter(
            DrivingPermit.status == "issued"
        ).scalar() or 0
        return render_template("movement/binding.html",
                             page_title="ربط السائق بالمركبة",
                             vehicles=vehicles,
                             drivers=drivers,
                             logs=logs,
                             permits_pending_count=permits_pending_count,
                             open_stop_map=open_stop_map)


@movement_bp.route("/binding/assign", methods=["POST"])
@login_required
def assign_driver():
    with get_web_session() as session:
        vehicle_id = request.form.get("vehicle_id")
        driver_id = request.form.get("driver_id")

        if not vehicle_id or not driver_id:
            flash("يجب اختيار السيارة والسائق", "danger")
            return redirect(url_for("movement.driver_vehicle_binding"))

        vehicle = session.query(Vehicle).get(vehicle_id)
        driver = session.query(Driver).get(driver_id)

        if not vehicle or not driver:
            flash("السيارة أو السائق غير موجود", "danger")
            return redirect(url_for("movement.driver_vehicle_binding"))

        # v2.57: لا يُربط سائق على سيارة خارج الخدمة (متوقف/صيانة) — حارس خادم
        if vehicle.status != "active":
            status_ar = "متوقفة عن العمل" if vehicle.status == "inactive" else "غير نشطة"
            flash(f"السيارة {vehicle.plate_number} {status_ar} — لا يمكن ربط سائق عليها", "danger")
            return redirect(url_for("movement.driver_vehicle_binding"))

        old_log = session.query(VehicleDriverLog).filter(
            VehicleDriverLog.vehicle_id == vehicle_id,
            VehicleDriverLog.end_date == None
        ).first()
        if old_log:
            old_log.end_date = date.today()
            # v2.201: تصريح المركبة القديم يُلغى عند الاستبدال، والسائق القديم
            # يأخذ تصريحًا لربوطة المتبقي له (إن وُجدت)
            _cancel_active_permits(session, vehicle_id=vehicle_id,
                                   reason="استبدال السائق على المركبة")
            if old_log.driver_id != driver_id:
                _ensure_driver_permits(session, old_log.driver_id)

        log = VehicleDriverLog(
            vehicle_id=vehicle_id,
            driver_id=driver_id,
            start_date=date.today(),
        )
        session.add(log)
        vehicle.driver_id = driver_id

        # v2.201: إصدار تصريح قيادة تلقائيًا بمدة مختارة في نموذج الربط
        # v2.203: إن وُجد تصريح يدوي ساري للزوج يبقى وحده (مستقل) بلا تكرار
        manual_active = _active_permit_for(session, driver.id, vehicle.id, source="manual")
        permit = None
        if not manual_active:
            permit = _issue_permit(
                session, driver, vehicle, log=log,
                duration_days=request.form.get("permit_duration", 30),
            )
        session.commit()
        if permit:
            flash(
                f"تم ربط السائق {driver.full_name_ar} بالسيارة {vehicle.plate_number} — "
                f"وصدر تصريح القيادة {permit.permit_number} حتى "
                f"{permit.valid_to.strftime('%Y-%m-%d')} (بانتظار الطباعة والتسليم)",
                "success",
            )
        elif manual_active:
            flash(
                f"تم ربط السائق {driver.full_name_ar} بالسيارة {vehicle.plate_number} — "
                f"يوجد تصريح يدوي ساري {manual_active.permit_number} لهذا الربط "
                f"(مستقل) فلم يُصدر تصريح تلقائي",
                "info",
            )
        elif driver.approval_status != "approved" or driver.status != "active":
            flash(
                f"تم ربط السائق {driver.full_name_ar} بالسيارة {vehicle.plate_number} — "
                f"لم يُصدر تصريح: بانتظار اعتماد المدير التنفيذي",
                "warning",
            )
        else:
            flash(f"تم ربط السائق {driver.full_name_ar} بالسيارة {vehicle.plate_number} بنجاح", "success")
        return redirect(url_for("movement.driver_vehicle_binding"))


@movement_bp.route("/binding/unassign", methods=["POST"])
@login_required
def unassign_driver():
    with get_web_session() as session:
        vehicle_id = request.form.get("vehicle_id")

        if not vehicle_id:
            flash("يجب اختيار السيارة", "danger")
            return redirect(url_for("movement.driver_vehicle_binding"))

        vehicle = session.query(Vehicle).get(vehicle_id)
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("movement.driver_vehicle_binding"))

        old_log = session.query(VehicleDriverLog).filter(
            VehicleDriverLog.vehicle_id == vehicle_id,
            VehicleDriverLog.end_date == None
        ).first()
        if old_log:
            old_log.end_date = date.today()

        # v2.201: إلغاء تصريح القيادة — «الى تاريخ» تصبح تاريخ الفصل (v2.201)
        _cancel_active_permits(session, vehicle_id=vehicle_id,
                               reason="فصل السائق عن المركبة")
        vehicle.driver_id = None
        # تصريح جديد للسائق حسب ربطه الحالي مع أي مركبة أخرى (إن وُجد)
        reissued = _ensure_driver_permits(session, old_log.driver_id) if old_log else []
        session.commit()
        if reissued:
            nums = "، ".join(p.permit_number for p in reissued)
            flash(
                f"تم تفريغ السيارة {vehicle.plate_number} — أُلغي تصريحها "
                f"وأُصدر تصريح جديد للسائق: {nums}",
                "success",
            )
        else:
            flash(
                f"تم تفريغ السيارة {vehicle.plate_number} — أُلغي تصريح القيادة الخاص بها",
                "success",
            )
        return redirect(url_for("movement.driver_vehicle_binding"))


@movement_bp.route("/api/available-vehicles")
@login_required
def available_vehicles():
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")
    departure_time_arg = request.args.get("departure_time")
    return_time_arg = request.args.get("return_time")

    with get_web_session() as session:
        q = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.status == "active"
        )

        conflicts_by_vehicle = {}
        conflicts_by_driver = {}
        if start_date and end_date:
            try:
                sd = datetime.strptime(start_date, "%Y-%m-%d").date()
                ed = datetime.strptime(end_date, "%Y-%m-%d").date()
                def parse_api_time(value, default):
                    try:
                        return datetime.strptime(value, "%H:%M").time() if value else default
                    except (TypeError, ValueError):
                        return default

                requested_start = datetime.combine(sd, parse_api_time(departure_time_arg, time.min))
                requested_end = datetime.combine(ed, parse_api_time(return_time_arg, time.max))
                order_rows = session.query(WorkOrder, WorkOrderBus).join(
                    WorkOrderBus, WorkOrderBus.work_order_id == WorkOrder.id
                ).filter(
                    WorkOrder.is_deleted == False,
                    WorkOrder.status.in_(["draft", "marketing_approved", "movement_approved", "finance_approved", "approved", "active"]),
                    WorkOrder.departure_date != None,
                    WorkOrder.return_date != None,
                    WorkOrder.departure_date <= ed,
                    WorkOrder.return_date >= sd,
                ).all()
                for existing_order, existing_bus in order_rows:
                    existing_start = datetime.combine(
                        existing_order.departure_date,
                        existing_order.departure_time or time.min,
                    )
                    existing_end = datetime.combine(
                        existing_order.return_date,
                        existing_order.return_time or time.max,
                    )
                    if existing_start < requested_end and requested_start < existing_end:
                        message = f"متعارض مع أمر التشغيل {existing_order.order_number}"
                        if existing_order.return_date:
                            message += f" حتى {existing_order.return_date.strftime('%Y-%m-%d')}"
                        if existing_order.return_time:
                            message += f" {existing_order.return_time.strftime('%H:%M')}"
                        if existing_bus.vehicle_id:
                            conflicts_by_vehicle[existing_bus.vehicle_id] = message
                        if existing_bus.driver_id:
                            conflicts_by_driver[existing_bus.driver_id] = message
            except ValueError:
                pass

        vehicles = q.order_by(Vehicle.plate_number).all()
        result = []
        today = date.today()
        for v in vehicles:
            driver_status = ""
            conflict_message = conflicts_by_vehicle.get(v.id) or conflicts_by_driver.get(v.driver_id or "")
            if conflict_message:
                driver_status = conflict_message
            if v.driver:
                active_trip = session.query(WorkOrder).join(WorkOrderBus).filter(
                    WorkOrderBus.driver_id == v.driver_id,
                    WorkOrder.status.in_(["approved", "active"]),
                    WorkOrder.departure_date != None,
                    WorkOrder.return_date != None,
                    WorkOrder.departure_date <= today,
                    WorkOrder.return_date >= today
                ).first()
                if active_trip and not conflict_message:
                    driver_status = f"في رحلة حتى {active_trip.return_date.strftime('%Y-%m-%d')}"
                elif not conflict_message:
                    upcoming_trip = session.query(WorkOrder).join(WorkOrderBus).filter(
                        WorkOrderBus.driver_id == v.driver_id,
                        WorkOrder.status.in_(["approved", "active", "draft"]),
                        WorkOrder.departure_date != None,
                        WorkOrder.departure_date > today
                    ).order_by(WorkOrder.departure_date).first()
                    if upcoming_trip:
                        driver_status = f"رحلة قادمة من {upcoming_trip.departure_date.strftime('%Y-%m-%d')}"

            result.append({
                "id": v.id,
                "plate": v.plate_number,
                "emaar": v.emaar_number or "",
                "brand": v.brand or "",
                "model": v.model or "",
                "driver": v.driver.full_name_ar if v.driver else "",
                "driver_phone": v.driver.phone if v.driver else "",
                "driver_id": v.driver_id or "",
                "driver_status": driver_status,
                "conflict": bool(conflict_message),
                "vehicle_type_id": v.vehicle_type_id or "",
                "seats_count": v.seats_count or 0,
            })
        return jsonify(result)


@movement_bp.route("/api/available-drivers")
@login_required
def available_drivers():
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    with get_web_session() as session:
        q = session.query(Driver).filter(
            Driver.status == "active",
            Driver.is_deleted == False
        )

        if start_date and end_date:
            try:
                sd = datetime.strptime(start_date, "%Y-%m-%d").date()
                ed = datetime.strptime(end_date, "%Y-%m-%d").date()

                busy_driver_ids = session.query(WorkOrderBus.driver_id).join(
                    WorkOrder
                ).filter(
                    WorkOrder.status.in_(["active", "draft"]),
                    WorkOrderBus.driver_id != None,
                    or_(
                        and_(WorkOrder.departure_date <= ed, WorkOrder.return_date >= sd),
                        WorkOrder.departure_date == None
                    )
                ).subquery()

                q = q.filter(Driver.id.notin_(busy_driver_ids))
            except ValueError:
                pass

        drivers = q.order_by(Driver.full_name_ar).all()
        result = [{"id": d.id, "name": d.full_name_ar, "phone": d.phone or "", "license": d.license_number or ""} for d in drivers]
        return jsonify(result)


@movement_bp.route("/api/alerts")
@login_required
def movement_alerts():
    with get_web_session() as session:
        today = date.today()
        from datetime import timedelta
        three_days = today + timedelta(days=3)

        active_orders = session.query(WorkOrder).filter(
            WorkOrder.status == "active",
            WorkOrder.departure_date != None,
            WorkOrder.return_date != None
        ).all()

        ending_today = []
        ending_soon = []
        starting_today = []
        starting_soon = []

        for order in active_orders:
            client_name = order.client.name_ar if order.client else ""
            if order.return_date == today:
                ending_today.append({"id": order.id, "order_number": order.order_number, "client": client_name, "return_date": order.return_date.strftime('%Y-%m-%d')})
            elif today < order.return_date <= three_days:
                ending_soon.append({"id": order.id, "order_number": order.order_number, "client": client_name, "return_date": order.return_date.strftime('%Y-%m-%d')})

            if order.departure_date == today:
                starting_today.append({"id": order.id, "order_number": order.order_number, "client": client_name, "departure_date": order.departure_date.strftime('%Y-%m-%d')})
            elif today < order.departure_date <= three_days:
                starting_soon.append({"id": order.id, "order_number": order.order_number, "client": client_name, "departure_date": order.departure_date.strftime('%Y-%m-%d')})

        # v2.75: الأوامر بانتظار اعتماد الحركة — بلاطة أولى في لوحة الحركة
        # (+ خلفية للإشعارات: الأوامر التي اعتُمدت قبل هذه النسخة بلا تنبيه)
        pending_qs = _pending_movement_orders(session)[:15]
        if pending_qs:
            from src.web.routes.marketing import _notify_awaiting_movement
            created = 0
            for po in pending_qs:
                created += _notify_awaiting_movement(session, po)
            if created:
                session.commit()
        pending_movement = [
            {"id": po.id, "order_number": po.order_number,
             "client": po.client.name_ar if po.client else ""}
            for po in pending_qs
        ]

        stoppages_overdue = []
        stoppages_soon = []
        tomorrow = today + timedelta(days=1)
        for sp in session.query(VehicleStoppage).filter(VehicleStoppage.closed == False).all():
            plate = sp.vehicle.plate_number if sp.vehicle else "؟"
            if sp.kind == "temporary" and sp.expected_return:
                if sp.expected_return < today:
                    stoppages_overdue.append({"id": sp.id, "plate": plate, "expected_return": sp.expected_return.strftime('%Y-%m-%d'), "days": (today - sp.expected_return).days})
                elif sp.expected_return <= tomorrow:
                    stoppages_soon.append({"id": sp.id, "plate": plate, "expected_return": sp.expected_return.strftime('%Y-%m-%d')})

        # v2.201: تصاريح بانتظار التسليم — تنبيه ضمني للواجهات
        permits_pending_api = session.query(func.count(DrivingPermit.id)).filter(
            DrivingPermit.status == "issued"
        ).scalar() or 0

        return jsonify({
            "pending_movement": pending_movement,
            "ending_today": ending_today,
            "ending_soon": ending_soon,
            "starting_today": starting_today,
            "starting_soon": starting_soon,
            "stoppages_overdue": stoppages_overdue,
            "stoppages_soon": stoppages_soon,
            "permits_pending_count": permits_pending_api
        })


@movement_bp.route("/permits/<permit_id>/print")
@login_required
def permit_print(permit_id):
    """صفحة طباعة تصريح قيادة مركبة — v2.201
    التصريح الملغى لا يُفتح: يُعاد للوحة الحركة بتنبيه."""
    with get_web_session() as session:
        permit = session.query(DrivingPermit).get(permit_id)
        if not permit:
            flash("التصريح غير موجود", "danger")
            return redirect(url_for("movement.movement_dashboard"))
        if permit.status == "cancelled":
            flash(
                f"التصريح {permit.permit_number} ملغى "
                f"({permit.cancel_reason or 'أُلغي'}) — لا يُفتح للطباعة",
                "warning",
            )
            return redirect(url_for("movement.movement_dashboard"))
        driver = session.query(Driver).get(permit.driver_id)
        vehicle = session.query(Vehicle).get(permit.vehicle_id)
        vtype = vehicle.vehicle_type if vehicle else None
        sign_user = _movement_marks_user(session)
        return render_template(
            "movement/permit_print.html",
            permit=permit,
            driver=driver,
            vehicle=vehicle,
            vtype=vtype,
            sign_user=sign_user,
        )


@movement_bp.route("/permits/<permit_id>/mark-printed", methods=["POST"])
@login_required
def permit_mark_printed(permit_id):
    """طباعة التصريح = تسليمه للسائق — يتوقف التنبيه عنه (v2.201)."""
    with get_web_session() as session:
        permit = session.query(DrivingPermit).get(permit_id)
        if not permit:
            return jsonify({"ok": False, "error": "not_found"}), 404
        if permit.status == "issued":
            permit.status = "printed"
            permit.printed_at = datetime.now()
            session.commit()
        return jsonify({"ok": True, "status": permit.status})


@movement_bp.route("/permits/create", methods=["POST"])
@login_required
def permit_create_manual():
    """إصدار تصريح قيادة يدوي بتاريخين حرين — v2.203.

    مستقل تمامًا عن دورة الربط: لا يُلغى تلقائيًا عند الفصل/الاستبدال،
    ويُلغى فقط عبر مسار الإلغاء اليدوي. الحارس الإداري ساري: لا تصريح
    لسائق غير معتمد، ولا تصريح مكرر لنفس السائق والمركبة.
    """
    driver_id = (request.form.get("driver_id") or "").strip()
    vehicle_id = (request.form.get("vehicle_id") or "").strip()
    vf_raw = (request.form.get("valid_from") or "").strip()
    vt_raw = (request.form.get("valid_to") or "").strip()
    back_url = url_for("movement.movement_dashboard") + "#permitsBox"

    if not driver_id or not vehicle_id or not vf_raw or not vt_raw:
        flash("حقول التصريح اليدوي غير مكتملة (السائق والمركبة والتاريخان)", "danger")
        return redirect(back_url)
    try:
        vf = datetime.strptime(vf_raw, "%Y-%m-%d").date()
        vt = datetime.strptime(vt_raw, "%Y-%m-%d").date()
    except ValueError:
        flash("صيغة التاريخ غير صحيحة", "danger")
        return redirect(back_url)
    if vt < vf:
        flash("«الى تاريخ» يجب أن يكون بعد «من تاريخ»", "danger")
        return redirect(back_url)

    with get_web_session() as session:
        driver = session.query(Driver).get(driver_id)
        vehicle = session.query(Vehicle).get(vehicle_id)
        if not driver or driver.is_deleted or not vehicle or vehicle.is_deleted:
            flash("السائق أو المركبة غير موجودة", "danger")
            return redirect(back_url)
        if driver.approval_status != "approved" or driver.status != "active":
            flash("لا يُصدر تصريح لسائق غير معتمد أو غير نشط", "warning")
            return redirect(back_url)
        dup = _active_permit_for(session, driver.id, vehicle.id)
        if dup:
            kind = "يدوي" if dup.source == "manual" else "تلقائي"
            flash(
                f"يوجد تصريح فعال ساري لهذا السائق والمركبة: "
                f"{dup.permit_number} ({kind}) — ألغِه أولًا قبل إصدار آخر",
                "warning",
            )
            return redirect(back_url)

        permit = DrivingPermit(
            permit_number=_next_permit_number(session),
            driver_id=driver.id,
            vehicle_id=vehicle.id,
            log_id=None,
            status="issued",
            issue_date=date.today(),
            valid_from=vf,
            valid_to=vt,
            duration_days=(vt - vf).days,
            driver_name=driver.full_name_ar,
            vehicle_plate=vehicle.plate_number,
            source="manual",
        )
        session.add(permit)
        session.commit()
        flash(
            f"أُصدر التصريح اليدوي {permit.permit_number} لـ {driver.full_name_ar} "
            f"على {vehicle.plate_number} من {vf.strftime('%Y-%m-%d')} إلى "
            f"{vt.strftime('%Y-%m-%d')} (بانتظار الطباعة والتسليم)",
            "success",
        )
    return redirect(back_url)


@movement_bp.route("/permits/<permit_id>/cancel", methods=["POST"])
@login_required
def permit_cancel(permit_id):
    """إلغاء يدوي لأي تصريح ليس ملغى (بانتظار أو مطبوع) مع سبب — v2.203."""
    back_url = url_for("movement.movement_dashboard") + "#permitsBox"
    with get_web_session() as session:
        permit = session.query(DrivingPermit).get(permit_id)
        if not permit:
            flash("التصريح غير موجود", "danger")
            return redirect(back_url)
        if permit.status == "cancelled":
            flash(f"التصريح {permit.permit_number} ملغى مسبقًا", "warning")
            return redirect(back_url)
        reason = (request.form.get("cancel_reason") or "").strip() or "إلغاء يدوي"
        permit.status = "cancelled"
        permit.cancelled_at = datetime.now()
        permit.cancel_reason = reason[:200]
        end = date.today()
        if permit.valid_from and end < permit.valid_from:
            end = permit.valid_from
        permit.valid_to = end
        session.commit()
        flash(f"أُلغي التصريح {permit.permit_number} — {reason}", "success")
    return redirect(back_url)


@movement_bp.route("/api/driver-trip-info/<driver_id>")
@login_required
def driver_trip_info(driver_id):
    with get_web_session() as session:
        today = date.today()
        driver = session.query(Driver).get(driver_id)
        if not driver:
            return jsonify({"error": "السائق غير موجود"})

        active_trips = session.query(WorkOrder).join(WorkOrderBus).filter(
            WorkOrderBus.driver_id == driver_id,
            WorkOrder.status == "active",
            WorkOrder.departure_date != None,
            WorkOrder.return_date != None,
            WorkOrder.departure_date <= today,
            WorkOrder.return_date >= today
        ).all()

        upcoming_trips = session.query(WorkOrder).join(WorkOrderBus).filter(
            WorkOrderBus.driver_id == driver_id,
            WorkOrder.status.in_(["active", "draft"]),
            WorkOrder.departure_date != None,
            WorkOrder.departure_date > today
        ).order_by(WorkOrder.departure_date).all()

        result = {
            "driver_name": driver.full_name_ar,
            "active_trips": [],
            "upcoming_trips": []
        }

        for t in active_trips:
            remaining = (t.return_date - today).days
            result["active_trips"].append({
                "order_number": t.order_number,
                "client": t.client.name_ar if t.client else "",
                "departure_date": t.departure_date.strftime('%Y-%m-%d'),
                "return_date": t.return_date.strftime('%Y-%m-%d'),
                "remaining_days": remaining
            })

        for t in upcoming_trips:
            days_until = (t.departure_date - today).days
            result["upcoming_trips"].append({
                "order_number": t.order_number,
                "client": t.client.name_ar if t.client else "",
                "departure_date": t.departure_date.strftime('%Y-%m-%d'),
                "return_date": t.return_date.strftime('%Y-%m-%d'),
                "days_until_start": days_until
            })

        return jsonify(result)


@movement_bp.route("/driver-trips")
@login_required
def driver_trips_overview():
    with get_web_session() as session:
        today = date.today()
        drivers = session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.full_name_ar).all()

        drivers_data = []
        for driver in drivers:
            active_trips = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status == "active",
                WorkOrder.departure_date != None,
                WorkOrder.return_date != None,
                WorkOrder.departure_date <= today,
                WorkOrder.return_date >= today
            ).all()

            upcoming_trips = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status.in_(["active", "draft"]),
                WorkOrder.departure_date != None,
                WorkOrder.departure_date > today
            ).order_by(WorkOrder.departure_date).all()

            completed_trips = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status == "active",
                WorkOrder.return_date != None,
                WorkOrder.return_date < today
            ).order_by(WorkOrder.return_date.desc()).limit(5).all()

            drivers_data.append({
                "driver": driver,
                "active_trips": active_trips,
                "upcoming_trips": upcoming_trips,
                "completed_trips": completed_trips
            })

        return render_template("movement/driver_trips.html", drivers_data=drivers_data, today=today)


# ============================================================
# ايقاف و تفعيل السائقين
# ============================================================

from src.core.models.vehicle_models import DriverSuspension

@movement_bp.route("/suspensions")
@login_required
def suspensions_list():
    with get_web_session() as session:
        search = request.args.get("search", "").strip()
        status_filter = request.args.get("status", "").strip()

        q = session.query(DriverSuspension).join(Driver, DriverSuspension.driver_id == Driver.id)
        if search:
            q = q.filter(
                (Driver.full_name_ar.ilike(f"%{search}%"))
                | (Driver.driver_number.ilike(f"%{search}%"))
            )
        if status_filter:
            q = q.filter(DriverSuspension.status == status_filter)
        suspensions = q.order_by(DriverSuspension.created_at.desc()).all()

        drivers = session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.full_name_ar).all()
        # v2.202: عدّاد «بانتظار الاعتماد» لمربع التنبيه المستقل
        pending_approval_count = session.query(func.count(Driver.id)).filter(
            Driver.is_deleted == False,
            Driver.approval_status == "pending",
        ).scalar() or 0
        today_str = date.today().strftime('%Y-%m-%d')
        return render_template("movement/suspensions.html",
                             page_title="ايقاف و تفعيل السائقين",
                             suspensions=suspensions,
                             drivers=drivers,
                             pending_approval_count=pending_approval_count,
                             search=search,
                             status_filter=status_filter,
                             today_str=today_str)


@movement_bp.route("/suspensions/toggle", methods=["POST"])
@login_required
def toggle_driver_status():
    with get_web_session() as session:
        driver_id = request.form.get("driver_id")
        reason = request.form.get("reason", "").strip()
        notes = request.form.get("notes", "").strip()
        suspension_date_str = request.form.get("suspension_date", "").strip()

        if not driver_id:
            flash("يجب اختيار السائق", "danger")
            return redirect(url_for("movement.suspensions_list"))

        driver = session.query(Driver).get(driver_id)
        if not driver:
            flash("السائق غير موجود", "danger")
            return redirect(url_for("movement.suspensions_list"))

        if suspension_date_str:
            suspension_date = date.fromisoformat(suspension_date_str)
        else:
            suspension_date = date.today()

        if driver.status not in ("active", "inactive"):
            state_label = {"pending": "بانتظار الاعتماد", "rejected": "مرفوض"}.get(driver.status, driver.status)
            flash(
                f"لا يمكن تغيير حالة السائق {driver.full_name_ar} يدويًا — حالته الحالية: {state_label}",
                "warning",
            )
            return redirect(url_for("movement.suspensions_list"))

        new_status = "inactive" if driver.status == "active" else "active"
        status_label = "ايقاف" if new_status == "inactive" else "تفعيل"

        suspension = DriverSuspension(
            driver_id=driver_id,
            status=new_status,
            suspension_date=suspension_date,
            reason=reason or None,
            notes=notes or None,
        )
        session.add(suspension)

        driver.status = new_status

        from src.core.models.hr_models import DriverContract
        active_contracts = session.query(DriverContract).filter(
            DriverContract.driver_id == driver_id,
            DriverContract.status == "active"
        ).all()
        for contract in active_contracts:
            contract.status = new_status

        if new_status == "inactive":
            log = session.query(VehicleDriverLog).filter(
                VehicleDriverLog.driver_id == driver_id,
                VehicleDriverLog.end_date == None
            ).first()
            if log:
                log.end_date = suspension_date
            vehicle = session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.driver_id == driver_id).first()
            if vehicle:
                vehicle.driver_id = None

        session.commit()
        flash(f"تم {status_label} السائق {driver.full_name_ar} بنجاح", "success")
        return redirect(url_for("movement.suspensions_list"))


# ============================================================
# v2.57 — الإيقافات والحوادث (حصر السيارات العاطلة عن العمل)
# ============================================================

STOPPAGE_CAUSE_META = {
    "accident": {"color": "danger", "icon": "bi-car-crash", "label": "حادث مروري"},
    "mechanical": {"color": "warning", "icon": "bi-tools", "label": "عطل ميكانيكي"},
    "electrical": {"color": "info", "icon": "bi-lightning-50", "label": "عطل كهربائي"},
    "maintenance": {"color": "primary", "icon": "bi-gear-wide-connected", "label": "صيانة"},
    "docs": {"color": "secondary", "icon": "bi-file-earmark-x", "label": "وثائق/تأمين"},
    "management": {"color": "dark", "icon": "bi-building", "label": "قرار إداري"},
    "other": {"color": "light", "icon": "bi-question-circle", "label": "أخرى"},
}


@movement_bp.route("/stoppages")
@login_required
def stoppages_list():
    with get_web_session() as session:
        state = request.args.get("state", "open").strip()
        cause_f = request.args.get("cause", "").strip()
        vehicle_f = request.args.get("vehicle", "").strip()
        q = request.args.get("q", "").strip()

        query = session.query(VehicleStoppage)
        if state == "open":
            query = query.filter(VehicleStoppage.closed == False)
        elif state == "closed":
            query = query.filter(VehicleStoppage.closed == True)

        if cause_f:
            query = query.filter(VehicleStoppage.cause == cause_f)
        if vehicle_f:
            query = query.filter(VehicleStoppage.vehicle_id == vehicle_f)
        if q:
            query = query.join(Vehicle, VehicleStoppage.vehicle_id == Vehicle.id).filter(
                or_(
                    Vehicle.plate_number.ilike(f"%{q}%"),
                    Vehicle.brand.ilike(f"%{q}%"),
                    Vehicle.model.ilike(f"%{q}%"),
                    Vehicle.emaar_number.ilike(f"%{q}%"),
                )
            )

        stoppages = query.order_by(
            VehicleStoppage.closed.asc(), VehicleStoppage.created_at.desc()
        ).all()

        open_count = session.query(func.count(VehicleStoppage.id)).filter(VehicleStoppage.closed == False).scalar() or 0
        temporary_count = session.query(func.count(VehicleStoppage.id)).filter(VehicleStoppage.closed == False, VehicleStoppage.kind == "temporary").scalar() or 0
        permanent_count = session.query(func.count(VehicleStoppage.id)).filter(VehicleStoppage.closed == False, VehicleStoppage.kind == "permanent").scalar() or 0
        accident_count = session.query(func.count(VehicleStoppage.id)).filter(VehicleStoppage.cause == "accident", VehicleStoppage.created_at >= date.today().replace(day=1)).scalar() or 0

        vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False).order_by(Vehicle.plate_number).all()
        today = date.today()

        return render_template("movement/stoppages.html",
                             page_title="الإيقافات والحوادث",
                             stoppages=stoppages,
                             state=state, cause_f=cause_f, vehicle_f=vehicle_f, q=q,
                             open_count=open_count,
                             temporary_count=temporary_count,
                             permanent_count=permanent_count,
                             accident_count=accident_count,
                             vehicles=vehicles,
                             today=today,
                             cause_meta=STOPPAGE_CAUSE_META)


@movement_bp.route("/stoppages/stop", methods=["POST"])
@login_required
def stoppages_stop():
    with get_web_session() as session:
        vehicle_id = request.form.get("vehicle_id", "").strip()
        kind = request.form.get("kind", "temporary").strip()
        cause = request.form.get("cause", "").strip()
        details = request.form.get("details", "").strip()
        stop_date_s = request.form.get("stop_date", "").strip()
        expected_return_s = request.form.get("expected_return", "").strip()

        if not vehicle_id:
            flash("يجب اختيار السيارة أولاً", "danger")
            return redirect(url_for("movement.stoppages_list"))
        if kind not in ("temporary", "permanent"):
            kind = "temporary"
        if cause not in STOPPAGE_CAUSE_META:
            cause = "other"

        vehicle = session.query(Vehicle).get(vehicle_id)
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("movement.stoppages_list"))
        if vehicle.status != "active":
            flash(f"السيارة {vehicle.plate_number} ليست ضمن الحركة النشطة (حالتها الحالية {vehicle.status})", "warning")
            return redirect(url_for("movement.stoppages_list"))
        if session.query(func.count(VehicleStoppage.id)).filter(VehicleStoppage.vehicle_id == vehicle_id, VehicleStoppage.closed == False).scalar():
            flash(f"توجد إيقاف مفتوح مسبقاً للسيارة {vehicle.plate_number}", "warning")
            return redirect(url_for("movement.stoppages_list"))

        try:
            stop_date = date.fromisoformat(stop_date_s) if stop_date_s else date.today()
        except ValueError:
            stop_date = date.today()
        if stop_date > date.today():
            flash("تاريخ الإيقاف لا يمكن أن يكون في المستقبل", "danger")
            return redirect(url_for("movement.stoppages_list", vehicle=vehicle_id))

        expected_return = None
        if kind == "temporary":
            if not expected_return_s:
                flash("يجب تحديد التاريخ المتوقع للعودة في الإيقاف المؤقت", "danger")
                return redirect(url_for("movement.stoppages_list", vehicle=vehicle_id))
            try:
                expected_return = date.fromisoformat(expected_return_s)
            except ValueError:
                expected_return = None
            if expected_return is None:
                flash("التاريخ المتوقع للعودة غير صالح", "danger")
                return redirect(url_for("movement.stoppages_list", vehicle=vehicle_id))
            if expected_return < stop_date:
                flash("التاريخ المتوقع للعودة قبل تاريخ الإيقاف", "danger")
                return redirect(url_for("movement.stoppages_list", vehicle=vehicle_id))

        unbound_driver = None
        if vehicle.driver_id:
            old_log = session.query(VehicleDriverLog).filter(
                VehicleDriverLog.vehicle_id == vehicle_id,
                VehicleDriverLog.end_date == None
            ).first()
            if old_log:
                old_log.end_date = stop_date
            drv = session.query(Driver).get(vehicle.driver_id)
            unbound_driver = drv.full_name_ar if drv else "سائق سابق"
            vehicle.driver_id = None

        sp = VehicleStoppage(
            vehicle_id=vehicle_id, kind=kind, cause=cause,
            cause_other=request.form.get("cause_other", "").strip() or None,
            details=details or None,
            stop_date=stop_date, expected_return=expected_return,
            bound_driver_name=unbound_driver,
            reported_by=(getattr(current_user, "full_name_ar", None) or current_user.username),
        )
        session.add(sp)
        session.flush()

        n_saved = 0
        for f in request.files.getlist("photos"):
            if not f or not f.filename:
                continue
            try:
                rel = save_image_upload(f, "vehicle_stoppages", max_mb=8)
            except ValueError as e:
                flash(str(e), "warning")
                continue
            session.add(VehicleStoppagePhoto(stoppage_id=sp.id, path=rel))
            n_saved += 1

        vehicle.status = "inactive"
        session.commit()

        msg = f"تم إيقاف السيارة {vehicle.plate_number} ({STOPPAGE_CAUSE_META[cause]['label']})"
        if unbound_driver:
            msg += f" — فُكّ ارتباط السائق {unbound_driver}"
        flash(msg, "success")
        return redirect(url_for("movement.stoppages_list", state="open"))


@movement_bp.route("/stoppages/<sp_id>/update", methods=["POST"])
@login_required
def stoppages_update(sp_id):
    with get_web_session() as session:
        sp = session.query(VehicleStoppage).get(sp_id)
        if not sp:
            flash("سجل الإيقاف غير موجود", "danger")
            return redirect(url_for("movement.stoppages_list"))

        details = request.form.get("details", "").strip()
        if details:
            sp.details = (sp.details + "\n" if sp.details else "") + details

        for f in request.files.getlist("photos"):
            if not f or not f.filename:
                continue
            try:
                rel = save_image_upload(f, "vehicle_stoppages", max_mb=8)
            except ValueError as e:
                flash(str(e), "warning")
                continue
            session.add(VehicleStoppagePhoto(stoppage_id=sp.id, path=rel))

        session.commit()
        flash("تم تحديث سجل الإيقاف", "success")
        return redirect(url_for("movement.stoppages_list"))


@movement_bp.route("/stoppages/<sp_id>/return", methods=["POST"])
@login_required
def stoppages_return(sp_id):
    with get_web_session() as session:
        sp = session.query(VehicleStoppage).get(sp_id)
        if not sp:
            flash("سجل الإيقاف غير موجود", "danger")
            return redirect(url_for("movement.stoppages_list"))
        if sp.closed:
            flash("هذا الإيقاف مغلق مسبقاً", "warning")
            return redirect(url_for("movement.stoppages_list", state="closed"))

        return_notes = request.form.get("return_notes", "").strip()
        actual_return_s = request.form.get("actual_return", "").strip()
        try:
            actual_return = date.fromisoformat(actual_return_s) if actual_return_s else date.today()
        except ValueError:
            actual_return = date.today()

        sp.closed = True
        sp.actual_return = actual_return
        sp.return_notes = return_notes or None
        sp.closed_by = (getattr(current_user, "full_name_ar", None) or current_user.username)

        vehicle = session.query(Vehicle).get(sp.vehicle_id)
        if vehicle and vehicle.status == "inactive":
            vehicle.status = "active"

        session.commit()
        plate = vehicle.plate_number if vehicle else ""
        flash(f"تم إعادة السيارة {plate} للخدمة بنجاح", "success")
        return redirect(url_for("movement.stoppages_list", state="closed"))


@movement_bp.route("/stoppages/photo/<photo_id>")
@login_required
def stoppage_photo(photo_id):
    with get_web_session() as session:
        photo = session.query(VehicleStoppagePhoto).get(photo_id)
        if not photo:
            abort(404)
        full = resolve_upload(photo.path)
        if not full:
            abort(404)
        return send_file(full, conditional=True)


@movement_bp.route("/stoppages/<sp_id>/photo/<photo_id>/delete", methods=["POST"])
@login_required
def stoppage_photo_delete(sp_id, photo_id):
    with get_web_session() as session:
        photo = session.query(VehicleStoppagePhoto).get(photo_id)
        if photo and photo.stoppage_id == sp_id:
            delete_upload(photo.path)
            session.delete(photo)
            session.commit()
        return jsonify({"ok": True})


# ============================================================
# v2.101: سجلات المركبات — كشف بيانات شامل لكل مركبة (قسم الحركة)
# ============================================================

FUEL_TYPES_AR = {
    "gasoline": "بنزين", "petrol": "بنزين", "diesel": "ديزل", "lpg": "غاز",
    "electric": "كهربائي", "hybrid": "هجين",
}
EXPENSE_TYPES_AR = {
    "maintenance": "صيانة", "insurance": "تأمين", "registration": "فحص وتسجيل",
    "fine": "غرامة", "toll": "رسوم طريق", "parking": "مواقف", "other": "أخرى",
}
MAINT_TYPES_AR = {
    "duster": "داستر", "oil_change": "تغيير زيت", "tires": "إطارات",
    "brakes": "فرامل", "battery": "بطارية", "general": "صيانة عامة", "other": "أخرى",
}
SEVERITY_AR = {"minor": "طفيف", "moderate": "متوسط", "major": "كبير"}
VEH_STATUS_AR = {
    "active": ("في الخدمة", "success"),
    "maintenance": ("في الصيانة", "warning"),
    "inactive": ("خارج الخدمة", "secondary"),
}
REQ_STATUS_AR = {
    "draft": "مسودة", "pending_maintenance": "بانتظار الصيانة",
    "pending_warehouse": "بانتظار المخزن", "in_progress": "قيد التنفيذ",
    "completed": "مكتمل", "cancelled": "ملغى",
}
STOPPAGE_CAUSES_AR = dict(STOPPAGE_CAUSES)


def _fuel_stats(fuels):
    """إحصاء الاستهلاك بطريقة ملء-إلى-ملء (بين تعزيزين متتاليين بعداد أكبر)."""
    rows = sorted(fuels, key=lambda r: (r.fuel_date, r.odometer_km or 0))
    total_l = sum(r.liters or 0 for r in rows)
    total_c = sum(r.total_cost or 0 for r in rows)
    km = used = 0.0
    per_row = {}
    prev = None
    for r in rows:
        if prev is not None and prev.odometer_km and r.odometer_km:
            d = r.odometer_km - prev.odometer_km
            if d > 0 and r.liters:
                km += d
                used += r.liters
                per_row[r.id] = d / r.liters
        if r.odometer_km:
            prev = r
    odo = [r.odometer_km for r in rows if r.odometer_km]
    return {
        "total_liters": total_l,
        "total_cost": total_c,
        "avg_price": (total_c / total_l) if total_l else None,
        "km_covered": km or ((max(odo) - min(odo)) if odo else 0.0),
        "km_per_l": (km / used) if km and used else None,
        "l_per_100": (used / km * 100.0) if km and used else None,
        "fills": len(rows),
        "per_row": per_row,
    }


def _dossier(session, v):
    """بيانات الكشف الشامل عن مركبة — مصدر واحد للصفحة والطباعة."""
    today = date.today()
    maint_simple = session.query(VehicleMaintenance).filter(
        VehicleMaintenance.vehicle_id == v.id
    ).order_by(VehicleMaintenance.maintenance_date.desc()).all()
    maint_logs = session.query(MaintenanceLog).filter(
        MaintenanceLog.vehicle_id == v.id
    ).order_by(MaintenanceLog.log_date.desc()).all()
    maint_reqs = session.query(MaintenanceRequest).filter(
        MaintenanceRequest.vehicle_id == v.id
    ).order_by(MaintenanceRequest.request_date.desc()).all()

    maint_rows = []
    for m in maint_simple:
        maint_rows.append({
            "date": m.maintenance_date,
            "kind": MAINT_TYPES_AR.get(m.maintenance_type, m.maintenance_type),
            "desc": m.description,
            "km": None,
            "cost": m.cost or 0,
            "by": m.performed_by or "-",
            "status": {"completed": "مكتملة", "pending": "قيد التنفيذ"}.get(m.status, m.status),
            "ref": "",
        })
    for lg in maint_logs:
        maint_rows.append({
            "date": lg.log_date,
            "kind": MAINT_TYPES_AR.get(lg.maintenance_type, lg.maintenance_type),
            "desc": lg.description or "",
            "km": lg.km_reading,
            "cost": lg.cost or 0,
            "by": lg.performed_by or "-",
            "status": "",
            "ref": (lg.request.request_number if lg.request else ""),
        })
    maint_rows.sort(key=lambda r: r["date"] or today, reverse=True)
    maint_total = sum(r["cost"] for r in maint_rows)

    breakdowns = session.query(VehicleBreakdown).filter(
        VehicleBreakdown.vehicle_id == v.id
    ).order_by(VehicleBreakdown.breakdown_date.desc()).all()
    breakdown_total = sum(b.cost or 0 for b in breakdowns)
    open_breakdowns = sum(1 for b in breakdowns if not b.resolved)

    expenses = session.query(VehicleExpense).filter(
        VehicleExpense.vehicle_id == v.id
    ).order_by(VehicleExpense.expense_date.desc()).all()
    expense_total = sum(e.amount or 0 for e in expenses)
    by_type = {}
    for e in expenses:
        by_type[e.expense_type] = by_type.get(e.expense_type, 0.0) + (e.amount or 0)
    expense_by_type = [
        (EXPENSE_TYPES_AR.get(k, k), val)
        for k, val in sorted(by_type.items(), key=lambda kv: -kv[1])
    ]

    fuels = session.query(VehicleFuel).filter(
        VehicleFuel.vehicle_id == v.id
    ).order_by(VehicleFuel.fuel_date.desc()).all()
    fuel = _fuel_stats(fuels)

    parts = session.query(VehicleSparePart).filter(
        VehicleSparePart.vehicle_id == v.id
    ).order_by(VehicleSparePart.usage_date.desc()).all()
    parts_total = sum(p.total_price or 0 for p in parts)

    documents = session.query(VehicleDocument).filter(
        VehicleDocument.vehicle_id == v.id
    ).order_by(VehicleDocument.expiry_date.desc()).all()

    driver_logs = session.query(VehicleDriverLog).filter(
        VehicleDriverLog.vehicle_id == v.id
    ).order_by(VehicleDriverLog.start_date.desc()).all()

    stoppages = session.query(VehicleStoppage).filter(
        VehicleStoppage.vehicle_id == v.id
    ).order_by(VehicleStoppage.stop_date.desc()).all()
    open_stop = next((s for s in stoppages if not s.closed), None)

    trip_rows = session.query(WorkOrderBus, WorkOrder).join(
        WorkOrder, WorkOrderBus.work_order_id == WorkOrder.id
    ).filter(
        WorkOrderBus.vehicle_id == v.id, WorkOrder.is_deleted == False
    ).order_by(WorkOrder.departure_date.desc()).all()
    trips = [{
        "date": wo.departure_date,
        "frm": wo.trip_from or "-",
        "to": wo.trip_to or "-",
        "km": wo.estimated_distance or 0,
        "bus": wob.bus_number or "-",
    } for wob, wo in trip_rows]
    trips_km = sum(t["km"] for t in trips)

    totals = {
        "expense": expense_total,
        "fuel": fuel["total_cost"],
        "maint": maint_total,
        "breakdown": breakdown_total,
        "parts": parts_total,
    }
    totals["grand"] = sum(totals.values())

    dates = [r["date"] for r in maint_rows if r["date"]]
    status_label, status_cls = VEH_STATUS_AR.get(v.status, (v.status, "secondary"))
    return {
        "v": v,
        "vtype": v.vehicle_type.name_ar if v.vehicle_type else "-",
        "driver": v.driver,
        "status_label": status_label,
        "status_cls": status_cls,
        "fuel_type_ar": FUEL_TYPES_AR.get(v.fuel_type or "gasoline", v.fuel_type or "-"),
        "age": (today.year - v.year) if v.year else None,
        "ins_days": (v.insurance_expiry - today).days if v.insurance_expiry else None,
        "reg_days": (v.registration_expiry - today).days if v.registration_expiry else None,
        "maint_rows": maint_rows,
        "maint_total": maint_total,
        "maint_reqs": maint_reqs,
        "maint_types": MAINT_TYPES_AR,
        "req_status": REQ_STATUS_AR,
        "breakdowns": breakdowns,
        "severity": SEVERITY_AR,
        "breakdown_total": breakdown_total,
        "open_breakdowns": open_breakdowns,
        "expenses": expenses,
        "expense_types": EXPENSE_TYPES_AR,
        "expense_by_type": expense_by_type,
        "expense_total": expense_total,
        "fuels": fuels,
        "fuel": fuel,
        "parts": parts,
        "parts_total": parts_total,
        "documents": documents,
        "driver_logs": driver_logs,
        "stoppages": stoppages,
        "causes": STOPPAGE_CAUSES_AR,
        "open_stop": open_stop,
        "trips": trips,
        "trips_km": trips_km,
        "totals": totals,
        "last_maint": max(dates) if dates else None,
        "generated_at": datetime.utcnow(),
    }


@movement_bp.route("/vehicles-records")
@login_required
def vehicles_records():
    """فهرس سجلات المركبات — لكل مركبة سجل واحد يجمع كل بياناتها."""
    with get_web_session() as session:
        vehicles = session.query(Vehicle).filter(
            Vehicle.is_deleted == False
        ).order_by(Vehicle.plate_number.asc()).all()
        fleet = []
        for v in vehicles:
            fuel_t = session.query(func.coalesce(func.sum(VehicleFuel.total_cost), 0.0)).filter(
                VehicleFuel.vehicle_id == v.id).scalar() or 0.0
            exp_t = session.query(func.coalesce(func.sum(VehicleExpense.amount), 0.0)).filter(
                VehicleExpense.vehicle_id == v.id).scalar() or 0.0
            maint_t = session.query(func.coalesce(func.sum(VehicleMaintenance.cost), 0.0)).filter(
                VehicleMaintenance.vehicle_id == v.id).scalar() or 0.0
            fleet.append({"v": v, "fuel_total": fuel_t, "expense_total": exp_t,
                          "maint_total": maint_t})
        totals = {
            "count": len(fleet),
            "active": sum(1 for f in fleet if f["v"].status == "active"),
            "fuel": sum(f["fuel_total"] for f in fleet),
            "expense": sum(f["expense_total"] for f in fleet),
            "maint": sum(f["maint_total"] for f in fleet),
        }
        return render_template(
            "movement/vehicle_records.html",
            page_title="سجلات المركبات",
            fleet=fleet, totals=totals, status_map=VEH_STATUS_AR,
        )


@movement_bp.route("/vehicles-report")
@login_required
def vehicles_report():
    """تقرير أسطول قابل لتحديد الأعمدة — يختلف عن سجل المركبة التفصيلي."""
    column_defs = [
        ("plate_number", "رقم اللوحة"), ("emaar_number", "رقم إعمار"),
        ("vehicle_type", "نوع السيارة"), ("city", "المدينة"),
        ("brand", "الماركة"), ("model", "الموديل"), ("year", "السنة"),
        ("color", "اللون"), ("engine_number", "رقم المحرك"),
        ("chassis_number", "رقم الهيكل"), ("fuel_type", "نوع الوقود"),
        ("tank_capacity", "سعة الخزان"), ("horsepower", "القوة بالحصان"),
        ("country_of_manufacture", "بلد الصنع"), ("seats_count", "عدد المقاعد"),
        ("current_km", "الكيلومترات الحالية"), ("insurance_company", "شركة التأمين"),
        ("insurance_expiry", "تاريخ التأمين"), ("registration_expiry", "الفحص الفني"),
        ("status", "الحالة"), ("notes", "ملاحظات"),
    ]
    valid_keys = {key for key, _ in column_defs}
    selected = [key for key in request.args.getlist("columns") if key in valid_keys]
    if not selected:
        selected = [key for key, _ in column_defs]
    search = request.args.get("search", "").strip()
    type_id = request.args.get("type_id", "").strip()

    with get_web_session() as session:
        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).order_by(VehicleType.name_ar).all()
        q = session.query(Vehicle).filter(Vehicle.is_deleted == False)
        if search:
            q = q.filter(
                (Vehicle.plate_number.ilike(f"%{search}%"))
                | (Vehicle.emaar_number.ilike(f"%{search}%"))
            )
        if type_id:
            q = q.filter(Vehicle.vehicle_type_id == type_id)
        vehicles = q.order_by(Vehicle.plate_number.asc()).all()
        rows = []
        fuel_names = {"gasoline": "بنزين", "diesel": "ديزل", "electric": "كهربائي", "hybrid": "هايبرد"}
        for v in vehicles:
            rows.append({
                "plate_number": v.plate_number, "emaar_number": v.emaar_number,
                "vehicle_type": v.vehicle_type.name_ar if v.vehicle_type else None,
                "city": v.city, "brand": v.brand, "model": v.model, "year": v.year,
                "color": v.color, "engine_number": v.engine_number, "chassis_number": v.chassis_number,
                "fuel_type": fuel_names.get(v.fuel_type, v.fuel_type), "tank_capacity": v.tank_capacity,
                "horsepower": v.horsepower, "country_of_manufacture": v.country_of_manufacture,
                "seats_count": v.seats_count, "current_km": v.current_km,
                "insurance_company": v.insurance_company,
                "insurance_expiry": v.insurance_expiry.strftime("%d/%m/%Y") if v.insurance_expiry else None,
                "registration_expiry": v.registration_expiry.strftime("%d/%m/%Y") if v.registration_expiry else None,
                "status": VEH_STATUS_AR.get(v.status, v.status), "notes": v.notes,
            })
        return render_template(
            "movement/vehicles_report.html", page_title="تقرير المركبات",
            column_defs=column_defs, selected=selected, rows=rows,
            vehicle_types=vehicle_types, search=search, type_id=type_id,
        )


@movement_bp.route("/vehicle/<vehicle_id>/record")
@login_required
def vehicle_record(vehicle_id):
    """الكشف الشامل: فنية + صيانة + أعطال + وقود/استهلاك + مصروفات + رحلات ..."""
    with get_web_session() as session:
        v = session.query(Vehicle).filter(
            Vehicle.id == vehicle_id, Vehicle.is_deleted == False
        ).first()
        if not v:
            abort(404)
        data = _dossier(session, v)
        return render_template(
            "movement/vehicle_record.html",
            page_title=f"كشف بيانات المركبة {v.plate_number}",
            **data,
        )


@movement_bp.route("/vehicle/<vehicle_id>/record/print")
@login_required
def vehicle_record_print(vehicle_id):
    """طباعة الكشف الشامل عن مركبة (A4)."""
    with get_web_session() as session:
        v = session.query(Vehicle).filter(
            Vehicle.id == vehicle_id, Vehicle.is_deleted == False
        ).first()
        if not v:
            abort(404)
        data = _dossier(session, v)
        return render_template(
            "movement/vehicle_record_print.html",
            page_title=f"كشف بيانات المركبة {v.plate_number}",
            **data,
        )

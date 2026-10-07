from flask import Blueprint, render_template, redirect, url_for, request, flash, jsonify, send_file, abort
from flask_login import login_required, current_user
from src.core.database.connection import get_web_session
from src.core.models.vehicle_models import (
    Vehicle, VehicleDriverLog, VehicleStoppage, VehicleStoppagePhoto, STOPPAGE_CAUSES,
)
from src.core.models.base_models import Driver
from src.web.routes.marketing import WorkOrder, Trip, WorkOrderBus
from src.core.utils.uploads import save_image_upload, resolve_upload, delete_upload
from sqlalchemy import func, and_, or_
from datetime import date, datetime, timedelta

movement_bp = Blueprint("movement", __name__, url_prefix="/movement")


def _pending_movement_orders(session):
    """v2.76: الأوامر بانتظار اعتماد الحركة — مصدر واحد للعدّاد والبلاطة
    (يمنع اختلاف رقم البطاقة عن محتوى لوحة التنبيهات)."""
    return session.query(WorkOrder).filter(
        WorkOrder.status == "marketing_approved",
        WorkOrder.is_deleted == False,
    ).order_by(WorkOrder.created_at.desc()).all()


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

        # المرحلة الثالثة: التنبيه قبل الانتهاء بـ 7 أيام (يشمل المنتهية سابقًا)
        ALERT_DAYS = 7
        alert_limit = today + timedelta(days=ALERT_DAYS)

        expired_licenses_count = 0
        for d in session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").all():
            if d.license_expiry_date and d.license_expiry_date <= alert_limit:
                expired_licenses_count += 1

        expired_contracts_count = session.query(func.count(DriverContract.id)).filter(
            DriverContract.status == "active",
            DriverContract.end_date.isnot(None),
            DriverContract.end_date <= alert_limit,
        ).scalar() or 0

        expired_insurance_count = session.query(func.count(Vehicle.id)).filter(
            Vehicle.status == "active",
            Vehicle.insurance_expiry.isnot(None),
            Vehicle.insurance_expiry <= alert_limit,
        ).scalar() or 0

        expiring_registration_count = session.query(func.count(Vehicle.id)).filter(
            Vehicle.registration_expiry.isnot(None),
            Vehicle.registration_expiry <= alert_limit,
        ).scalar() or 0

        approval_pending_count = session.query(func.count(Driver.id)).filter(
            Driver.is_deleted == False,
            Driver.approval_status == "pending",
        ).scalar() or 0
        approval_rejected_count = session.query(func.count(Driver.id)).filter(
            Driver.is_deleted == False,
            Driver.approval_status == "rejected",
        ).scalar() or 0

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
        return render_template("movement/binding.html",
                             page_title="ربط السائق بالمركبة",
                             vehicles=vehicles,
                             drivers=drivers,
                             logs=logs,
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

        log = VehicleDriverLog(
            vehicle_id=vehicle_id,
            driver_id=driver_id,
            start_date=date.today(),
        )
        session.add(log)
        vehicle.driver_id = driver_id
        session.commit()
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

        vehicle.driver_id = None
        session.commit()
        flash(f"تم تفريغ السيارة {vehicle.plate_number} بنجاح", "success")
        return redirect(url_for("movement.driver_vehicle_binding"))


@movement_bp.route("/api/available-vehicles")
@login_required
def available_vehicles():
    start_date = request.args.get("start_date")
    end_date = request.args.get("end_date")

    with get_web_session() as session:
        q = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.status == "active"
        )

        if start_date and end_date:
            try:
                sd = datetime.strptime(start_date, "%Y-%m-%d").date()
                ed = datetime.strptime(end_date, "%Y-%m-%d").date()

                busy_vehicle_ids = session.query(WorkOrderBus.vehicle_id).join(
                    WorkOrder
                ).filter(
                    WorkOrder.status.in_(["active", "draft"]),
                    WorkOrderBus.vehicle_id != None,
                    or_(
                        and_(WorkOrder.departure_date <= ed, WorkOrder.return_date >= sd),
                        WorkOrder.departure_date == None
                    )
                ).subquery()

                q = q.filter(Vehicle.id.notin_(busy_vehicle_ids))
            except ValueError:
                pass

        vehicles = q.order_by(Vehicle.plate_number).all()
        result = []
        today = date.today()
        for v in vehicles:
            driver_status = ""
            if v.driver:
                active_trip = session.query(WorkOrder).join(WorkOrderBus).filter(
                    WorkOrderBus.driver_id == v.driver_id,
                    WorkOrder.status.in_(["active"]),
                    WorkOrder.departure_date != None,
                    WorkOrder.return_date != None,
                    WorkOrder.departure_date <= today,
                    WorkOrder.return_date >= today
                ).first()
                if active_trip:
                    driver_status = f"في رحلة حتى {active_trip.return_date.strftime('%Y-%m-%d')}"
                else:
                    upcoming_trip = session.query(WorkOrder).join(WorkOrderBus).filter(
                        WorkOrderBus.driver_id == v.driver_id,
                        WorkOrder.status.in_(["active", "draft"]),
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

        return jsonify({
            "pending_movement": pending_movement,
            "ending_today": ending_today,
            "ending_soon": ending_soon,
            "starting_today": starting_today,
            "starting_soon": starting_soon,
            "stoppages_overdue": stoppages_overdue,
            "stoppages_soon": stoppages_soon
        })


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
        today_str = date.today().strftime('%Y-%m-%d')
        return render_template("movement/suspensions.html",
                             page_title="ايقاف و تفعيل السائقين",
                             suspensions=suspensions,
                             drivers=drivers,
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

from datetime import date, datetime
import re
from sqlalchemy import Integer, cast
from sqlalchemy.exc import IntegrityError

from flask import Blueprint, render_template, redirect, url_for, request, flash, jsonify, session as flask_session
from flask_login import login_required, current_user
from src.core.database.connection import session_scope
from src.core.models.base_models import Warehouse, Item, StockTransaction, generate_uuid, VehicleType, Driver, User, Role
from src.core.models.vehicle_models import (
    Vehicle, InsuranceCompany, VehicleMaintenance, VehicleBreakdown,
    VehicleExpense, VehicleFuel, VehicleSparePart,
    VehicleDocument, VehicleDriverLog, VehicleStoppage,
)

vehicle_bp = Blueprint("vehicles", __name__, url_prefix="/vehicles")


@vehicle_bp.route("/")
@login_required
def vehicle_dashboard():
    with session_scope() as session:
        today = date.today()

        total_vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False).count()
        active_vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.status == "active").count()
        maintenance_vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.status == "maintenance").count()
        inactive_vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.status == "inactive").count()

        pending_maintenance = session.query(VehicleMaintenance).filter(
            VehicleMaintenance.status.in_(["pending", "in_progress"])
        ).count()

        from datetime import timedelta
        expiring_insurance = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.insurance_expiry <= today + timedelta(days=30),
            Vehicle.insurance_expiry >= today,
        ).count()
        expiring_registration = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.registration_expiry <= today + timedelta(days=30),
            Vehicle.registration_expiry >= today,
        ).count()
        expired_insurance = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.insurance_expiry < today,
        ).count()
        expired_registration = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.registration_expiry < today,
        ).count()

        unresolved_breakdowns = session.query(VehicleBreakdown).filter(
            VehicleBreakdown.resolved == False
        ).count()

        month_start = today.replace(day=1)
        total_expenses = session.query(VehicleExpense).filter(
            VehicleExpense.expense_date >= month_start
        ).with_entities(
            __import__("sqlalchemy").func.sum(VehicleExpense.amount)
        ).scalar() or 0

        total_fuel = session.query(VehicleFuel).filter(
            VehicleFuel.fuel_date >= month_start
        ).with_entities(
            __import__("sqlalchemy").func.sum(VehicleFuel.total_cost)
        ).scalar() or 0

        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).all()
        recent_maintenance = session.query(VehicleMaintenance).order_by(
            VehicleMaintenance.created_at.desc()
        ).limit(6).all()

        assigned_count = session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.driver_id.isnot(None)).count()

        from sqlalchemy import func as sa_func
        open_stoppages_count = session.query(sa_func.count(VehicleStoppage.id)).filter(
            VehicleStoppage.closed == False
        ).scalar() or 0

        return render_template("vehicles/dashboard.html",
            total_vehicles=total_vehicles,
            active_vehicles=active_vehicles,
            maintenance_vehicles=maintenance_vehicles,
            inactive_vehicles=inactive_vehicles,
            pending_maintenance=pending_maintenance,
            expiring_insurance=expiring_insurance,
            expiring_registration=expiring_registration,
            expired_insurance=expired_insurance,
            expired_registration=expired_registration,
            unresolved_breakdowns=unresolved_breakdowns,
            total_expenses=total_expenses,
            total_fuel=total_fuel,
            vehicle_types=vehicle_types,
            recent_maintenance=recent_maintenance,
            assigned_count=assigned_count,
            open_stoppages_count=open_stoppages_count,
            today=today,
        )


@vehicle_bp.route("/list")
@login_required
def vehicle_list():
    with session_scope() as session:
        search = request.args.get("search", "").strip()
        type_id = request.args.get("type_id", "").strip()
        status = request.args.get("status", "").strip()

        sort_fields = {
            "plate_number": Vehicle.plate_number, "chassis_number": Vehicle.chassis_number, "emaar_number": cast(Vehicle.emaar_number, Integer),
            "has_vehicle_manual": Vehicle.has_vehicle_manual,
            "vehicle_type": VehicleType.name_ar,
            "brand": Vehicle.brand, "model": Vehicle.model, "year": Vehicle.year,
            "seats_count": Vehicle.seats_count, "status": Vehicle.status,
            "insurance_expiry": Vehicle.insurance_expiry,
            "registration_expiry": Vehicle.registration_expiry,
            "created_at": Vehicle.created_at,
        }
        sort_key = request.args.get("sort", "").strip()
        sort_dir = request.args.get("dir", "").strip().lower()
        if request.args.get("clear_sort") == "1":
            flask_session.pop("vehicle_list_sort", None)
            sort_key, sort_dir = "created_at", "desc"
        elif sort_key in sort_fields and sort_dir in ("asc", "desc"):
            flask_session["vehicle_list_sort"] = {"key": sort_key, "dir": sort_dir}
        else:
            saved_sort = flask_session.get("vehicle_list_sort", {})
            sort_key, sort_dir = saved_sort.get("key", "created_at"), saved_sort.get("dir", "desc")
            if sort_key not in sort_fields or sort_dir not in ("asc", "desc"):
                sort_key, sort_dir = "created_at", "desc"

        q = session.query(Vehicle).filter(Vehicle.is_deleted == False)
        if sort_key == "vehicle_type":
            q = q.join(VehicleType, Vehicle.vehicle_type_id == VehicleType.id)
        if search:
            q = q.filter(
                (Vehicle.plate_number.ilike(f"%{search}%"))
                | (Vehicle.chassis_number.ilike(f"%{search}%"))
                | (Vehicle.emaar_number.ilike(f"%{search}%"))
                | (Vehicle.brand.ilike(f"%{search}%"))
                | (Vehicle.model.ilike(f"%{search}%"))
            )
        if type_id:
            q = q.filter(Vehicle.vehicle_type_id == type_id)
        if status:
            q = q.filter(Vehicle.status == status)

        order_column = sort_fields[sort_key]
        vehicles = q.order_by(order_column.asc() if sort_dir == "asc" else order_column.desc()).all()
        total_count = session.query(Vehicle).filter(Vehicle.is_deleted == False).count()
        all_emaar_values = [row[0] for row in session.query(Vehicle.emaar_number).filter(
            Vehicle.is_deleted == False,
            Vehicle.emaar_number.isnot(None),
        ).all()]
        emaar_numbers = sorted({int(value) for value in all_emaar_values if str(value).strip().isdigit()})
        emaar_start = emaar_numbers[0] if emaar_numbers else None
        emaar_end = emaar_numbers[-1] if emaar_numbers else None
        missing_emaar_numbers = (
            [number for number in range(emaar_start, emaar_end + 1) if number not in set(emaar_numbers)]
            if emaar_start is not None else []
        )
        no_manual_count = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.has_vehicle_manual == False,
        ).count()
        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).all()
        open_stops = session.query(VehicleStoppage).filter(VehicleStoppage.closed == False).all()
        open_stop_map = {s.vehicle_id: s for s in open_stops}
        return render_template("vehicles/list.html",
            vehicles=vehicles, vehicle_types=vehicle_types,
            search=search, type_id=type_id, status=status,
            open_stop_map=open_stop_map,
            total_count=total_count, no_manual_count=no_manual_count,
            missing_emaar_numbers=missing_emaar_numbers,
            emaar_start=emaar_start, emaar_end=emaar_end,
            sort_key=sort_key, sort_dir=sort_dir,
        )


@vehicle_bp.route("/expiring-insurance")
@login_required
def expiring_insurance():
    with session_scope() as session:
        from datetime import timedelta
        today = date.today()
        vehicles = session.query(Vehicle).filter(
            Vehicle.is_deleted == False,
            Vehicle.insurance_expiry.isnot(None),
            Vehicle.insurance_expiry <= today + timedelta(days=30),
        ).order_by(Vehicle.insurance_expiry).all()
        return render_template("vehicles/expiring_list.html",
            vehicles=vehicles, today=today,
            list_title="تأمين المركبات المنتهي قريباً",
            list_icon="shield-check",
            date_field="insurance_expiry",
        )


@vehicle_bp.route("/expiring-registration")
@login_required
def expiring_registration():
    with session_scope() as session:
        from datetime import timedelta
        today = date.today()
        search = request.args.get("search", "").strip()
        saved_sort = flask_session.get("vehicle_inspection_sort", {})
        sort_key = request.args.get("sort", "").strip() or saved_sort.get("key", "expiry")
        sort_dir = request.args.get("direction", "").strip().lower() or saved_sort.get("dir", "asc")
        sort_fields = {
            "plate": Vehicle.plate_number,
            "emaar": cast(Vehicle.emaar_number, Integer),
            "brand": Vehicle.brand,
            "model": Vehicle.model,
            "type": VehicleType.name_ar,
            "expiry": Vehicle.registration_expiry,
        }
        if sort_key not in sort_fields:
            sort_key = "expiry"
        if sort_dir not in ("asc", "desc"):
            sort_dir = "asc"
        flask_session["vehicle_inspection_sort"] = {"key": sort_key, "dir": sort_dir}
        query = session.query(Vehicle).filter(Vehicle.is_deleted == False)
        if search:
            query = query.filter(
                (Vehicle.plate_number.ilike(f"%{search}%"))
                | (Vehicle.emaar_number.ilike(f"%{search}%"))
                | (Vehicle.brand.ilike(f"%{search}%"))
                | (Vehicle.model.ilike(f"%{search}%"))
                | Vehicle.vehicle_type.has(VehicleType.name_ar.ilike(f"%{search}%"))
            )
        if sort_key == "type":
            query = query.outerjoin(VehicleType, Vehicle.vehicle_type_id == VehicleType.id)
        selected_present = "selected" in request.args
        selected_ids = [value.strip() for value in request.args.get("selected", "").split(",") if value.strip()]
        if selected_present:
            query = query.filter(Vehicle.id.in_(selected_ids))
        vehicles = query.order_by((sort_fields[sort_key].desc() if sort_dir == "desc" else sort_fields[sort_key].asc())).all()
        return render_template("vehicles/expiring_list.html",
            vehicles=vehicles, today=today,
            list_title="قائمة الفحص الفني للمركبات",
            list_icon="clipboard2-check",
            date_field="registration_expiry",
            search=search,
            sort_key=sort_key,
            sort_dir=sort_dir,
            print_endpoint="vehicles.expiring_registration_print",
        )


@vehicle_bp.route("/expiring-registration/print")
@login_required
def expiring_registration_print():
    with session_scope() as session:
        from datetime import timedelta
        today = date.today()
        search = request.args.get("search", "").strip()
        saved_sort = flask_session.get("vehicle_inspection_sort", {})
        sort_key = request.args.get("sort", "").strip() or saved_sort.get("key", "expiry")
        sort_dir = request.args.get("direction", "").strip().lower() or saved_sort.get("dir", "asc")
        sort_fields = {
            "plate": Vehicle.plate_number,
            "emaar": cast(Vehicle.emaar_number, Integer),
            "brand": Vehicle.brand,
            "model": Vehicle.model,
            "type": VehicleType.name_ar,
            "expiry": Vehicle.registration_expiry,
        }
        if sort_key not in sort_fields:
            sort_key = "expiry"
        if sort_dir not in ("asc", "desc"):
            sort_dir = "asc"
        flask_session["vehicle_inspection_sort"] = {"key": sort_key, "dir": sort_dir}
        columns_allowed = ("plate", "chassis", "emaar", "model", "type", "expiry", "remaining", "status")
        columns = [c for c in request.args.get("columns", "").split(",") if c in columns_allowed]
        if not columns:
            columns = list(columns_allowed)
        query = session.query(Vehicle).filter(Vehicle.is_deleted == False)
        if search:
            query = query.filter(
                (Vehicle.plate_number.ilike(f"%{search}%"))
                | (Vehicle.emaar_number.ilike(f"%{search}%"))
                | (Vehicle.brand.ilike(f"%{search}%"))
                | (Vehicle.model.ilike(f"%{search}%"))
                | Vehicle.vehicle_type.has(VehicleType.name_ar.ilike(f"%{search}%"))
            )
        if sort_key == "type":
            query = query.outerjoin(VehicleType, Vehicle.vehicle_type_id == VehicleType.id)
        selected_present = "selected" in request.args
        selected_ids = [value.strip() for value in request.args.get("selected", "").split(",") if value.strip()]
        if selected_present:
            query = query.filter(Vehicle.id.in_(selected_ids))
        vehicles = query.order_by((sort_fields[sort_key].desc() if sort_dir == "desc" else sort_fields[sort_key].asc())).all()
        executive_approver = (
            session.query(User)
            .join(Role, User.role_id == Role.id)
            .filter(User.is_active == True, User.is_deleted == False, Role.name.ilike("system administrator"))
            .order_by(User.username.asc())
            .first()
        )
        return render_template(
            "vehicles/expiring_print.html",
            vehicles=vehicles,
            today=today,
            search=search,
            sort_key=sort_key,
            sort_dir=sort_dir,
            columns=columns,
            executive_approver=executive_approver,
            report_title="تقرير الفحص الفني للمركبات",
        )


@vehicle_bp.route("/renewals", methods=["GET", "POST"])
@login_required
def vehicle_renewals():
    """تجديد جماعي لتأمين المركبات أو فحصها الفني حسب الفلاتر."""
    kind = request.form.get("kind", request.args.get("kind", "insurance"))
    if kind not in ("insurance", "registration"):
        kind = "insurance"
    search = request.form.get("search", request.args.get("search", "")).strip()
    type_id = request.form.get("type_id", request.args.get("type_id", "")).strip()
    renewal_date = request.form.get("renewal_date", request.args.get("renewal_date", "")).strip()
    field = Vehicle.insurance_expiry if kind == "insurance" else Vehicle.registration_expiry

    with session_scope() as session:
        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).order_by(VehicleType.name_ar).all()
        all_count = session.query(Vehicle).filter(Vehicle.is_deleted == False).count()
        q = session.query(Vehicle).filter(Vehicle.is_deleted == False)
        if search:
            q = q.filter(
                (Vehicle.plate_number.ilike(f"%{search}%"))
                | (Vehicle.emaar_number.ilike(f"%{search}%"))
            )
        if type_id:
            q = q.filter(Vehicle.vehicle_type_id == type_id)

        if request.method == "POST":
            new_date = _parse_date(renewal_date)
            if not new_date:
                flash("يرجى إدخال تاريخ التجديد", "danger")
            else:
                vehicles_to_update = q.all()
                for vehicle in vehicles_to_update:
                    setattr(vehicle, field.key, new_date)
                session.commit()
                flash(f"تم تحديث تاريخ {('التأمين' if kind == 'insurance' else 'الفحص الفني')} لـ {len(vehicles_to_update)} مركبة", "success")
                return redirect(url_for("vehicles.vehicle_renewals", kind=kind, search=search, type_id=type_id, renewal_date=renewal_date))

        vehicles = q.order_by(Vehicle.plate_number).all()
        today = date.today()
        return render_template(
            "vehicles/renewals.html",
            vehicles=vehicles,
            vehicle_types=vehicle_types,
            kind=kind,
            search=search,
            type_id=type_id,
            renewal_date=renewal_date,
            field_name="insurance_expiry" if kind == "insurance" else "registration_expiry",
            today=today,
            all_count=all_count,
            filtered_count=len(vehicles),
        )


@vehicle_bp.route("/add", methods=["GET", "POST"])
@login_required
def vehicle_add():
    with session_scope() as session:
        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).all()
        drivers = session.query(Driver).filter(
            Driver.is_deleted == False,
            Driver.status == "active"
        ).all()
        insurance_companies = session.query(InsuranceCompany).order_by(InsuranceCompany.name).all()

        if request.method == "POST":
            plate_number = request.form.get("plate_number", "").strip()
            plate_number = _normalize_plate(plate_number)
            city = request.form.get("city", "").strip() or "8"
            vehicle_type_id = request.form.get("vehicle_type_id", "").strip()
            if not plate_number or not vehicle_type_id:
                flash("رقم اللوحة ونوع السيارة مطلوبان", "danger")
                return render_template("vehicles/form.html",
                    vehicle_types=vehicle_types, drivers=drivers, insurance_companies=insurance_companies, vehicle=None,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})
            if not plate_number.isdigit():
                flash("رقم اللوحة يجب أن يتكون من أرقام فقط", "danger")
                return render_template("vehicles/form.html",
                    vehicle_types=vehicle_types, drivers=drivers, insurance_companies=insurance_companies, vehicle=None,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})
            if session.query(Vehicle).filter(Vehicle.plate_number == plate_number).first():
                flash("لا يمكن إضافة سيارة مكررة بنفس رقم اللوحة", "danger")
                return render_template("vehicles/form.html",
                    vehicle_types=vehicle_types, drivers=drivers, insurance_companies=insurance_companies, vehicle=None,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})

            new_driver_id = request.form.get("driver_id", "").strip() or None

            vehicle = Vehicle(
                plate_number=plate_number,
                city=city,
                emaar_number=request.form.get("emaar_number", "").strip() or None,
                vehicle_type_id=vehicle_type_id,
                brand=request.form.get("brand", "").strip() or None,
                model=request.form.get("model", "").strip() or None,
                year=int(request.form.get("year") or 0) or None,
                color=request.form.get("color", "").strip() or None,
                engine_number=request.form.get("engine_number", "").strip() or None,
                chassis_number=request.form.get("chassis_number", "").strip() or None,
                has_vehicle_manual=request.form.get("has_vehicle_manual") == "1",
                fuel_type=request.form.get("fuel_type", "gasoline"),
                tank_capacity=_parse_float(request.form.get("tank_capacity")),
                horsepower=int(request.form.get("horsepower") or 0) or None,
                country_of_manufacture=request.form.get("country_of_manufacture", "").strip() or None,
                seats_count=int(request.form.get("seats_count") or 0) or None,
                current_km=_parse_float(request.form.get("current_km")),
                insurance_expiry=_parse_date(request.form.get("insurance_expiry")),
                insurance_company=request.form.get("insurance_company", "").strip() or None,
                registration_expiry=_parse_date(request.form.get("registration_expiry")),
                status=request.form.get("status", "active"),
                driver_id=new_driver_id,
                notes=request.form.get("notes", "").strip() or None,
            )
            session.add(vehicle)
            try:
                session.flush()
            except IntegrityError:
                session.rollback()
                flash("لا يمكن إضافة سيارة مكررة بنفس رقم اللوحة", "danger")
                return render_template("vehicles/form.html",
                    vehicle_types=vehicle_types, drivers=drivers, insurance_companies=insurance_companies, vehicle=None,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})

            if new_driver_id:
                log = VehicleDriverLog(
                    vehicle_id=vehicle.id,
                    driver_id=new_driver_id,
                    start_date=date.today(),
                )
                session.add(log)

            session.commit()
            flash("تم إضافة السيارة بنجاح", "success")
            return redirect(url_for("vehicles.vehicle_list"))

        return render_template("vehicles/form.html",
            vehicle_types=vehicle_types, drivers=drivers, vehicle=None,
            insurance_companies=insurance_companies,
            seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})


@vehicle_bp.route("/<id>")
@login_required
def vehicle_detail(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        active_tab = request.args.get("tab", "info")
        maintenance = session.query(VehicleMaintenance).filter(
            VehicleMaintenance.vehicle_id == id
        ).order_by(VehicleMaintenance.maintenance_date.desc()).all()

        breakdowns = session.query(VehicleBreakdown).filter(
            VehicleBreakdown.vehicle_id == id
        ).order_by(VehicleBreakdown.breakdown_date.desc()).all()

        expenses = session.query(VehicleExpense).filter(
            VehicleExpense.vehicle_id == id
        ).order_by(VehicleExpense.expense_date.desc()).limit(20).all()

        fuel_records = session.query(VehicleFuel).filter(
            VehicleFuel.vehicle_id == id
        ).order_by(VehicleFuel.fuel_date.desc()).limit(20).all()

        spare_parts = session.query(VehicleSparePart).filter(
            VehicleSparePart.vehicle_id == id
        ).order_by(VehicleSparePart.usage_date.desc()).limit(20).all()

        documents = session.query(VehicleDocument).filter(
            VehicleDocument.vehicle_id == id
        ).order_by(VehicleDocument.created_at.desc()).all()

        driver_logs = session.query(VehicleDriverLog).filter(
            VehicleDriverLog.vehicle_id == id
        ).order_by(VehicleDriverLog.start_date.desc()).all()

        from sqlalchemy import func
        total_expenses = session.query(func.sum(VehicleExpense.amount)).filter(
            VehicleExpense.vehicle_id == id
        ).scalar() or 0
        total_fuel = session.query(func.sum(VehicleFuel.total_cost)).filter(
            VehicleFuel.vehicle_id == id
        ).scalar() or 0
        total_parts = session.query(func.sum(VehicleSparePart.total_price)).filter(
            VehicleSparePart.vehicle_id == id
        ).scalar() or 0

        items = session.query(Item).filter(Item.is_active == True).all()
        warehouses = session.query(Warehouse).filter(Warehouse.status == "active").all()
        drivers = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").all()
        insurance_companies = session.query(InsuranceCompany).order_by(InsuranceCompany.name).all()

        driver_photo = None
        if vehicle.driver:
            driver_photo = vehicle.driver.photo_path
            if not driver_photo and vehicle.driver.employee:
                driver_photo = vehicle.driver.employee.photo_path

        open_stop = session.query(VehicleStoppage).filter(
            VehicleStoppage.vehicle_id == id,
            VehicleStoppage.closed == False,
        ).first()

        return render_template("vehicles/detail.html",
            vehicle=vehicle, active_tab=active_tab,
            maintenance=maintenance, breakdowns=breakdowns,
            expenses=expenses, fuel_records=fuel_records,
            spare_parts=spare_parts, items=items, warehouses=warehouses,
            total_expenses=total_expenses, total_fuel=total_fuel,
            total_parts=total_parts, today=date.today(),
            documents=documents, driver_logs=driver_logs,
            drivers=drivers, driver_photo=driver_photo,
            open_stop=open_stop,
        )


@vehicle_bp.route("/<id>/edit", methods=["GET", "POST"])
@login_required
def vehicle_edit(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).all()
        drivers = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").all()
        insurance_companies = session.query(InsuranceCompany).order_by(InsuranceCompany.name).all()

        if request.method == "POST":
            old_driver_id = vehicle.driver_id
            new_driver_id = old_driver_id
            if "driver_id" in request.form:
                new_driver_id = request.form.get("driver_id", "").strip() or None

            plate_number = _normalize_plate(request.form.get("plate_number", ""))
            if not plate_number.isdigit():
                flash("رقم اللوحة يجب أن يتكون من أرقام فقط", "danger")
                return render_template("vehicles/form.html", vehicle_types=vehicle_types, drivers=drivers,
                    insurance_companies=insurance_companies, vehicle=vehicle,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})
            duplicate = session.query(Vehicle).filter(Vehicle.plate_number == plate_number, Vehicle.id != id).first()
            if duplicate:
                flash("لا يمكن استخدام رقم لوحة موجود مسبقاً", "danger")
                return render_template("vehicles/form.html", vehicle_types=vehicle_types, drivers=drivers,
                    insurance_companies=insurance_companies, vehicle=vehicle,
                    seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})
            vehicle.plate_number = plate_number
            vehicle.city = request.form.get("city", "").strip() or "8"
            vehicle.emaar_number = request.form.get("emaar_number", "").strip() or None
            vehicle.vehicle_type_id = request.form.get("vehicle_type_id", "").strip()
            vehicle.brand = request.form.get("brand", "").strip() or None
            vehicle.model = request.form.get("model", "").strip() or None
            vehicle.year = int(request.form.get("year") or 0) or None
            vehicle.color = request.form.get("color", "").strip() or None
            vehicle.engine_number = request.form.get("engine_number", "").strip() or None
            vehicle.chassis_number = request.form.get("chassis_number", "").strip() or None
            vehicle.has_vehicle_manual = request.form.get("has_vehicle_manual") == "1"
            vehicle.fuel_type = request.form.get("fuel_type", "gasoline")
            vehicle.tank_capacity = _parse_float(request.form.get("tank_capacity"))
            vehicle.horsepower = int(request.form.get("horsepower") or 0) or None
            vehicle.country_of_manufacture = request.form.get("country_of_manufacture", "").strip() or None
            vehicle.seats_count = int(request.form.get("seats_count") or 0) or None
            vehicle.current_km = _parse_float(request.form.get("current_km"))
            vehicle.insurance_expiry = _parse_date(request.form.get("insurance_expiry"))
            vehicle.insurance_company = request.form.get("insurance_company", "").strip() or None
            vehicle.registration_expiry = _parse_date(request.form.get("registration_expiry"))
            vehicle.status = request.form.get("status", "active")
            vehicle.driver_id = new_driver_id
            vehicle.notes = request.form.get("notes", "").strip() or None

            if old_driver_id != new_driver_id:
                if old_driver_id:
                    last_log = session.query(VehicleDriverLog).filter(
                        VehicleDriverLog.vehicle_id == id,
                        VehicleDriverLog.driver_id == old_driver_id,
                        VehicleDriverLog.end_date == None,
                    ).order_by(VehicleDriverLog.start_date.desc()).first()
                    if last_log:
                        last_log.end_date = date.today()

                if new_driver_id:
                    log = VehicleDriverLog(
                        vehicle_id=id,
                        driver_id=new_driver_id,
                        start_date=date.today(),
                    )
                    session.add(log)

            session.commit()
            flash("تم تعديل السيارة بنجاح", "success")
            if request.args.get("popup") == "1":
                return jsonify(success=True)
            return redirect(url_for("vehicles.vehicle_detail", id=id))

        return render_template("vehicles/form.html",
            vehicle_types=vehicle_types, drivers=drivers, vehicle=vehicle,
            insurance_companies=insurance_companies,
            seats_map={vt.id: vt.seats_count for vt in vehicle_types if vt.seats_count})


@vehicle_bp.route("/insurance-companies/add", methods=["POST"])
@login_required
def insurance_company_add():
    name = request.form.get("name", "").strip()
    if name:
        with session_scope() as session:
            if not session.query(InsuranceCompany).filter(InsuranceCompany.name == name).first():
                session.add(InsuranceCompany(name=name))
    return redirect(request.form.get("next") or url_for("vehicles.vehicle_add"))


@vehicle_bp.route("/insurance-companies/delete", methods=["POST"])
@login_required
def insurance_company_delete():
    name = request.form.get("name", "").strip()
    if name:
        with session_scope() as session:
            company = session.query(InsuranceCompany).filter(InsuranceCompany.name == name).first()
            if company:
                session.delete(company)
    return redirect(request.form.get("next") or url_for("vehicles.vehicle_add"))


@vehicle_bp.route("/<id>/maintenance/add", methods=["POST"])
@login_required
def maintenance_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        maintenance = VehicleMaintenance(
            vehicle_id=id,
            maintenance_type=request.form.get("maintenance_type", "").strip(),
            description=request.form.get("description", "").strip(),
            maintenance_date=_parse_date(request.form.get("maintenance_date")) or date.today(),
            next_maintenance_date=_parse_date(request.form.get("next_maintenance_date")),
            next_maintenance_km=_parse_float(request.form.get("next_maintenance_km")),
            cost=_parse_float(request.form.get("cost")) or 0,
            performed_by=request.form.get("performed_by", "").strip() or None,
            status=request.form.get("status", "completed"),
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(maintenance)
        session.commit()
        flash("تم إضافة سجل الصيانة بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="maintenance"))


@vehicle_bp.route("/<id>/maintenance/<mid>/update-status", methods=["POST"])
@login_required
def maintenance_update_status(id, mid):
    with session_scope() as session:
        maintenance = session.query(VehicleMaintenance).filter(VehicleMaintenance.id == mid).first()
        if maintenance:
            maintenance.status = request.form.get("status", "completed")
            if request.form.get("notes"):
                maintenance.notes = request.form.get("notes", "").strip()
            session.commit()
            flash("تم تحديث حالة الصيانة", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="maintenance"))


@vehicle_bp.route("/<id>/breakdown/add", methods=["POST"])
@login_required
def breakdown_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        breakdown = VehicleBreakdown(
            vehicle_id=id,
            breakdown_date=_parse_date(request.form.get("breakdown_date")) or date.today(),
            description=request.form.get("description", "").strip(),
            severity=request.form.get("severity", "minor"),
            cost=_parse_float(request.form.get("cost")) or 0,
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(breakdown)
        session.commit()
        flash("تم تسجيل العطل بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="breakdowns"))


@vehicle_bp.route("/<id>/breakdown/<bid>/resolve", methods=["POST"])
@login_required
def breakdown_resolve(id, bid):
    with session_scope() as session:
        breakdown = session.query(VehicleBreakdown).filter(VehicleBreakdown.id == bid).first()
        if breakdown:
            breakdown.resolved = True
            breakdown.resolution_date = date.today()
            breakdown.resolution_notes = request.form.get("resolution_notes", "").strip() or None
            session.commit()
            flash("تم حل العطل بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="breakdowns"))


@vehicle_bp.route("/<id>/expense/add", methods=["POST"])
@login_required
def expense_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        expense = VehicleExpense(
            vehicle_id=id,
            expense_type=request.form.get("expense_type", "").strip(),
            amount=_parse_float(request.form.get("amount")) or 0,
            expense_date=_parse_date(request.form.get("expense_date")) or date.today(),
            description=request.form.get("description", "").strip() or None,
            receipt_number=request.form.get("receipt_number", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(expense)
        session.commit()
        flash("تم إضافة المصروف بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="expenses"))


@vehicle_bp.route("/<id>/fuel/add", methods=["POST"])
@login_required
def fuel_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        liters = _parse_float(request.form.get("liters")) or 0
        cost_per_liter = _parse_float(request.form.get("cost_per_liter")) or 0

        fuel = VehicleFuel(
            vehicle_id=id,
            fuel_date=_parse_date(request.form.get("fuel_date")) or date.today(),
            liters=liters,
            cost_per_liter=cost_per_liter,
            total_cost=liters * cost_per_liter,
            odometer_km=_parse_float(request.form.get("odometer_km")),
            fuel_station=request.form.get("fuel_station", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(fuel)
        session.commit()
        flash("تم إضافة سجل الوقود بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="fuel"))


@vehicle_bp.route("/<id>/spare-part/add", methods=["POST"])
@login_required
def spare_part_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        item_id = request.form.get("item_id", "").strip()
        quantity = _parse_float(request.form.get("quantity")) or 0
        unit_price = _parse_float(request.form.get("unit_price")) or 0

        if not item_id or quantity <= 0:
            flash("يجب اختيار الصنف والكمية", "danger")
            return redirect(url_for("vehicles.vehicle_detail", id=id, tab="parts"))

        item = session.query(Item).filter(Item.id == item_id).first()
        if not item:
            flash("الصنف غير موجود", "danger")
            return redirect(url_for("vehicles.vehicle_detail", id=id, tab="parts"))

        from src.modules.warehouses.service import StockError, post_transaction

        try:
            post_transaction(
                session,
                item=item,
                transaction_type="OUT",
                quantity=quantity,
                tx_date=date.today(),
                unit_price=unit_price or None,
                destination=f"سيارة {vehicle.plate_number}",
                reference_type="VEHICLE_SPARE",
                reference_id=vehicle.id,
                notes=f"استهلاك قطعة غيار للسيارة {vehicle.plate_number}",
            )
        except StockError as e:
            flash(str(e), "danger")
            return redirect(url_for("vehicles.vehicle_detail", id=id, tab="parts"))

        spare_part = VehicleSparePart(
            vehicle_id=id,
            item_id=item_id,
            quantity=quantity,
            unit_price=unit_price,
            total_price=quantity * unit_price,
            usage_date=date.today(),
            maintenance_id=request.form.get("maintenance_id", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(spare_part)
        session.commit()
        flash(f"تم صرف {quantity} {item.name_ar} من المخزن بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="parts"))


@vehicle_bp.route("/<id>/document/add", methods=["POST"])
@login_required
def document_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        title = request.form.get("title", "").strip()
        doc_type = request.form.get("doc_type", "").strip()
        if not title or not doc_type:
            flash("النوع والعنوان مطلوبان", "danger")
            return redirect(url_for("vehicles.vehicle_detail", id=id, tab="documents"))

        document = VehicleDocument(
            vehicle_id=id,
            doc_type=doc_type,
            title=title,
            issue_date=_parse_date(request.form.get("issue_date")),
            expiry_date=_parse_date(request.form.get("expiry_date")),
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(document)
        session.commit()
        flash("تم إضافة المستند بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="documents"))


@vehicle_bp.route("/<id>/document/<did>/delete", methods=["POST"])
@login_required
def document_delete(id, did):
    with session_scope() as session:
        doc = session.query(VehicleDocument).filter(VehicleDocument.id == did).first()
        if doc:
            session.delete(doc)
            session.commit()
            flash("تم حذف المستند", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="documents"))


@vehicle_bp.route("/<id>/driver-log/add", methods=["POST"])
@login_required
def driver_log_add(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))

        driver_id = request.form.get("driver_id", "").strip()
        start_date = _parse_date(request.form.get("start_date"))

        if not driver_id or not start_date:
            flash("يجب اختيار السائق وتاريخ البدء", "danger")
            return redirect(url_for("vehicles.vehicle_detail", id=id, tab="drivers"))

        log = VehicleDriverLog(
            vehicle_id=id,
            driver_id=driver_id,
            start_date=start_date,
            end_date=_parse_date(request.form.get("end_date")),
            notes=request.form.get("notes", "").strip() or None,
        )
        session.add(log)

        if not log.end_date:
            vehicle.driver_id = driver_id

        session.commit()
        flash("تم إضافة السجل بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="drivers"))


@vehicle_bp.route("/<id>/driver-log/<lid>/end", methods=["POST"])
@login_required
def driver_log_end(id, lid):
    with session_scope() as session:
        log = session.query(VehicleDriverLog).filter(VehicleDriverLog.id == lid).first()
        if log:
            log.end_date = date.today()
            vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
            if vehicle and vehicle.driver_id == log.driver_id:
                vehicle.driver_id = None
            session.commit()
            flash("تم إنهاء فترة السائق بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_detail", id=id, tab="drivers"))


@vehicle_bp.route("/<id>/delete", methods=["POST"])
@login_required
def vehicle_delete(id):
    with session_scope() as session:
        vehicle = session.query(Vehicle).filter(Vehicle.id == id, Vehicle.is_deleted == False).first()
        if not vehicle:
            flash("السيارة غير موجودة", "danger")
            return redirect(url_for("vehicles.vehicle_list"))
        plate = vehicle.plate_number
        label = f"{vehicle.brand or ''} {vehicle.model or ''}".strip() or plate
        vehicle.is_deleted = True
        vehicle.deleted_at = datetime.utcnow()
        vehicle.deleted_by = current_user.id
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "vehicle", vehicle.id, item_number=plate, item_title=label)
        session.commit()
        flash(f"تم حذف السيارة {plate} بنجاح — يمكن استعادتها من سلة المحذوفات", "success")
        return redirect(url_for("vehicles.vehicle_list"))


@vehicle_bp.route("/delete-all", methods=["POST"])
@login_required
def vehicle_delete_all():
    if not current_user.is_admin:
        flash("هذه العملية متاحة لمدير النظام فقط", "danger")
        return redirect(url_for("vehicles.vehicle_list"))
    confirm = request.form.get("typed_confirm", request.form.get("confirm", "")).strip()
    if confirm != "DELETE":
        flash('يرجى كتابة DELETE في مربع التأكيد', "danger")
        return redirect(url_for("vehicles.vehicle_list"))
    with session_scope() as session:
        vehicles = session.query(Vehicle).filter(Vehicle.is_deleted == False).all()
        from src.web.routes.recycle_bin import add_to_recycle_bin
        for vehicle in vehicles:
            vehicle.is_deleted = True
            vehicle.deleted_at = datetime.utcnow()
            vehicle.deleted_by = current_user.id
            label = f"{vehicle.brand or ''} {vehicle.model or ''}".strip() or vehicle.plate_number
            add_to_recycle_bin(session, "vehicle", vehicle.id,
                               item_number=vehicle.plate_number, item_title=label)
        session.commit()
        flash(f"تم حذف جميع السيارات ({len(vehicles)}) بنجاح — يمكن استعادتها من سلة المحذوفات", "success")
        return redirect(url_for("vehicles.vehicle_list"))


@vehicle_bp.route("/types")
@login_required
def vehicle_types_list():
    with session_scope() as session:
        types = session.query(VehicleType).order_by(VehicleType.name_ar).all()
        return render_template("vehicles/types.html", vehicle_types=types)


@vehicle_bp.route("/types/add", methods=["POST"])
@login_required
def vehicle_type_add():
    with session_scope() as session:
        name_ar = request.form.get("name_ar", "").strip()
        code = request.form.get("code", "").strip()
        if not name_ar or not code:
            flash("الاسم والكود مطلوبان", "danger")
            return redirect(url_for("vehicles.vehicle_types_list"))

        existing = session.query(VehicleType).filter(VehicleType.code == code).first()
        if existing:
            flash("هذا الكود موجود مسبقاً", "danger")
            return redirect(url_for("vehicles.vehicle_types_list"))

        seats_str = request.form.get("seats_count", "").strip()
        hp_str = request.form.get("horsepower", "").strip()
        vtype = VehicleType(
            name_ar=name_ar,
            name_en=request.form.get("name_en", "").strip() or None,
            code=code,
            brand=request.form.get("brand", "").strip() or None,
            model_name=request.form.get("model_name", "").strip() or None,
            horsepower=int(hp_str) if hp_str else None,
            country_of_manufacture=request.form.get("country_of_manufacture", "").strip() or None,
            description=request.form.get("description", "").strip() or None,
            seats_count=int(seats_str) if seats_str else None,
            is_active=True,
        )
        session.add(vtype)
        session.commit()
        flash("تم إضافة النوع بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_types_list"))


@vehicle_bp.route("/types/<id>/update", methods=["POST"])
@login_required
def vehicle_type_update(id):
    with session_scope() as session:
        vtype = session.query(VehicleType).get(id)
        if not vtype:
            flash("النوع غير موجود", "danger")
            return redirect(url_for("vehicles.vehicle_types_list"))
        name_ar = request.form.get("name_ar", "").strip()
        code = request.form.get("code", "").strip()
        if not name_ar or not code:
            flash("الاسم والكود مطلوبان", "danger")
            return redirect(url_for("vehicles.vehicle_types_list"))
        dup = session.query(VehicleType).filter(VehicleType.code == code, VehicleType.id != id).first()
        if dup:
            flash("هذا الكود موجود مسبقاً", "danger")
            return redirect(url_for("vehicles.vehicle_types_list"))
        vtype.name_ar = name_ar
        vtype.name_en = request.form.get("name_en", "").strip() or None
        vtype.code = code
        vtype.brand = request.form.get("brand", "").strip() or None
        vtype.model_name = request.form.get("model_name", "").strip() or None
        hp_str = request.form.get("horsepower", "").strip()
        vtype.horsepower = int(hp_str) if hp_str else None
        vtype.country_of_manufacture = request.form.get("country_of_manufacture", "").strip() or None
        vtype.description = request.form.get("description", "").strip() or None
        seats_str = request.form.get("seats_count", "").strip()
        vtype.seats_count = int(seats_str) if seats_str else None
        session.commit()
        flash("تم تحديث النوع بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_types_list"))


@vehicle_bp.route("/types/<id>/delete", methods=["POST"])
@login_required
def vehicle_type_delete(id):
    with session_scope() as session:
        vtype = session.query(VehicleType).get(id)
        if vtype:
            from src.web.routes.recycle_bin import add_to_recycle_bin
            add_to_recycle_bin(session, "vehicle_type", vtype.id, item_number=vtype.code, item_title=vtype.name_ar)
            session.delete(vtype)
            session.commit()
            flash("تم حذف النوع بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_types_list"))


@vehicle_bp.route("/types/<id>/toggle", methods=["POST"])
@login_required
def vehicle_type_toggle(id):
    with session_scope() as session:
        vtype = session.query(VehicleType).get(id)
        if vtype:
            vtype.is_active = not vtype.is_active
            session.commit()
            status = "تفعيل" if vtype.is_active else "تعطيل"
            flash(f"تم {status} النوع بنجاح", "success")
        return redirect(url_for("vehicles.vehicle_types_list"))


@vehicle_bp.route("/api/types/<id>")
@login_required
def api_vehicle_type(id):
    with session_scope() as session:
        vtype = session.query(VehicleType).get(id)
        if vtype:
            return jsonify({
                "success": True,
                "id": vtype.id,
                "name_ar": vtype.name_ar,
                "name_en": vtype.name_en or "",
                "code": vtype.code,
                "brand": vtype.brand or "",
                "model_name": vtype.model_name or "",
                "horsepower": vtype.horsepower or 0,
                "country_of_manufacture": vtype.country_of_manufacture or "",
                "description": vtype.description or "",
                "seats_count": vtype.seats_count or 0,
                "is_active": vtype.is_active,
            })
        return jsonify({"success": False})


def _parse_date(value):
    if not value or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except (ValueError, TypeError):
        return None


def _normalize_plate(value):
    """توحيد الأرقام العربية إلى لاتينية قبل تطبيق قيد رقم اللوحة."""
    value = (value or "").strip()
    return value.translate(str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789"))
def _parse_float(value):
    if not value or not value.strip():
        return None
    try:
        return float(value.strip())
    except (ValueError, TypeError):
        return None

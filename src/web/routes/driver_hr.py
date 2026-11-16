from datetime import date, datetime, time

from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_required, current_user
from src.core.database.connection import session_scope
from src.core.models.base_models import Driver, DriverDocument, Department
from src.core.models.base_models import Setting
from src.core.models.hr_models import (
    DriverLicense, AttendanceRecord, LeaveRequest, Contract, DriverContract,
)
from src.web.routes.drivers import _store_driver_files, _ensure_driver_nationalities

driver_hr_bp = Blueprint("driver_hr", __name__, url_prefix="/driver-hr")

DRIVER_REQUIREMENTS = [
    ("driver_req_photo", "الصورة الشخصية"),
    ("driver_req_license_photo", "صورة الرخصة"),
    ("driver_req_national_id", "صورة الرقم الوطني"),
    ("driver_req_family_status", "صورة الوضع العائلي"),
    ("driver_req_experience", "شهادات الخبرة"),
    ("driver_req_license_expiry", "بيانات انتهاء الرخصة"),
]


def _driver_document_statuses(session, driver):
    settings = {s.key: s.value for s in session.query(Setting).filter(
        Setting.key.in_([key for key, _ in DRIVER_REQUIREMENTS])
    ).all()}
    documents = session.query(DriverDocument).filter(
        DriverDocument.driver_id == driver.id
    ).order_by(DriverDocument.created_at.desc()).all()
    by_type = {}
    for document in documents:
        by_type.setdefault(document.doc_type, document)
    values = {
        "driver_req_photo": bool(driver.photo_path),
        "driver_req_license_photo": bool(driver.license_photo_path),
        "driver_req_national_id": "national_id" in by_type,
        "driver_req_family_status": "family_status" in by_type,
        "driver_req_experience": "experience" in by_type,
        "driver_req_license_expiry": bool(driver.license_expiry_date),
    }
    labels = dict(DRIVER_REQUIREMENTS)
    statuses = []
    for key, label in DRIVER_REQUIREMENTS:
        if settings.get(key, "1") != "1":
            continue
        status = "complete" if values[key] else "missing"
        if key == "driver_req_license_expiry" and driver.license_expiry_date and driver.license_expiry_date < date.today():
            status = "expired"
        statuses.append({"key": key, "label": labels[key], "status": status})
    return statuses


@driver_hr_bp.route("/")
@login_required
def driver_hr_dashboard():
    with session_scope() as session:
        today = date.today()

        total_drivers = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").count()

        # Licenses: expired vs expiring within 30 days (all drivers, not just active)
        expired_licenses = 0
        expiring_soon = 0
        drivers = session.query(Driver).filter(Driver.is_deleted == False).all()
        for d in drivers:
            if d.license_expiry_date:
                if d.license_expiry_date < today:
                    expired_licenses += 1
                elif d.license_expiry_date <= today + __import__("datetime").timedelta(days=30):
                    expiring_soon += 1

        # Pending leaves (if linked to employees)
        pending_leaves = session.query(LeaveRequest).filter(LeaveRequest.status == "pending").count()

        # Active contracts
        active_contracts = session.query(Contract).filter(Contract.status == "active").count()

        # Recent driver documents
        recent_docs = session.query(DriverDocument).order_by(DriverDocument.created_at.desc()).limit(5).all()

        return render_template("driver_hr/dashboard.html",
            total_drivers=total_drivers,
            expired_licenses=expired_licenses,
            expiring_soon=expiring_soon,
            pending_leaves=pending_leaves,
            active_contracts=active_contracts,
            recent_docs=recent_docs,
            today=today,
        )


@driver_hr_bp.route("/list")
@login_required
def driver_list():
    with session_scope() as session:
        _ensure_driver_nationalities(session)
        from datetime import timedelta
        search = request.args.get("search", "").strip()
        status_filter = request.args.get("status", "").strip()
        contract_filter = request.args.get("contract", "").strip()
        q = session.query(Driver).filter(Driver.is_deleted == False, Driver.status != "rejected")
        if search:
            q = q.filter(
                (Driver.full_name_ar.ilike(f"%{search}%"))
                | (Driver.driver_number.ilike(f"%{search}%"))
                | (Driver.phone.ilike(f"%{search}%"))
                | (Driver.national_id.ilike(f"%{search}%"))
            )
        if status_filter in ("active", "inactive"):
            q = q.filter(Driver.status == status_filter)
        contract_driver_ids = {
            row[0] for row in session.query(DriverContract.driver_id).distinct().all()
        }
        if contract_filter == "with":
            q = q.filter(Driver.id.in_(contract_driver_ids)) if contract_driver_ids else q.filter(Driver.id == "__no_driver_contract__")
        elif contract_filter == "without":
            q = q.filter(~Driver.id.in_(contract_driver_ids)) if contract_driver_ids else q
        total_count = q.count()
        drivers = q.order_by(Driver.full_name_ar).all()

        # إحصاءات البانر (على جميع السائقين بغض النظر عن الفلاتر)
        all_rows = session.query(Driver).filter(Driver.is_deleted == False, Driver.status != "rejected").all()
        active_contracts = session.query(DriverContract).order_by(
            DriverContract.created_at.desc()
        ).all()
        contract_map = {}
        for contract in active_contracts:
            contract_map.setdefault(contract.driver_id, contract)
        today = date.today()
        contract_alert_settings = {s.key: s.value for s in session.query(Setting).filter(
            Setting.key.in_(["driver_contract_alert_30_days", "driver_contract_alert_7_days"])
        ).all()}
        try:
            driver_contract_alert_30_days = max(0, min(int(contract_alert_settings.get("driver_contract_alert_30_days", "30")), 3650))
        except (TypeError, ValueError):
            driver_contract_alert_30_days = 30
        try:
            driver_contract_alert_7_days = max(0, min(int(contract_alert_settings.get("driver_contract_alert_7_days", "7")), 3650))
        except (TypeError, ValueError):
            driver_contract_alert_7_days = 7
        stats = {
            "total": len(all_rows),
            "active": sum(1 for d in all_rows if d.status == "active"),
            "inactive": sum(1 for d in all_rows if d.status != "active"),
            "expired": sum(1 for d in all_rows
                           if d.license_expiry_date and d.license_expiry_date < today),
            "expiring": sum(1 for d in all_rows
                            if d.license_expiry_date and today <= d.license_expiry_date <= today + timedelta(days=30)),
            "with_contract": sum(1 for d in all_rows if d.id in contract_driver_ids),
            "without_contract": sum(1 for d in all_rows if d.id not in contract_driver_ids),
        }
        return render_template(
            "driver_hr/list.html",
            drivers=drivers,
            search=search,
            status_filter=status_filter,
            contract_filter=contract_filter,
            total_count=total_count,
            stats=stats,
            driver_contract_map=contract_map,
            today=today,
            driver_contract_alert_limit_days=max(driver_contract_alert_30_days, driver_contract_alert_7_days),
        )


@driver_hr_bp.route("/deficiencies")
@login_required
def driver_deficiencies():
    with session_scope() as session:
        drivers = session.query(Driver).filter(
            Driver.is_deleted == False,
            Driver.status == "active",
        ).order_by(Driver.full_name_ar).all()
        rows = []
        for driver in drivers:
            for item in _driver_document_statuses(session, driver):
                if item["status"] != "complete":
                    rows.append({"driver": driver, **item})
        return render_template(
            "driver_hr/deficiencies.html",
            drivers=drivers,
            rows=rows,
            total_required=sum(1 for key, _ in DRIVER_REQUIREMENTS),
        )


@driver_hr_bp.route("/<id>")
@login_required
def driver_file(id):
    with session_scope() as session:
        driver = session.query(Driver).filter(Driver.id == id, Driver.is_deleted == False).first()
        if not driver:
            flash("السائق غير موجود", "danger")
            return redirect(url_for("driver_hr.driver_list"))

        documents = session.query(DriverDocument).filter(
            DriverDocument.driver_id == id
        ).order_by(DriverDocument.created_at.desc()).all()

        licenses = session.query(DriverLicense).filter(
            DriverLicense.employee_id == driver.employee_id
        ).order_by(DriverLicense.created_at.desc()).all() if driver.employee_id else []

        active_tab = request.args.get("tab", "personal")
        document_statuses = _driver_document_statuses(session, driver)

        return render_template("driver_hr/file.html",
            driver=driver,
            documents=documents,
            licenses=licenses,
            active_tab=active_tab,
            today=date.today(),
            document_statuses=document_statuses,
        )


@driver_hr_bp.route("/<id>/documents/upload", methods=["POST"])
@login_required
def driver_documents_upload(id):
    with session_scope() as session:
        driver = session.query(Driver).filter(Driver.id == id, Driver.is_deleted == False).first()
        if not driver:
            flash("السائق غير موجود", "danger")
            return redirect(url_for("driver_hr.driver_list"))
        try:
            _store_driver_files(session, driver)
            flash("تم حفظ صور ومستندات السائق بنجاح", "success")
        except ValueError as exc:
            flash(str(exc), "danger")
        except Exception:
            flash("تعذر حفظ الملفات — تأكد من نوع الملف وحجمه", "danger")
        return redirect(url_for("driver_hr.driver_file", id=id, tab="documents"))


@driver_hr_bp.route("/<id>/documents/add", methods=["POST"])
@login_required
def driver_document_add(id):
    with session_scope() as session:
        driver = session.query(Driver).filter(Driver.id == id, Driver.is_deleted == False).first()
        if not driver:
            flash("السائق غير موجود", "danger")
            return redirect(url_for("driver_hr.driver_list"))

        title = request.form.get("title", "").strip()
        doc_type = request.form.get("doc_type", "").strip()
        if not title or not doc_type:
            flash("النوع والعنوان مطلوبان", "danger")
            return redirect(url_for("driver_hr.driver_file", id=id))

        doc = DriverDocument(
            driver_id=id,
            doc_type=doc_type,
            title=title,
            description=request.form.get("description", "").strip() or None,
        )
        session.add(doc)
        session.commit()
        flash("تم إضافة المستند بنجاح", "success")
        return redirect(url_for("driver_hr.driver_file", id=id, tab="documents"))


@driver_hr_bp.route("/licenses")
@login_required
def licenses_list():
    with session_scope() as session:
        from datetime import timedelta
        today = date.today()
        delta30 = timedelta(days=30)
        drivers = session.query(Driver).filter(
            Driver.is_deleted == False,
            Driver.license_expiry_date.isnot(None)
        ).order_by(Driver.license_expiry_date).all()
        return render_template("driver_hr/licenses.html", drivers=drivers, today=today, delta30=delta30)


@driver_hr_bp.route("/trips")
@login_required
def trips_list():
    # الرحلات أصبحت ضمن قسم الحركة فقط، مع إبقاء الرابط القديم يعملًا.
    return redirect(url_for("movement.driver_trips_overview"))

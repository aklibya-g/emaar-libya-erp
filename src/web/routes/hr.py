from datetime import date, datetime, time

import json
from flask import Blueprint, render_template, redirect, url_for, request, flash, make_response, jsonify, send_file
from flask_login import login_required, current_user
from sqlalchemy import text
from src.core.database.connection import get_web_session
from src.core.models.base_models import Employee, Driver, Department, Notification, User, AuditLog, Setting
from src.core.models.hr_models import (
    EmployeeProfile, DocumentCategory, DocumentType, EmployeeDocumentRecord,
    AttendanceRecord, AttendanceStatus, LeaveType, LeaveBalance, LeaveRequest,
    DisciplinaryType, DisciplinaryAction, DriverDisciplinaryAction, Contract, Onboarding,
    WorkShift, ShiftAssignment, OvertimeRequest, HRRule, Alert,
    MedicalRecord, Qualification, Experience, DriverLicense, Holiday,
    AttendanceApproval,
)

hr_bp = Blueprint("hr", __name__, url_prefix="/hr")


@hr_bp.route("/")
@login_required
def hr_dashboard():
    session = get_web_session()
    from datetime import date as dt_date, timedelta, datetime
    today = dt_date.today()
    now = datetime.utcnow()
    
    total_employees = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active").count()
    departments = session.query(Department).filter(Department.is_deleted == False).all()
    
    # Today's attendance
    today_attendance = session.query(AttendanceRecord).filter(AttendanceRecord.record_date == today).all()
    present_today = sum(1 for a in today_attendance if a.status == "present")
    late_today = sum(1 for a in today_attendance if a.status == "late")
    absent_today = sum(1 for a in today_attendance if a.status in ["absent", "absent_unexcused"])
    
    # Leave today
    on_leave_today = session.query(LeaveRequest).filter(
        LeaveRequest.start_date <= today,
        LeaveRequest.end_date >= today,
        LeaveRequest.status == "approved"
    ).count()
    
    # Pending leaves
    pending_leaves = session.query(LeaveRequest).filter(LeaveRequest.status == "pending").count()

    # Pending executive approval
    pending_executive = session.query(LeaveRequest).filter(LeaveRequest.status == "pending_executive").count()
    from src.core.models.hr_models import DriverContract
    pending_driver_contract_executive = session.query(DriverContract).filter(
        DriverContract.status.in_(["draft", "pending_executive"])
    ).count()
    drivers_waiting_contract_issue = session.query(DriverContract).filter(
        DriverContract.status == "approved"
    ).count()
    contract_alert_settings = {
        row.key: row.value for row in session.query(Setting).filter(
            Setting.key.in_(["driver_contract_alert_30_days", "driver_contract_alert_7_days"])
        ).all()
    }
    try:
        contract_alert_30_days = max(0, min(int(contract_alert_settings.get("driver_contract_alert_30_days", "30")), 3650))
    except (TypeError, ValueError):
        contract_alert_30_days = 30
    try:
        contract_alert_7_days = max(0, min(int(contract_alert_settings.get("driver_contract_alert_7_days", "7")), 3650))
    except (TypeError, ValueError):
        contract_alert_7_days = 7
    driver_contracts = session.query(DriverContract).filter(
        DriverContract.status.in_(["approved", "printed", "signed", "active"]),
        DriverContract.end_date.isnot(None),
    ).all()
    driver_contracts_alert_30 = sum(1 for contract in driver_contracts if contract.end_date <= today + timedelta(days=contract_alert_30_days))
    driver_contracts_alert_7 = sum(1 for contract in driver_contracts if contract.end_date <= today + timedelta(days=contract_alert_7_days))
    from src.core.models.base_models import Driver

    # Unread notifications
    from src.core.models.base_models import Notification
    unread_notifications = session.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.is_read == False,
    ).count()
    
    # Expiring documents (المرحلة الثالثة: قبل الانتهاء بـ 7 أيام — تشمل المنتهية)
    expiring_docs = session.query(EmployeeDocumentRecord).filter(
        EmployeeDocumentRecord.expiry_date <= today + timedelta(days=7)
    ).count()
    
    # Expiring contracts (المرحلة الثالثة: قبل الانتهاء بـ 7 أيام — تشمل المنتهية)
    expiring_contracts = 0
    from src.core.models.hr_models import Contract
    contracts = session.query(Contract).filter(Contract.status == "active").all()
    for c in contracts:
        if c.end_date and c.end_date <= today + timedelta(days=7):
            expiring_contracts += 1
    
    # Alerts
    alerts = session.query(Alert).filter(Alert.is_dismissed == False).order_by(Alert.created_at.desc()).limit(10).all()
    
    # Driver stats
    from src.core.models.base_models import Driver
    total_drivers = session.query(Driver).filter(Driver.is_deleted == False).count()
    active_drivers = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active").count()
    inactive_drivers = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "inactive").count()
    
    return render_template("hr/hr_dashboard.html",
        total_employees=total_employees,
        departments=departments,
        present_today=present_today,
        late_today=late_today,
        absent_today=absent_today,
        on_leave_today=on_leave_today,
        pending_leaves=pending_leaves,
        pending_executive=pending_executive,
        pending_driver_contract_executive=pending_driver_contract_executive,
        drivers_waiting_contract_issue=drivers_waiting_contract_issue,
        driver_contracts_alert_30=driver_contracts_alert_30,
        driver_contracts_alert_7=driver_contracts_alert_7,
        driver_contract_alert_30_days=contract_alert_30_days,
        driver_contract_alert_7_days=contract_alert_7_days,
        unread_notifications=unread_notifications,
        expiring_docs=expiring_docs,
        expiring_contracts=expiring_contracts,
        alerts=alerts,
        today=today,
        total_drivers=total_drivers,
        active_drivers=active_drivers,
        inactive_drivers=inactive_drivers,
    )


# ============================================================
# EMPLOYEE DIGITAL FILE
# ============================================================

@hr_bp.route("/employees")
@login_required
def hr_employee_list():
    session = get_web_session()
    search = request.args.get("search", "").strip()
    department_id = request.args.get("department_id", "").strip()

    q = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active")
    if search:
        q = q.filter(
            (Employee.full_name_ar.ilike(f"%{search}%"))
            | (Employee.employee_number.ilike(f"%{search}%"))
            | (Employee.phone.ilike(f"%{search}%"))
            | (Employee.national_id.ilike(f"%{search}%"))
        )
    if department_id:
        q = q.filter(Employee.department_id == department_id)

    employees = q.order_by(Employee.full_name_ar).all()
    departments = session.query(Department).filter(Department.is_deleted == False).all()

    return render_template(
        "hr/employee_list.html",
        employees=employees,
        departments=departments,
        search=search,
        department_id=department_id,
    )


def _employee_document_statuses(session, employee_id, documents=None):
    required_types = session.query(DocumentType).filter(
        DocumentType.is_active == True,
        DocumentType.is_required == True,
    ).order_by(DocumentType.name_ar).all()
    if documents is None:
        documents = session.query(EmployeeDocumentRecord).filter(
            EmployeeDocumentRecord.employee_id == employee_id
        ).order_by(EmployeeDocumentRecord.uploaded_at.desc()).all()
    latest = {}
    for document in documents:
        latest.setdefault(document.document_type_id, document)

    statuses = []
    for document_type in required_types:
        document = latest.get(document_type.id)
        if not document:
            status = "missing"
        elif document.expiry_date and document.expiry_date < date.today():
            status = "expired"
        else:
            status = "complete"
        statuses.append({"document_type": document_type, "document": document, "status": status})
    return statuses


@hr_bp.route("/employees/deficiencies")
@login_required
def employee_deficiencies():
    session = get_web_session()
    employees = session.query(Employee).filter(
        Employee.is_deleted == False,
        Employee.status == "active",
    ).order_by(Employee.full_name_ar).all()
    required_types = session.query(DocumentType).filter(
        DocumentType.is_active == True,
        DocumentType.is_required == True,
    ).order_by(DocumentType.name_ar).all()
    employee_ids = [employee.id for employee in employees]
    documents = session.query(EmployeeDocumentRecord).filter(
        EmployeeDocumentRecord.employee_id.in_(employee_ids)
    ).order_by(EmployeeDocumentRecord.uploaded_at.desc()).all() if employee_ids else []
    documents_by_employee = {}
    for document in documents:
        documents_by_employee.setdefault(document.employee_id, []).append(document)

    rows = []
    for employee in employees:
        for item in _employee_document_statuses(
            session, employee.id, documents_by_employee.get(employee.id, [])
        ):
            if item["status"] != "complete":
                rows.append({"employee": employee, **item})

    return render_template(
        "hr/employee_deficiencies.html",
        employees=employees,
        required_types=required_types,
        rows=rows,
        total_required=len(required_types),
        today=date.today(),
    )


@hr_bp.route("/employee/<id>")
@login_required
def employee_file(id):
    session = get_web_session()
    employee = session.query(Employee).filter(
        Employee.id == id, Employee.is_deleted == False
    ).first()
    if not employee:
        flash("الموظف غير موجود", "danger")
        return redirect(url_for("hr.hr_employee_list"))

    profile = session.query(EmployeeProfile).filter(
        EmployeeProfile.employee_id == id
    ).first()

    documents = session.query(EmployeeDocumentRecord).filter(
        EmployeeDocumentRecord.employee_id == id
    ).order_by(EmployeeDocumentRecord.created_at.desc()).all()

    attendance = session.query(AttendanceRecord).filter(
        AttendanceRecord.employee_id == id
    ).order_by(AttendanceRecord.record_date.desc()).limit(30).all()

    leave_requests = session.query(LeaveRequest).filter(
        LeaveRequest.employee_id == id
    ).order_by(LeaveRequest.created_at.desc()).limit(20).all()

    contracts = session.query(Contract).filter(
        Contract.employee_id == id
    ).order_by(Contract.created_at.desc()).all()

    disciplinary = session.query(DisciplinaryAction).filter(
        DisciplinaryAction.employee_id == id
    ).order_by(DisciplinaryAction.created_at.desc()).all()

    leave_balances = session.query(LeaveBalance).filter(
        LeaveBalance.employee_id == id,
        LeaveBalance.year == date.today().year,
    ).all()

    document_types = session.query(DocumentType).filter(
        DocumentType.is_active == True
    ).all()
    document_statuses = _employee_document_statuses(session, id, documents)

    active_tab = request.args.get("tab", "personal")

    return render_template(
        "hr/employee_file.html",
        employee=employee,
        profile=profile,
        documents=documents,
        attendance=attendance,
        leave_requests=leave_requests,
        contracts=contracts,
        disciplinary=disciplinary,
        leave_balances=leave_balances,
        document_types=document_types,
        document_statuses=document_statuses,
        today=date.today(),
        active_tab=active_tab,
    )


@hr_bp.route("/employee/<id>/profile", methods=["GET", "POST"])
@login_required
def employee_profile(id):
    session = get_web_session()
    employee = session.query(Employee).filter(
        Employee.id == id, Employee.is_deleted == False
    ).first()
    if not employee:
        flash("الموظف غير موجود", "danger")
        return redirect(url_for("hr.hr_employee_list"))

    profile = session.query(EmployeeProfile).filter(
        EmployeeProfile.employee_id == id
    ).first()

    attendance_records = session.query(AttendanceRecord).filter(
        AttendanceRecord.employee_id == id
    ).order_by(AttendanceRecord.record_date.desc()).limit(30).all()

    leave_records = session.query(LeaveRequest).filter(
        LeaveRequest.employee_id == id
    ).order_by(LeaveRequest.created_at.desc()).limit(20).all()

    documents = session.query(EmployeeDocumentRecord).filter(
        EmployeeDocumentRecord.employee_id == id
    ).order_by(EmployeeDocumentRecord.created_at.desc()).all()

    contracts = session.query(Contract).filter(
        Contract.employee_id == id
    ).order_by(Contract.created_at.desc()).all()

    disciplinary_records = session.query(DisciplinaryAction).filter(
        DisciplinaryAction.employee_id == id
    ).order_by(DisciplinaryAction.created_at.desc()).all()

    qualifications = session.query(Qualification).filter(
        Qualification.employee_id == id
    ).order_by(Qualification.created_at.desc()).all()

    activity_logs = session.query(AuditLog).filter(
        AuditLog.entity_id == id
    ).order_by(AuditLog.timestamp.desc()).limit(30).all()

    if request.method == "POST":
        if not profile:
            profile = EmployeeProfile(employee_id=id)
            session.add(profile)

        profile.first_name_ar = request.form.get("first_name_ar", "").strip() or None
        profile.father_name_ar = request.form.get("father_name_ar", "").strip() or None
        profile.grandfather_name_ar = request.form.get("grandfather_name_ar", "").strip() or None
        profile.last_name_ar = request.form.get("last_name_ar", "").strip() or None
        profile.first_name_en = request.form.get("first_name_en", "").strip() or None
        profile.father_name_en = request.form.get("father_name_en", "").strip() or None
        profile.grandfather_name_en = request.form.get("grandfather_name_en", "").strip() or None
        profile.last_name_en = request.form.get("last_name_en", "").strip() or None
        profile.passport_number = request.form.get("passport_number", "").strip() or None
        profile.passport_issue_date = _parse_date(request.form.get("passport_issue_date"))
        profile.passport_expiry_date = _parse_date(request.form.get("passport_expiry_date"))
        profile.passport_issue_place = request.form.get("passport_issue_place", "").strip() or None
        profile.place_of_birth = request.form.get("place_of_birth", "").strip() or None
        family_members = request.form.get("family_members_count", "").strip()
        profile.family_members_count = int(family_members) if family_members else None
        profile.secondary_phone = request.form.get("secondary_phone", "").strip() or None
        profile.city = request.form.get("city", "").strip() or None
        profile.region = request.form.get("region", "").strip() or None

        profile.job_title = request.form.get("job_title", "").strip() or None
        profile.job_grade = request.form.get("job_grade", "").strip() or None
        profile.job_level = request.form.get("job_level", "").strip() or None
        profile.start_date = _parse_date(request.form.get("start_date"))
        profile.branch_id = request.form.get("branch_id", "").strip() or None
        profile.cost_center = request.form.get("cost_center", "").strip() or None
        profile.work_hours = request.form.get("work_hours", "").strip() or None
        profile.shift_system = request.form.get("shift_system", "").strip() or None
        profile.rest_days = request.form.get("rest_days", "").strip() or None

        profile.basic_salary = _parse_float(request.form.get("basic_salary"))
        profile.housing_allowance = _parse_float(request.form.get("housing_allowance"))
        profile.transport_allowance = _parse_float(request.form.get("transport_allowance"))
        profile.other_allowances = _parse_float(request.form.get("other_allowances"))
        profile.bank_name = request.form.get("bank_name", "").strip() or None
        profile.bank_account = request.form.get("bank_account", "").strip() or None

        session.commit()
        flash("تم حفظ بيانات الملف الشخصي بنجاح", "success")
        return redirect(url_for("hr.employee_file", id=id, tab="personal"))

    return render_template(
        "hr/employee_profile.html",
        employee=employee,
        profile=profile,
        attendance_records=attendance_records,
        leave_records=leave_records,
        documents=documents,
        contracts=contracts,
        disciplinary_records=disciplinary_records,
        qualifications=qualifications,
        activity_logs=activity_logs,
        today=date.today(),
    )


# ============================================================
# DOCUMENTS
# ============================================================

@hr_bp.route("/employee/<id>/documents")
@login_required
def employee_documents(id):
    session = get_web_session()
    employee = session.query(Employee).filter(
        Employee.id == id, Employee.is_deleted == False
    ).first()
    if not employee:
        flash("الموظف غير موجود", "danger")
        return redirect(url_for("hr.hr_employee_list"))

    documents = session.query(EmployeeDocumentRecord).filter(
        EmployeeDocumentRecord.employee_id == id
    ).order_by(EmployeeDocumentRecord.created_at.desc()).all()

    categories = session.query(DocumentCategory).filter(
        DocumentCategory.is_active == True
    ).order_by(DocumentCategory.sort_order).all()

    document_types = session.query(DocumentType).filter(
        DocumentType.is_active == True
    ).all()

    employees = session.query(Employee).filter(
        Employee.is_deleted == False
    ).order_by(Employee.full_name_ar).all()

    search = request.args.get("search", "").strip()
    selected_category = request.args.get("category", "").strip()
    if selected_category:
        documents = [
            d for d in documents
            if d.document_type and d.document_type.category_id == selected_category
        ]
    if search:
        documents = [
            d for d in documents
            if search in (d.title or "")
            or search in (d.employee.full_name_ar if d.employee else "")
        ]

    documents_by_category = {}
    for d in documents:
        cid = d.document_type.category_id if d.document_type else None
        documents_by_category.setdefault(cid, []).append(d)

    return render_template(
        "hr/documents.html",
        employee=employee,
        documents=documents,
        categories=categories,
        document_types=document_types,
        employees=employees,
        documents_by_category=documents_by_category,
        search=search,
        selected_category=selected_category,
        today=date.today(),
    )


@hr_bp.route("/employee/<id>/documents/add", methods=["POST"])
@login_required
def employee_documents_add(id):
    session = get_web_session()
    employee = session.query(Employee).filter(
        Employee.id == id, Employee.is_deleted == False
    ).first()
    if not employee:
        flash("الموظف غير موجود", "danger")
        return redirect(url_for("hr.hr_employee_list"))

    document_type_id = request.form.get("document_type_id", "").strip()
    title = request.form.get("title", "").strip()
    if not document_type_id or not title:
        flash("نوع المستند والعنوان مطلوبان", "danger")
        return redirect(url_for("hr.employee_documents", id=id))

    doc = EmployeeDocumentRecord(
        employee_id=request.form.get("employee_id", "").strip() or id,
        document_type_id=document_type_id,
        title=title,
        document_number=request.form.get("document_number", "").strip() or None,
        issue_date=_parse_date(request.form.get("issue_date")),
        expiry_date=_parse_date(request.form.get("expiry_date")),
        issuing_authority=request.form.get("issuing_authority", "").strip() or None,
        notes=request.form.get("notes", "").strip() or None,
        uploaded_by=current_user.id,
    )
    session.add(doc)
    session.commit()
    flash("تم إضافة المستند بنجاح", "success")
    return redirect(url_for("hr.employee_documents", id=doc.employee_id))


@hr_bp.route("/documents/categories")
@login_required
def document_categories():
    session = get_web_session()
    categories = session.query(DocumentCategory).order_by(
        DocumentCategory.sort_order
    ).all()
    return render_template("hr/document_categories.html", categories=categories)


@hr_bp.route("/documents/categories/add", methods=["POST"])
@login_required
def document_categories_add():
    session = get_web_session()
    name_ar = request.form.get("name_ar", "").strip()
    code = request.form.get("code", "").strip()
    if not name_ar or not code:
        flash("الاسم بالعربي والكود مطلوبان", "danger")
        return redirect(url_for("hr.document_categories"))

    existing = session.query(DocumentCategory).filter(DocumentCategory.code == code).first()
    if existing:
        flash("كود التصنيف موجود مسبقاً", "danger")
        return redirect(url_for("hr.document_categories"))

    category = DocumentCategory(
        name_ar=name_ar,
        name_en=request.form.get("name_en", "").strip() or None,
        code=code,
        sort_order=int(request.form.get("sort_order", 0)),
        is_active=True,
    )
    session.add(category)
    session.commit()
    flash("تم إضافة التصنيف بنجاح", "success")
    return redirect(url_for("hr.document_categories"))


# ============================================================
# ATTENDANCE
# ============================================================

@hr_bp.route("/attendance")
@login_required
def attendance_daily():
    session = get_web_session()
    target_date = request.args.get("date", date.today().isoformat())
    try:
        target_date = date.fromisoformat(target_date)
    except ValueError:
        target_date = date.today()

    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()

    records = {}
    existing = session.query(AttendanceRecord).filter(
        AttendanceRecord.record_date == target_date
    ).all()
    for rec in existing:
        records[rec.employee_id] = rec

    statuses = AttendanceStatus.CHOICES
    return render_template(
        "hr/attendance_daily.html",
        employees=employees,
        records=records,
        target_date=target_date,
        statuses=statuses,
    )


def _settings_period(settings, year, anchor_month=None):
    """فترة الكشف من الإعدادات: من (start_month/start_day) إلى (end_month/end_day).

    - شهر النهاية قبل شهر البداية ← تنتهي في السنة التالية (ديسمبر -> يناير).
    - داخل الشهر نفسه والنهاية قبل البداية ← إلى الشهر التالي.
    - الأيام تقيد بطول الشهر المقصود.
    - anchor_month (v2.33): تُزاح النافذة كاملة حتى تبدأ من الشهر المختار
      بنفس الطول بالأشهر — افتراضياً شهر البداية في الإعدادات (سلوك v2.31).
    """
    from datetime import timedelta
    import calendar
    sm = int(settings.get("start_month", str(date.today().month)))
    em = int(settings.get("end_month", str(date.today().month % 12 + 1)))
    sd = int(settings.get("start_day", "26"))
    ed = int(settings.get("end_day", "25"))
    sm = min(max(sm, 1), 12)
    em = min(max(em, 1), 12)
    sd = max(1, sd)
    ed = max(1, ed)
    if anchor_month is not None:
        anchor_month = min(max(int(anchor_month), 1), 12)
        offset = (em - sm) % 12
        em = ((anchor_month - 1) + offset) % 12 + 1
        sm = anchor_month
    ey = year + 1 if em < sm else year
    sd = min(sd, calendar.monthrange(year, sm)[1])
    ed = min(ed, calendar.monthrange(ey, em)[1])
    p_start = date(year, sm, sd)
    p_end = date(ey, em, ed)
    if p_end < p_start:
        ny, nm = (year + 1, 1) if sm == 12 else (year, sm + 1)
        ed = min(ed, calendar.monthrange(ny, nm)[1])
        p_end = date(ny, nm, ed)
    dates = []
    cur = p_start
    while cur <= p_end:
        dates.append(cur)
        cur += timedelta(days=1)
    return p_start, p_end, dates


_MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
              "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]


def _period_label(ps, pe):
    """عنوان الفترة بالعربية: «11 سبتمبر - 25 أكتوبر 2026»."""
    return "%d %s - %d %s %d" % (
        ps.day, _MONTHS_AR[ps.month - 1], pe.day, _MONTHS_AR[pe.month - 1], pe.year)


@hr_bp.route("/attendance/monthly")
@login_required
def attendance_monthly():
    session = get_web_session()

    settings = {}
    rows = session.execute(text("SELECT setting_key, setting_value FROM attendance_settings")).fetchall()
    for row in rows:
        settings[row[0]] = row[1]

    year = int(request.args.get("year", date.today().year))
    department_id = request.args.get("department_id", "").strip()
    person_type = request.args.get("type", "employees")
    contract_filter = request.args.get("contract", "all")
    location = request.args.get("location", "").strip()

    # v2.33: زر الشهر عاد — الشهر المختار يحدد بداية الفترة (يُزاح نفس طول فترة الإعدادات)
    month_arg = request.args.get("month", "").strip()
    default_month = min(max(int(settings.get("start_month", str(date.today().month))), 1), 12)
    month = int(month_arg) if month_arg.isdigit() and 1 <= int(month_arg) <= 12 else default_month

    period_start, period_end, period_dates = _settings_period(settings, year, anchor_month=month)
    start_day = period_start.day
    end_day = period_end.day
    # قاعدة «عدد الايام» = 30 (مطابقة calc_days في التقرير) بغض النظر عن طول الفترة
    total_days = int(settings.get("total_days", "30"))
    period_label = _period_label(period_start, period_end)

    if person_type == "drivers":
        from src.core.models.base_models import Driver
        q = session.query(Driver).filter(
            Driver.is_deleted == False
        )
        if contract_filter and contract_filter != "all":
            contract_types_list = [c.strip() for c in contract_filter.split(",") if c.strip()]
            if contract_types_list:
                ar_to_en = {"موسمي": "seasonal", "احتياطي": "reserve", "احتياط": "reserve", "ركوبة عامة": "public_transport", "ايجار لغرض التمليك": "rent_to_own"}
                mapped = list({*contract_types_list, *[ar_to_en.get(c, c) for c in contract_types_list]})
                q = q.filter(Driver.contract_type.in_(mapped))
        if location:
            q = q.filter(Driver.work_location == location)
        persons = q.order_by(Driver.full_name_ar).all()
    else:
        employees_q = session.query(Employee).filter(
            Employee.is_deleted == False, Employee.status == "active"
        )
        if department_id:
            employees_q = employees_q.filter(Employee.department_id == department_id)
        persons = employees_q.order_by(Employee.full_name_ar).all()

    q = session.query(AttendanceRecord).filter(
        AttendanceRecord.record_date >= period_start,
        AttendanceRecord.record_date <= period_end,
    )
    records = q.all()

    emp_records = {}
    for r in records:
        if r.employee_id not in emp_records:
            emp_records[r.employee_id] = {}
        emp_records[r.employee_id][r.record_date] = r.status

    # سجلات السائقين (جدول منفصل — لا يوجد FK على الموظفين)
    driver_records = {}
    if person_type == "drivers":
        from src.core.models.hr_models import DriverAttendanceRecord

        for r in session.query(DriverAttendanceRecord).filter(
            DriverAttendanceRecord.record_date >= period_start,
            DriverAttendanceRecord.record_date <= period_end,
        ).all():
            driver_records.setdefault(r.driver_id, {})[r.record_date] = r.status

    # نوافذ حضور السائقين: من تاريخ المباشرة (join_date) إلى تاريخ الإيقاف،
    # وبعد إعادة التفعيل تُفتح نافذة جديدة. أيام الإيقاف لا تُحسب أصلًا.
    driver_windows = {}
    if person_type == "drivers":
        from src.core.models.vehicle_models import DriverSuspension

        ev_map = {}
        drv_ids = [p.id for p in persons]
        if drv_ids:
            ev_rows = (
                session.query(DriverSuspension)
                .filter(DriverSuspension.driver_id.in_(drv_ids))
                .order_by(DriverSuspension.suspension_date.asc(), DriverSuspension.created_at.asc())
                .all()
            )
            for ev in ev_rows:
                ev_map.setdefault(ev.driver_id, []).append((ev.suspension_date, ev.status))
        for p in persons:
            wins = []
            open_from = p.join_date or date.min
            for ev_date, ev_status in ev_map.get(p.id, []):
                if p.join_date and ev_date < p.join_date:
                    continue
                if ev_status == "inactive":
                    if open_from is not None and ev_date > open_from:
                        wins.append((open_from, ev_date))
                    open_from = None
                else:
                    if open_from is None:
                        open_from = ev_date
            if open_from is not None:
                wins.append((open_from, None))
            if not wins:
                wins = [(p.join_date or date.min, None)] if p.status == "active" else []
            driver_windows[p.id] = wins

        period_start, period_end = period_dates[0], period_dates[-1]
        persons = [
            p for p in persons
            if any(s0 <= period_end and (e0 is None or period_start < e0)
                   for s0, e0 in driver_windows[p.id])
        ]

    leave_statuses = ["leave", "annual_leave", "sick_leave", "emergency_leave",
                      "special_leave", "maternity_leave", "unpaid_leave",
                      "hajj_leave", "marriage_leave", "bereavement_leave"]
    monthly_data = {}
    for p in persons:
        days = {}
        present_count = 0
        absent_count = 0
        late_count = 0
        leave_count = 0
        order_count = 0
        out_count = 0
        for i, d in enumerate(period_dates, 1):
            if person_type == "drivers":
                if not any(s0 <= d and (e0 is None or d < e0)
                           for s0, e0 in driver_windows.get(p.id, [])):
                    days[str(i)] = "outside"
                    out_count += 1
                    continue
                # داخل النطاق: السجل المحفوظ إن وُجد، وإلا الحضور الافتراضي (قاعدة قسم الحركة)
                s = driver_records.get(p.id, {}).get(d) or "present"
            else:
                try:
                    s = emp_records.get(p.id, {}).get(d) or "present"
                except Exception:
                    s = "present"
            days[str(i)] = s
            if s == "present":
                present_count += 1
            elif s in ["absent", "absent_unexcused"]:
                absent_count += 1
            elif s == "late":
                late_count += 1
            elif s == "order":
                order_count += 1
            elif s in leave_statuses:
                leave_count += 1
        if person_type == "drivers":
            monthly_data[p.id] = {
                "name": p.full_name_ar,
                "number": p.driver_number,
                "days": days,
                "present_count": present_count,
                "absent_count": absent_count,
                "late_count": late_count,
                "order_count": order_count,
                "leave_count": leave_count,
                "out_days": out_count,
            }
        else:
            monthly_data[p.id] = {
                "name": p.full_name_ar,
                "number": p.employee_number,
                "days": days,
                "present_count": present_count,
                "absent_count": absent_count,
                "late_count": late_count,
                "order_count": order_count,
                "leave_count": leave_count,
                "out_days": out_count,
            }

    summary = {
        "present": sum(d["present_count"] for d in monthly_data.values()),
        "absent": sum(d["absent_count"] for d in monthly_data.values()),
        "late": sum(d["late_count"] for d in monthly_data.values()),
        "order": sum(d["order_count"] for d in monthly_data.values()),
        "leave": sum(d["leave_count"] for d in monthly_data.values()),
    }

    departments = session.query(Department).filter(Department.is_deleted == False).all()

    approval = session.query(AttendanceApproval).filter(
        AttendanceApproval.year == year,
        AttendanceApproval.month == month,
        AttendanceApproval.person_type == person_type,
    ).first()

    return render_template(
        "hr/attendance_monthly.html",
        employees=persons,
        monthly_data=monthly_data,
        year=year,
        month=month,
        selected_month=month,
        selected_year=year,
        selected_department=department_id,
        selected_location=location,
        year_range=range(date.today().year - 2, date.today().year + 2),
        months=_MONTHS_AR,
        total_days=total_days,
        start_day=start_day,
        end_day=end_day,
        departments=departments,
        summary=summary,
        person_type=person_type,
        contract_filter=contract_filter,
        contract_types=[c.strip() for c in contract_filter.split(",") if c.strip()] if contract_filter and contract_filter != "all" else [],
        settings=settings,
        period_dates=period_dates,
        period_label=period_label,
        approval=approval,
        print_date=date.today(),
    )


@hr_bp.route("/attendance/cell-save", methods=["POST"])
@login_required
def attendance_cell_save():
    session = get_web_session()
    data = request.get_json()
    if not data:
        return jsonify({"error": "no data"}), 400
    emp_id = data.get("employee_id")
    rec_date = data.get("date")
    status = data.get("status")
    if not emp_id or not rec_date or not status:
        return jsonify({"error": "missing fields"}), 400
    try:
        rec_date = date.fromisoformat(rec_date)
    except ValueError:
        return jsonify({"error": "invalid date"}), 400
    allowed = ["present", "absent", "late", "order", "annual_leave", "sick_leave",
               "emergency_leave", "special_leave", "maternity_leave", "unpaid_leave",
               "hajj_leave", "marriage_leave", "bereavement_leave", "holiday", "rest"]
    if status not in allowed:
        return jsonify({"error": "invalid status"}), 400

    # سائق؟ الحفظ في جدول سجلات السائقين (لا يوجد FK على الموظفين)
    from src.core.models.base_models import Driver
    from src.core.models.hr_models import DriverAttendanceRecord

    if session.query(Driver.id).filter(Driver.id == emp_id).first() is not None:
        existing_d = session.query(DriverAttendanceRecord).filter(
            DriverAttendanceRecord.driver_id == emp_id,
            DriverAttendanceRecord.record_date == rec_date,
        ).first()
        if existing_d:
            existing_d.status = status
            existing_d.entered_by = current_user.id
        else:
            session.add(DriverAttendanceRecord(
                driver_id=emp_id,
                record_date=rec_date,
                status=status,
                is_manual_entry=True,
                entered_by=current_user.id,
            ))
        session.commit()
        return jsonify({"ok": True})

    existing = session.query(AttendanceRecord).filter(
        AttendanceRecord.employee_id == emp_id,
        AttendanceRecord.record_date == rec_date,
    ).first()
    if existing:
        existing.status = status
    else:
        session.add(AttendanceRecord(
            employee_id=emp_id,
            record_date=rec_date,
            status=status,
            is_manual_entry=True,
            entered_by=current_user.id,
        ))
    session.commit()
    return jsonify({"ok": True})


@hr_bp.route("/attendance/save", methods=["POST"])
@login_required
def attendance_save():
    session = get_web_session()
    target_date = request.form.get("date", date.today().isoformat())
    try:
        target_date = date.fromisoformat(target_date)
    except ValueError:
        flash("تاريخ غير صالح", "danger")
        return redirect(url_for("hr.attendance_daily"))

    employee_ids = request.form.getlist("employee_id")
    for emp_id in employee_ids:
        status = request.form.get(f"status_{emp_id}", "").strip()
        if not status:
            continue

        existing = session.query(AttendanceRecord).filter(
            AttendanceRecord.employee_id == emp_id,
            AttendanceRecord.record_date == target_date,
        ).first()

        if existing:
            existing.status = status
            existing.check_in_time = _parse_time(request.form.get(f"check_in_{emp_id}"))
            existing.check_out_time = _parse_time(request.form.get(f"check_out_{emp_id}"))
            existing.delay_minutes = int(request.form.get(f"delay_{emp_id}", 0) or 0)
            existing.early_leave_minutes = int(request.form.get(f"early_leave_{emp_id}", 0) or 0)
            existing.overtime_hours = float(request.form.get(f"overtime_{emp_id}", 0) or 0)
            existing.notes = request.form.get(f"notes_{emp_id}", "").strip() or None
            existing.entered_by = current_user.id
        else:
            record = AttendanceRecord(
                employee_id=emp_id,
                record_date=target_date,
                day_of_week=_get_day_name(target_date),
                status=status,
                check_in_time=_parse_time(request.form.get(f"check_in_{emp_id}")),
                check_out_time=_parse_time(request.form.get(f"check_out_{emp_id}")),
                delay_minutes=int(request.form.get(f"delay_{emp_id}", 0) or 0),
                early_leave_minutes=int(request.form.get(f"early_leave_{emp_id}", 0) or 0),
                overtime_hours=float(request.form.get(f"overtime_{emp_id}", 0) or 0),
                notes=request.form.get(f"notes_{emp_id}", "").strip() or None,
                is_manual_entry=True,
                entered_by=current_user.id,
            )
            session.add(record)

    session.commit()
    flash("تم حفظ سجلات الحضور بنجاح", "success")
    return redirect(url_for("hr.attendance_daily", date=target_date.isoformat()))


@hr_bp.route("/attendance/entry")
@login_required
def attendance_entry():
    session = get_web_session()
    target_date_str = request.args.get("date", date.today().isoformat())
    person_type = request.args.get("type", "employees")
    dept_filter = request.args.get("dept", "all")
    contract_filter = request.args.get("contract", "all")
    try:
        target_date = date.fromisoformat(target_date_str)
    except ValueError:
        target_date = date.today()

    departments_list = session.query(Department).filter(Department.is_deleted == False).all()

    if person_type == "drivers":
        from src.core.models.base_models import Driver
        q = session.query(Driver).filter(
            Driver.is_deleted == False, Driver.status == "active"
        )
        if contract_filter != "all":
            q = q.filter(Driver.contract_type == contract_filter)
        persons = q.all()
        departments = {}
        for p in persons:
            departments[p.id] = "السائقين"
    else:
        q = session.query(Employee).filter(
            Employee.is_deleted == False, Employee.status == "active"
        )
        if dept_filter != "all":
            q = q.filter(Employee.department_id == dept_filter)
        persons = q.all()
        departments = {}
        for emp in persons:
            dept = session.query(Department).filter(Department.id == emp.department_id).first()
            departments[emp.id] = dept.name_ar if dept else "-"

    existing_records = {}
    records = session.query(AttendanceRecord).filter(
        AttendanceRecord.record_date == target_date
    ).all()
    for rec in records:
        existing_records[rec.employee_id] = rec

    today_leaves = session.query(LeaveRequest).filter(
        LeaveRequest.start_date <= target_date,
        LeaveRequest.end_date >= target_date,
        LeaveRequest.status == "approved"
    ).all()
    leave_employee_ids = {lr.employee_id for lr in today_leaves}

    return render_template(
        "hr/attendance_entry.html",
        persons=persons,
        departments=departments,
        existing_records=existing_records,
        leave_employee_ids=leave_employee_ids,
        target_date=target_date,
        person_type=person_type,
        departments_list=departments_list,
        dept_filter=dept_filter,
        contract_filter=contract_filter,
        page_title="ادخال الحضور اليومي"
    )


@hr_bp.route("/attendance/entry/save", methods=["POST"])
@login_required
def attendance_entry_save():
    session = get_web_session()
    target_date_str = request.form.get("date", date.today().isoformat())
    try:
        target_date = date.fromisoformat(target_date_str)
    except ValueError:
        target_date = date.today()

    employee_ids = request.form.getlist("employee_id")
    for emp_id in employee_ids:
        check_in = request.form.get(f"check_in_{emp_id}", "").strip()
        check_out = request.form.get(f"check_out_{emp_id}", "").strip()
        notes = request.form.get(f"notes_{emp_id}", "").strip()

        if check_in:
            status = "present"
        else:
            status = "absent"

        check_in_time = None
        check_out_time = None
        if check_in:
            try:
                check_in_time = time.fromisoformat(check_in)
            except ValueError:
                pass
        if check_out:
            try:
                check_out_time = time.fromisoformat(check_out)
            except ValueError:
                pass

        existing = session.query(AttendanceRecord).filter(
            AttendanceRecord.employee_id == emp_id,
            AttendanceRecord.record_date == target_date,
        ).first()

        if existing:
            existing.status = status
            existing.check_in_time = check_in_time
            existing.check_out_time = check_out_time
            existing.notes = notes or None
            existing.entered_by = current_user.id
            existing.updated_at = datetime.utcnow()
        else:
            record = AttendanceRecord(
                employee_id=emp_id,
                record_date=target_date,
                day_of_week=_get_day_name(target_date),
                status=status,
                check_in_time=check_in_time,
                check_out_time=check_out_time,
                notes=notes or None,
                is_manual_entry=True,
                entered_by=current_user.id,
            )
            session.add(record)

    session.commit()
    flash("تم حفظ سجلات الحضور بنجاح", "success")
    return redirect(url_for("hr.attendance_entry", date=target_date.isoformat()))


@hr_bp.route("/attendance/generate")
@login_required
def attendance_generate():
    session = get_web_session()
    target_date = request.args.get("date", date.today().isoformat())
    try:
        target_date = date.fromisoformat(target_date)
    except ValueError:
        target_date = date.today()

    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).all()

    generated = 0
    for emp in employees:
        existing = session.query(AttendanceRecord).filter(
            AttendanceRecord.employee_id == emp.id,
            AttendanceRecord.record_date == target_date,
        ).first()
        if existing:
            continue

        profile = session.query(EmployeeProfile).filter(
            EmployeeProfile.employee_id == emp.id
        ).first()
        start_date = profile.start_date if profile else emp.hire_date
        if not start_date or target_date < start_date:
            continue

        day_name = _get_day_name(target_date)
        rest_days = (profile.rest_days or "Friday") if profile else "Friday"
        if day_name in rest_days:
            status = AttendanceStatus.WEEKLY_REST
        else:
            status = AttendanceStatus.PRESENT

        record = AttendanceRecord(
            employee_id=emp.id,
            record_date=target_date,
            day_of_week=day_name,
            status=status,
            is_manual_entry=False,
            entered_by=current_user.id,
        )
        session.add(record)
        generated += 1

    session.commit()
    flash(f"تم إنشاء {generated} سجل حضور بنجاح", "success")
    return redirect(url_for("hr.attendance_daily", date=target_date.isoformat()))


@hr_bp.route("/attendance/report")
@login_required
def attendance_report():
    session = get_web_session()

    settings = {}
    rows = session.execute(text("SELECT setting_key, setting_value FROM attendance_settings")).fetchall()
    for row in rows:
        settings[row[0]] = row[1]

    year = int(request.args.get("year", date.today().year))
    month = int(request.args.get("month", date.today().month))
    department_id = request.args.get("department_id", "").strip()

    default_start = int(settings.get("start_day", "26"))
    default_end = int(settings.get("end_day", "25"))

    start_day = request.args.get("start_day", "").strip()
    end_day = request.args.get("end_day", "").strip()
    start_day = int(start_day) if start_day else default_start
    end_day = int(end_day) if end_day else default_end

    person_types = request.args.getlist("person_type")
    if not person_types:
        person_types = ["employees"]

    from src.core.models.base_models import Driver

    months_ar = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
                 "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

    departments = session.query(Department).filter(
        Department.is_deleted == False
    ).order_by(Department.name_ar).all()

    all_persons = []
    person_type_map = {}

    if "employees" in person_types:
        employees_q = session.query(Employee).filter(
            Employee.is_deleted == False, Employee.status == "active"
        )
        if department_id:
            employees_q = employees_q.filter(Employee.department_id == department_id)
        for emp in employees_q.order_by(Employee.full_name_ar).all():
            all_persons.append(emp)
            person_type_map[emp.id] = "employees"

    if "drivers_reserve" in person_types:
        drivers_q = session.query(Driver).filter(
            Driver.is_deleted == False, Driver.status == "active",
            Driver.contract_type.in_(["احتياط", "reserve"])
        )
        for drv in drivers_q.order_by(Driver.full_name_ar).all():
            all_persons.append(drv)
            person_type_map[drv.id] = "drivers_reserve"

    if "drivers_seasonal" in person_types:
        drivers_q = session.query(Driver).filter(
            Driver.is_deleted == False, Driver.status == "active",
            Driver.contract_type.in_(["موسمي", "seasonal"])
        )
        for drv in drivers_q.order_by(Driver.full_name_ar).all():
            all_persons.append(drv)
            person_type_map[drv.id] = "drivers_seasonal"

    if "national_transport" in person_types:
        drivers_q = session.query(Driver).filter(
            Driver.is_deleted == False, Driver.status == "active",
            Driver.contract_type.in_(["ايجار لغرض التمليك", "rent_to_own"])
        )
        for drv in drivers_q.order_by(Driver.full_name_ar).all():
            all_persons.append(drv)
            person_type_map[drv.id] = "national_transport"

    if "drivers_public" in person_types:
        drivers_q = session.query(Driver).filter(
            Driver.is_deleted == False, Driver.status == "active",
            Driver.contract_type.in_(["ركوبة عامة", "public_transport"])
        )
        for drv in drivers_q.order_by(Driver.full_name_ar).all():
            all_persons.append(drv)
            person_type_map[drv.id] = "drivers_public"

    total_days = 30

    if start_day < 1: start_day = 1
    if end_day > total_days: end_day = total_days

    report_data = []
    for person in all_persons:
        pid = person.id
        ptype = person_type_map.get(pid, "employees")
        full_name = getattr(person, 'full_name_ar', '')
        emp_number = getattr(person, 'employee_number', '') or getattr(person, 'driver_number', '') or '-'

        records = session.query(AttendanceRecord).filter(
            AttendanceRecord.employee_id == pid,
            AttendanceRecord.record_date >= date(year, month, min(start_day, total_days)),
            AttendanceRecord.record_date <= date(year, month, min(end_day, total_days)),
        ).all()

        rec_map = {}
        for r in records:
            rec_map[r.record_date.day] = r

        stats = {
            "present": 0, "absent": 0, "late": 0, "leave": 0,
            "rest": 0, "mission": 0, "training": 0, "sick": 0,
            "overtime": 0, "total_hours": 0.0
        }

        daily = []
        for day in range(start_day, end_day + 1):
            rec = rec_map.get(day)
            if rec:
                status_short = _get_status_short(rec.status)
                daily.append({
                    "day": day,
                    "status": rec.status,
                    "status_short": status_short,
                    "check_in": rec.check_in_time.strftime('%H:%M') if rec.check_in_time else "-",
                    "check_out": rec.check_out_time.strftime('%H:%M') if rec.check_out_time else "-",
                    "delay": rec.delay_minutes or 0,
                    "work_hours": rec.work_hours or 0,
                })
                if rec.status in ("present", "late", "early_leave", "overtime"):
                    stats["present"] += 1
                    stats["total_hours"] += rec.work_hours or 0
                elif rec.status in ("absent", "absent_excused", "absent_unexcused"):
                    stats["absent"] += 1
                elif rec.status == "late":
                    stats["late"] += 1
                elif rec.status in ("annual_leave", "sick_leave", "emergency_leave",
                                     "special_leave", "maternity_leave", "unpaid_leave",
                                     "hajj_leave", "marriage_leave", "bereavement_leave"):
                    stats["leave"] += 1
                elif rec.status == "weekly_rest":
                    stats["rest"] += 1
                elif rec.status == "mission":
                    stats["mission"] += 1
                elif rec.status == "training":
                    stats["training"] += 1
                elif rec.status == "sick_leave":
                    stats["sick"] += 1
            else:
                daily.append({
                    "day": day, "status": "", "status_short": "-",
                    "check_in": "-", "check_out": "-", "delay": 0, "work_hours": 0,
                })

        report_data.append({
            "person": person,
            "person_type": ptype,
            "full_name": full_name,
            "emp_number": emp_number,
            "daily": daily,
            "stats": stats,
        })

    return render_template("hr/attendance_report.html",
        report_data=report_data,
        year=year, month=month,
        month_name=months_ar[month - 1],
        total_days=total_days,
        start_day=start_day,
        end_day=end_day,
        departments=departments,
        department_id=department_id,
        person_types=person_types,
        settings=settings,
        today=date.today(),
    )


def _get_status_short(status):
    mapping = {
        "present": "✓",
        "absent": "غ",
        "absent_excused": "غ",
        "absent_unexcused": "غ",
        "late": "م",
        "early_leave": "خ",
        "annual_leave": "ج",
        "sick_leave": "ج",
        "emergency_leave": "ج",
        "special_leave": "ج",
        "maternity_leave": "ج",
        "unpaid_leave": "ج",
        "hajj_leave": "ج",
        "marriage_leave": "ج",
        "bereavement_leave": "ج",
        "mission": "مأ",
        "training": "ت",
        "weekly_rest": "ر",
        "official_holiday": "ع",
        "permission": "ص",
        "half_day": "ن",
        "overtime": "إض",
        "order": "أ",
    }
    return mapping.get(status, "-")


def _get_status_color(status):
    mapping = {
        "present": "#22c55e",
        "absent": "#ef4444",
        "absent_excused": "#ef4444",
        "absent_unexcused": "#ef4444",
        "late": "#f59e0b",
        "early_leave": "#f59e0b",
        "annual_leave": "#3b82f6",
        "sick_leave": "#3b82f6",
        "emergency_leave": "#3b82f6",
        "special_leave": "#3b82f6",
        "maternity_leave": "#3b82f6",
        "unpaid_leave": "#3b82f6",
        "hajj_leave": "#3b82f6",
        "marriage_leave": "#3b82f6",
        "bereavement_leave": "#3b82f6",
        "mission": "#8b5cf6",
        "training": "#06b6d4",
        "weekly_rest": "#6b7280",
        "official_holiday": "#6b7280",
        "permission": "#14b8a6",
        "half_day": "#f97316",
        "overtime": "#10b981",
    }
    return mapping.get(status, "#6b7280")


@hr_bp.route("/attendance/approve", methods=["POST"])
@login_required
def attendance_approve():
    session = get_web_session()
    data = request.get_json()
    year = data.get("year", date.today().year)
    month = data.get("month", date.today().month)
    person_type = data.get("person_type", "employees")
    role = data.get("role")

    approval = session.query(AttendanceApproval).filter(
        AttendanceApproval.year == year,
        AttendanceApproval.month == month,
        AttendanceApproval.person_type == person_type,
    ).first()

    if not approval:
        approval = AttendanceApproval(
            year=year, month=month, person_type=person_type
        )
        session.add(approval)

    now = datetime.utcnow()
    if role == "executive":
        if approval.executive_approved:
            approval.executive_approved = False
            approval.executive_approved_by = None
            approval.executive_approved_at = None
        else:
            approval.executive_approved = True
            approval.executive_approved_by = str(current_user.id)
            approval.executive_approved_at = now
    elif role == "hr":
        if approval.hr_approved:
            approval.hr_approved = False
            approval.hr_approved_by = None
            approval.hr_approved_at = None
        else:
            approval.hr_approved = True
            approval.hr_approved_by = str(current_user.id)
            approval.hr_approved_at = now

    session.commit()
    return jsonify({"success": True, "executive": approval.executive_approved, "hr": approval.hr_approved})


@hr_bp.route("/attendance/report/pdf")
@login_required
def attendance_report_pdf():
    session = get_web_session()
    year = int(request.args.get("year", date.today().year))
    department_id = request.args.get("department_id", "").strip()
    person_type = request.args.get("person_type", "employees")
    contract_filter = request.args.get("contract", "all")
    location = request.args.get("location", "").strip()

    settings = {}
    rows = session.execute(text("SELECT setting_key, setting_value FROM attendance_settings")).fetchall()
    for row in rows:
        settings[row[0]] = row[1]
    # v2.33: نفس مفتاح الكشف الشهري — الشهر المختار يحدد بداية الفترة
    month_arg = request.args.get("month", "").strip()
    default_month = min(max(int(settings.get("start_month", str(date.today().month))), 1), 12)
    month = int(month_arg) if month_arg.isdigit() and 1 <= int(month_arg) <= 12 else default_month
    period_start, period_end, period_dates = _settings_period(settings, year, anchor_month=month)
    total_days = len(period_dates)
    # قاعدة التقرير: كل شهر 30 يوماً لحساب أيام الحضور (بغض النظر عن طول الفترة المعروضة)
    calc_days = int(settings.get("total_days", "30"))

    approval = session.query(AttendanceApproval).filter(
        AttendanceApproval.year == year,
        AttendanceApproval.month == month,
        AttendanceApproval.person_type == person_type,
    ).first()

    months_ar = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
                 "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

    if person_type == "drivers":
        from src.core.models.base_models import Driver
        q = session.query(Driver).filter(Driver.is_deleted == False, Driver.status == "active")
        if contract_filter and contract_filter != "all":
            contract_types_list = [c.strip() for c in contract_filter.split(",") if c.strip()]
            if contract_types_list:
                ar_to_en = {"موسمي": "seasonal", "احتياطي": "reserve", "احتياط": "reserve", "ركوبة عامة": "public_transport", "ايجار لغرض التمليك": "rent_to_own"}
                mapped = list({*contract_types_list, *[ar_to_en.get(c, c) for c in contract_types_list]})
                q = q.filter(Driver.contract_type.in_(mapped))
        if location:
            q = q.filter(Driver.work_location == location)
        persons = q.order_by(Driver.full_name_ar).all()
    else:
        employees_q = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active")
        if department_id:
            employees_q = employees_q.filter(Employee.department_id == department_id)
        persons = employees_q.order_by(Employee.full_name_ar).all()

    # السجلات: الموظفون من جدول الحضور، والسائقون من جدول سجلات السائقين مع نوافذ الحضور
    # (من تاريخ المباشرة إلى الإيقاف) — مطابقة تماماً للكشف الشهري على الشاشة
    emp_records = {}
    driver_records = {}
    driver_windows = {}
    if person_type == "drivers":
        from src.core.models.hr_models import DriverAttendanceRecord
        from src.core.models.vehicle_models import DriverSuspension

        for r in session.query(DriverAttendanceRecord).filter(
            DriverAttendanceRecord.record_date >= period_start,
            DriverAttendanceRecord.record_date <= period_end,
        ).all():
            driver_records.setdefault(r.driver_id, {})[r.record_date] = r.status

        ev_map = {}
        drv_ids = [p.id for p in persons]
        if drv_ids:
            ev_rows = (
                session.query(DriverSuspension)
                .filter(DriverSuspension.driver_id.in_(drv_ids))
                .order_by(DriverSuspension.suspension_date.asc(), DriverSuspension.created_at.asc())
                .all()
            )
            for ev in ev_rows:
                ev_map.setdefault(ev.driver_id, []).append((ev.suspension_date, ev.status))
        for p in persons:
            wins = []
            open_from = p.join_date or date.min
            for ev_date, ev_status in ev_map.get(p.id, []):
                if p.join_date and ev_date < p.join_date:
                    continue
                if ev_status == "inactive":
                    if open_from is not None and ev_date > open_from:
                        wins.append((open_from, ev_date))
                        open_from = None
                else:
                    if open_from is None:
                        open_from = ev_date
            if open_from is not None:
                wins.append((open_from, None))
            if not wins:
                wins = [(p.join_date or date.min, None)] if p.status == "active" else []
            driver_windows[p.id] = wins
        persons = [
            p for p in persons
            if any(s0 <= period_end and (e0 is None or period_start < e0)
                   for s0, e0 in driver_windows[p.id])
        ]
    else:
        for r in session.query(AttendanceRecord).filter(
            AttendanceRecord.record_date >= period_start,
            AttendanceRecord.record_date <= period_end,
        ).all():
            emp_records.setdefault(r.employee_id, {})[r.record_date] = r.status

    report_data = []
    for p in persons:
        days = {}
        present_count = 0
        absent_count = 0
        order_count = 0
        leave_count = 0
        out_count = 0
        for i, d in enumerate(period_dates, 1):
            if person_type == "drivers":
                if not any(s0 <= d and (e0 is None or d < e0)
                           for s0, e0 in driver_windows.get(p.id, [])):
                    days[str(i)] = "outside"
                    out_count += 1
                    continue
                s = driver_records.get(p.id, {}).get(d) or "present"
            else:
                s = emp_records.get(p.id, {}).get(d) or "present"
            days[str(i)] = s
            if s == "present": present_count += 1
            elif s in ["absent", "absent_unexcused"]: absent_count += 1
            elif s == "order": order_count += 1
            elif s in ["leave", "annual_leave", "sick_leave", "emergency_leave",
                       "special_leave", "maternity_leave", "unpaid_leave",
                       "hajj_leave", "marriage_leave", "bereavement_leave"]: leave_count += 1
            elif s == "outside": out_count += 1
        emp_name = p.full_name_ar or ""
        emp_num = p.driver_number if person_type == "drivers" else p.employee_number
        report_data.append({
            "name": emp_name, "number": emp_num or "",
            "days": days, "present": present_count, "absent": absent_count,
            "order": order_count, "leave": leave_count, "out": out_count,
        })
    type_label = "السائقين" if person_type == "drivers" else "الموظفين"

    import re
    import arabic_reshaper
    from bidi.algorithm import get_display

    def ar(text):
        t = text or ""
        if len(t) <= 2:
            return t
        reshaped = arabic_reshaper.reshape(t)
        return get_display(reshaped)

    # «شهر» (حرفان) تحتاج تشكيل واتجاهاً كاملين بخلاف الرموز المفردة
    MONTH_TXT = get_display(arabic_reshaper.reshape("شهر"))

    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas as pdf_canvas
    from reportlab.lib import colors
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    import io

    pdfmetrics.registerFont(TTFont("Ar", r"C:\Windows\Fonts\trado.ttf"))
    pdfmetrics.registerFont(TTFont("ArBd", r"C:\Windows\Fonts\tahomabd.ttf"))

    buf = io.BytesIO()
    page_w, page_h = landscape(A4)
    c = pdf_canvas.Canvas(buf, pagesize=landscape(A4))

    margin = 10 * mm
    name_w = 50 * mm
    num_w = 16 * mm
    fixed_w = name_w + num_w
    stats_w = 36 * mm
    avail = page_w - margin * 2 - fixed_w - stats_w
    col_w = avail / total_days

    hdr_h = 9.5 * mm
    row_h = 6 * mm

    navy = colors.HexColor("#0f172a")
    hdr_bg = colors.HexColor("#e2e8f0")
    hdr_bg_alt = colors.HexColor("#f1f5f9")
    bar_bg = colors.HexColor("#eef2f7")
    blue = colors.HexColor("#2563eb")
    green = colors.HexColor("#16a34a")
    red = colors.HexColor("#dc2626")
    purple = colors.HexColor("#7c3aed")
    blue_s = colors.HexColor("#2563eb")
    amber = colors.HexColor("#d97706")
    amber_d = colors.HexColor("#b45309")
    slate = colors.HexColor("#64748b")
    bg_alt = colors.HexColor("#f1f5f9")
    line_c = colors.HexColor("#e2e8f0")
    white = colors.white
    grid_c = colors.HexColor("#eef2f7")
    edge_c = colors.HexColor("#cbd5e1")
    tint_p = colors.HexColor("#f0fdf4")
    tint_a = colors.HexColor("#fef2f2")
    tint_o = colors.HexColor("#f5f3ff")
    tint_l = colors.HexColor("#eff6ff")
    tint_d = colors.HexColor("#fffbeb")
    wd_initial = {0: "ن", 1: "ث", 2: "ر", 3: "خ", 4: "ج", 5: "س", 6: "ح"}

    sc = {
        "present": green, "absent": red, "absent_unexcused": red,
        "late": amber, "order": purple,
        "annual_leave": blue_s, "sick_leave": blue_s, "emergency_leave": blue_s,
        "special_leave": blue_s, "maternity_leave": blue_s, "unpaid_leave": blue_s,
        "hajj_leave": blue_s, "marriage_leave": blue_s, "bereavement_leave": blue_s,
        "leave": blue_s, "holiday": slate,
    }

    legend_items = [
        ("✓", "حاضر", green), ("غ", "غائب", red), ("م", "متأخر", amber),
        ("أ", "أمر عمل", purple), ("ج", "إجازة", blue_s), ("ع", "عطلة", slate),
    ]

    def draw_chip(cx, cy, short, clr):
        swc, shc = 4.5 * mm, 4 * mm
        c.setFillColor(clr)
        c.roundRect(cx, cy, swc, shc, 1, fill=1, stroke=0)
        if short == "✓":
            # خطوط متجهة (خط Tahoma لا يحتوي محرف ✓)
            c.setStrokeColor(white)
            c.setLineWidth(0.8)
            c.setLineCap(1)
            c.line(cx + 1.1 * mm, cy + 2.0 * mm, cx + 1.9 * mm, cy + 1.2 * mm)
            c.line(cx + 1.9 * mm, cy + 1.2 * mm, cx + 3.5 * mm, cy + 3.0 * mm)
        else:
            c.setFillColor(white)
            c.setFont("ArBd", 6.5)
            c.drawCentredString(cx + swc / 2, cy + 1 * mm, short)

    def draw_top_bar(y):
        c.setFillColor(bar_bg)
        c.rect(0, page_h - 12*mm, page_w, 10*mm, fill=1, stroke=0)
        c.setFillColor(navy)
        c.setFont("ArBd", 14)
        c.drawCentredString(page_w/2, page_h - 6.8*mm, ar("شركة اعمار ليبيا لنقل الركاب"))
        c.setFont("Ar", 7.5)
        c.setFillColor(slate)
        c.drawCentredString(page_w/2, page_h - 10.2*mm, ar("شركة اعمار ليبيا القابضة"))
        c.setFillColor(colors.HexColor("#3b82f6"))
        c.rect(0, page_h - 12.7*mm, page_w, 0.7*mm, fill=1, stroke=0)
        return page_h - 20 * mm

    def draw_title(y, cont=False):
        title = ("كشف الحضور والانصراف — %s — %d %s - %d %s %d" % (
            type_label,
            period_start.day, months_ar[period_start.month - 1],
            period_end.day, months_ar[period_end.month - 1], period_end.year))
        if cont:
            title += " (استمرار)"
        c.setFillColor(hdr_bg)
        c.roundRect(margin, y - 3*mm, page_w - margin*2, 9*mm, 3, fill=1, stroke=0)
        c.setFillColor(navy)
        c.setFont("ArBd", 10.5)
        c.drawCentredString(page_w/2, y - 0.5*mm, ar(title))
        return y - 12 * mm

    def draw_cols(y):
        x = page_w - margin - fixed_w
        c.setFillColor(hdr_bg)
        c.roundRect(x, y - hdr_h, name_w + num_w, hdr_h, 2, fill=1, stroke=0)
        c.setFillColor(navy)
        c.setFont("ArBd", 7.5)
        name_lbl = ar("اسم السائق" if person_type == "drivers" else "اسم الموظف")
        c.drawCentredString(x + num_w + name_w/2, y - hdr_h + hdr_h/2 - 1.2*mm, name_lbl)
        c.drawCentredString(x + num_w/2, y - hdr_h + hdr_h/2 - 1.2*mm, ar("الرقم"))

        for i in range(total_days):
            dx = page_w - margin - fixed_w - (i + 1) * col_w
            weekend = period_dates[i].weekday() >= 5
            if weekend:
                c.setFillColor(colors.HexColor("#fef2f2"))
            else:
                c.setFillColor(hdr_bg_alt if i % 2 == 0 else hdr_bg)
            c.rect(dx, y - hdr_h, col_w, hdr_h, fill=1, stroke=0)
            c.setFillColor(red if weekend else navy)
            c.setFont("Helvetica-Bold", 7)
            c.drawCentredString(dx + col_w/2, y - hdr_h + 4.6*mm, str(period_dates[i].day))
            c.setFont("ArBd", 5.5)
            c.setFillColor(red if weekend else slate)
            c.drawCentredString(dx + col_w/2, y - hdr_h + 1.3*mm, wd_initial[period_dates[i].weekday()])

        sx = page_w - margin - fixed_w - total_days * col_w - stats_w
        sw = stats_w / 4
        # أعمدة مطابقة لجدول الطباعة: غ | أ | ج | عدد الايام (من اليمين لليسار)
        # v2.65: رؤوس الإحصاء 4.5/6.5 ← 6/7pt مع تصغير تلقائي لئلا يتجاوز العمود 9مم
        labels = [("غ", red), ("أ", purple), ("ج", blue_s), ("عدد الايام", amber)]
        for i, (lbl, clr) in enumerate(reversed(labels)):
            c.setFillColor(clr)
            c.rect(sx + i*sw, y - hdr_h, sw, hdr_h, fill=1, stroke=0)
            c.setFillColor(white)
            hdr_lbl = ar(lbl)
            hdr_size = 6 if len(lbl) > 3 else 7
            # حدّ مرن: يسمح بتجاوز 1مم داخل عمود 9مم لئلا يهبط «عدد الايام» إلى 4.5pt
            while hdr_size > 5.5 and c.stringWidth(hdr_lbl, "ArBd", hdr_size) > sw + 1 * mm:
                hdr_size -= 0.5
            c.setFont("ArBd", hdr_size)
            c.drawCentredString(sx + i*sw + sw/2, y - hdr_h + hdr_h/2 - 1.2*mm, hdr_lbl)

        c.setStrokeColor(edge_c)
        c.setLineWidth(0.4)
        c.line(x + num_w, y - hdr_h, x + num_w, y)
        for bx in (margin, sx + stats_w, page_w - margin):
            c.line(bx, y - hdr_h, bx, y)
        c.setStrokeColor(edge_c)
        c.setLineWidth(0.6)
        c.line(margin, y - hdr_h, page_w - margin, y - hdr_h)
        return y - hdr_h

    y = page_h - 4 * mm
    y = draw_top_bar(y)
    y = draw_title(y)
    c.setStrokeColor(green)
    c.setLineWidth(1.5)
    c.line(margin, y, page_w - margin, y)
    y -= 2 * mm
    y = draw_cols(y)

    # ترقيم الصفحات: «صفحة N من M» (يُحسب العدد الإجمالي بنفس منطق التقسيم)
    y_first = y
    total_pages = 1
    yy = y_first
    for _ in range(len(report_data)):
        if yy < 20 * mm:
            total_pages += 1
            yy = y_first
        yy -= row_h
    page_no = 1

    def draw_footer():
        c.setFillColor(slate)
        c.setFont("Ar", 6.5)
        c.drawCentredString(page_w / 2, 5 * mm, ar(f"صفحة {page_no} من {total_pages}"))

    draw_footer()

    for idx, row in enumerate(report_data):
        if y < 20 * mm:
            c.showPage()
            page_no += 1
            y = page_h - 4 * mm
            y = draw_top_bar(y)
            y = draw_title(y, True)
            c.setStrokeColor(green)
            c.setLineWidth(1.5)
            c.line(margin, y, page_w - margin, y)
            y -= 2 * mm
            y = draw_cols(y)
            draw_footer()

        sx = page_w - margin - fixed_w - total_days * col_w - stats_w
        sw = stats_w / 4

        if idx % 2 == 0:
            c.setFillColor(bg_alt)
            c.rect(margin, y - row_h, fixed_w + total_days*col_w + stats_w, row_h, fill=1, stroke=0)

        for j, tint in enumerate([tint_d, tint_l, tint_o, tint_a]):
            c.setFillColor(tint)
            c.rect(margin + j * sw, y - row_h, sw, row_h, fill=1, stroke=0)

        c.setStrokeColor(line_c)
        c.setLineWidth(0.3)
        c.line(margin, y - row_h, margin + fixed_w + total_days*col_w + stats_w, y - row_h)

        x = page_w - margin
        # اسم الموظف bigger (12pt ≈ 16px في HTML، وعمود أوسع 50mm) — قصّ/تقليص تلقائي
        # ليبقى داخل العمود (إزالة الرموز غير المدعومة في الخط مثل ♚ التي تظهر مربعات سوداء)
        nm = re.sub(r"[^0-9A-Za-z\u0600-\u06FF\u0750-\u077F\s\-_().,']", "", row["name"] or "")
        name_size = 12.0
        name_avail = name_w - 2.5 * mm
        while c.stringWidth(ar(nm), "Ar", name_size) > name_avail and len(nm) > 6:
            nm = nm[:-1]
        while name_size > 10.5 and c.stringWidth(ar(nm), "Ar", name_size) > name_avail:
            name_size -= 0.5
        c.setFillColor(navy)
        c.setFont("Ar", name_size)
        c.drawRightString(x - 2*mm, y - row_h + 2.1*mm, ar(nm))
        # الرقم الوظيفي bigger as well مع تقليص تلقائي ليطابق عرض عمود الرقم
        # (الأرقام العربية تُرسم بخط «Ar» لأن Helvetica يعرضها مربعات)
        num_raw = (row["number"] or "")[:12]
        if any("\u0600" <= ch <= "\u06FF" for ch in num_raw):
            num_font, num_draw = "Ar", ar(num_raw)
        else:
            num_font, num_draw = "Helvetica", num_raw
        num_size = 7.5
        num_avail = num_w - 1.5 * mm
        while num_size > 5.5 and c.stringWidth(num_draw, num_font, num_size) > num_avail:
            num_size -= 0.5
        c.setFont(num_font, num_size)
        c.setFillColor(slate)
        c.drawCentredString(x - name_w - num_w/2, y - row_h + 2.1*mm, num_draw)

        for i in range(1, total_days + 1):
            st = row["days"].get(str(i), "present")
            dx = page_w - margin - fixed_w - i * col_w
            if st == "outside":
                # خارج فترة العمل (قبل المباشرة/أثناء الإيقاف) — خلية فارغة بنفس لون الشاشة (.att-out)
                c.setFillColor(bg_alt)
                c.rect(dx, y - row_h, col_w, row_h, fill=1, stroke=0)
                continue
            if period_dates[i-1].weekday() >= 5:
                c.setFillColor(colors.HexColor("#fef2f2"))
                c.rect(dx, y - row_h, col_w, row_h, fill=1, stroke=0)
            clr = sc.get(st, slate)
            cx = dx + (col_w - 4.5 * mm) / 2
            cy = y - row_h + (row_h - 4 * mm) / 2
            draw_chip(cx, cy, _get_status_short(st), clr)

        # قاعدة التقرير:30 يوماً - أيام الغياب - أيام خارج النطاق (الإجازات لا تُخصم) — وإذا بلغت 30 تُكتب «شهر»
        days_val = max(calc_days - row["absent"] - row.get("out", 0), 0)
        for i, (val, clr) in enumerate([(row["absent"], red), (row["order"], purple), (row["leave"], blue_s), (days_val, amber_d)]):
            c.setFillColor(clr)
            cx_st = sx + (3 - i)*sw + sw/2
            if i == 3 and days_val >= calc_days:
                c.setFont("ArBd", 7)
                c.drawCentredString(cx_st, y - row_h + 2.0*mm, MONTH_TXT)
            else:
                c.setFont("Helvetica-Bold", 7.5)
                c.drawCentredString(cx_st, y - row_h + 2.2*mm, str(val))

        c.setStrokeColor(grid_c)
        c.setLineWidth(0.3)
        for i in range(1, total_days):
            bx = page_w - margin - fixed_w - i * col_w
            c.line(bx, y, bx, y - row_h)
        c.setStrokeColor(edge_c)
        c.setLineWidth(0.4)
        for bx in (margin, sx + stats_w, page_w - margin, page_w - margin - fixed_w + num_w):
            c.line(bx, y, bx, y - row_h)
        y -= row_h

    # صف الإجماليات: (غ | أ | ج) — بدون خانة «عدد الايام» في المجموع (طلب المستخدم إخفاءها)
    if report_data:
        sw = stats_w / 4
        sx = page_w - margin - fixed_w - total_days * col_w - stats_w
        total_a = sum(r["absent"] for r in report_data)
        total_o = sum(r["order"] for r in report_data)
        total_l = sum(r["leave"] for r in report_data)
        c.setFillColor(colors.HexColor("#e2e8f0"))
        c.rect(margin, y - row_h, fixed_w + total_days * col_w + stats_w, row_h, fill=1, stroke=0)
        c.setStrokeColor(edge_c)
        c.setLineWidth(0.5)
        c.line(margin, y, page_w - margin, y)
        c.line(margin, y - row_h, page_w - margin, y - row_h)
        c.setFillColor(navy)
        c.setFont("ArBd", 7.5)
        c.drawRightString(page_w - margin - 2 * mm, y - row_h + 2.1 * mm, ar("الاجمالي الكلي"))
        for i, (val, clr) in enumerate([(total_a, red), (total_o, purple), (total_l, blue_s)]):
            c.setFillColor(clr)
            c.setFont("Helvetica-Bold", 8)
            c.drawCentredString(sx + (3 - i) * sw + sw / 2, y - row_h + 2.2 * mm, str(val))
        for bx in (margin, sx + stats_w, page_w - margin, page_w - margin - fixed_w + num_w):
            c.line(bx, y, bx, y - row_h)
        y -= row_h

    # كتلة الختام (بيانات + مفتاح + توقيعات) — صفحة جديدة إن لم يتسع الحجم
    # v2.61: الحجز 32مم بدل 13 — الختم 25.4مم فوق السطر (مطابقة HTML 96px)
    if y < 74 * mm:
        c.showPage()
        page_no += 1
        y = page_h - 4 * mm
        y = draw_top_bar(y)
        y = draw_title(y, True)
        c.setStrokeColor(green)
        c.setLineWidth(1.5)
        c.line(margin, y, page_w - margin, y)
        draw_footer()
        y -= 2 * mm

    y -= 4 * mm
    c.setStrokeColor(green)
    c.setLineWidth(1.5)
    c.line(margin, y, page_w - margin, y)
    y -= 5 * mm

    c.setFillColor(slate)
    c.setFont("Ar", 7)
    period_txt = f"{period_dates[0].strftime('%Y-%m-%d')} الى {period_dates[-1].strftime('%Y-%m-%d')}"
    c.drawRightString(page_w - margin, y, ar(f"عدد {type_label}: {len(report_data)}  |  الفترة: {period_txt}  |  تاريخ الطباعة: {date.today().strftime('%Y-%m-%d')}"))

    # مفتاح الرموز (لقراءة رموز الأيام بوضوح)
    y -= 8 * mm
    c.setFillColor(colors.HexColor("#f8fafc"))
    c.roundRect(margin, y - 3*mm, page_w - margin*2, 8*mm, 2, fill=1, stroke=0)
    cursor = page_w - margin - 3*mm
    c.setFillColor(navy)
    c.setFont("ArBd", 7)
    prefix = ar("مفتاح الرموز:")
    c.drawRightString(cursor, y, prefix)
    cursor -= c.stringWidth(prefix, "ArBd", 7) + 3 * mm
    for short_l, lbl_l, clr_l in legend_items:
        draw_chip(cursor - 4.5 * mm, y - 1.8 * mm, short_l, clr_l)
        cursor -= 6 * mm
        c.setFillColor(slate)
        c.setFont("Ar", 7)
        lbl_shaped = ar(lbl_l)
        c.drawRightString(cursor, y, lbl_shaped)
        cursor -= c.stringWidth(lbl_shaped, "Ar", 7) + 4 * mm

    y -= 32 * mm
    c.setStrokeColor(line_c)
    c.setLineWidth(0.4)

    from src.web.routes.users import draw_marks_pdf

    exec_approved = approval and approval.executive_approved
    hr_approved = approval and approval.hr_approved

    # v2.61: نصّ «قسم الشؤون الادارية» بدل «مدير قسم…» (نفس مربعات HTML) +
    # سطر 65مم وختم 25.4مم وتوقيع 12.2مم (96px/46px)
    sig_items = [
        {"role": "قسم الشؤون الادارية", "label": ar("قسم الشؤون الادارية"), "x": page_w - margin - 70*mm, "approved": hr_approved},
        {"role": "المدير التنفيذي", "label": ar("المدير التنفيذي"), "x": margin, "approved": exec_approved},
    ]
    for item in sig_items:
        pos = item["x"]
        c.line(pos, y, pos + 65*mm, y)
        # v2.53: صورة التوقيع يميناً والختم يساراً فوق السطر + اسم صاحب الصفة
        owner = draw_marks_pdf(c, pos + 32.5*mm, y, item["role"], max_w=65*mm,
                               max_h=12.2*mm, gap=1.2*mm, stamp_max_h=25.4*mm)
        c.setFont("ArBd", 8)
        c.setFillColor(slate)
        c.drawCentredString(pos + 32.5*mm, y - 4*mm, item["label"])
        if owner is not None:
            c.setFont("ArBd", 7)
            c.drawCentredString(pos + 32.5*mm, y - 8.5*mm, ar(owner.full_name_ar))

        if item["approved"]:
            c.saveState()
            c.translate(pos + 32.5*mm, y - 13*mm)
            c.rotate(15)
            c.setFillColor(colors.HexColor("#16a34a"))
            c.setFont("ArBd", 12)
            c.drawCentredString(0, 0, ar("معتمد"))
            c.setStrokeColor(colors.HexColor("#16a34a"))
            c.setLineWidth(1.5)
            c.roundRect(-16*mm, -3*mm, 32*mm, 6*mm, 3, stroke=1, fill=0)
            c.restoreState()

    c.save()
    buf.seek(0)

    response = make_response(buf.getvalue())
    response.headers["Content-Type"] = "application/pdf"
    response.headers["Content-Disposition"] = f"attachment; filename=attendance_{year}_{month}.pdf"
    # منع كاش المتصفح: حتى لا يعيد تنزيل الملف القديم لنفس الرابط بعد أي تعديل
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    response.headers["Expires"] = "0"
    return response


# ============================================================
# CONTRACT TYPES & CLASSIFICATIONS
# ============================================================

@hr_bp.route("/contract-types")
@login_required
def contract_types_page():
    from src.web.contract_types import get_contract_types, get_activity_types
    session = get_web_session()
    contract_types = get_contract_types(session)
    activity_types = get_activity_types(session)
    return render_template(
        "hr/contract_types.html",
        contract_types=contract_types,
        activity_types=activity_types,
    )


@hr_bp.route("/contract-types/add", methods=["POST"])
@login_required
def contract_type_add():
    from src.web.contract_types import add_type
    session = get_web_session()
    kind = request.form.get("kind", "contract").strip()
    label = request.form.get("label", "").strip()
    value = request.form.get("value", "").strip() or None
    ok, msg = add_type(kind, label, value=value, session=session)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("hr.contract_types_page"))


@hr_bp.route("/contract-types/delete", methods=["POST"])
@login_required
def contract_type_delete():
    from src.web.contract_types import delete_type
    session = get_web_session()
    kind = request.form.get("kind", "contract").strip()
    value = request.form.get("value", "").strip()
    ok, msg = delete_type(kind, value, session=session)
    flash(msg, "success" if ok else "danger")
    return redirect(url_for("hr.contract_types_page"))


@hr_bp.route("/contract-types/api", methods=["POST"])
@login_required
def contract_type_api():
    from src.web.contract_types import add_type, delete_type, get_type_list
    session = get_web_session()
    data = request.get_json(silent=True) or {}
    action = data.get("action", request.form.get("action", ""))
    kind = data.get("kind", request.form.get("kind", "contract"))
    if action == "add":
        ok, msg = add_type(kind, data.get("label", ""), value=data.get("value") or None, session=session)
        return jsonify({"ok": ok, "message": msg})
    if action == "delete":
        ok, msg = delete_type(kind, data.get("value", ""), session=session)
        return jsonify({"ok": ok, "message": msg})
    if action == "list":
        pairs = get_type_list(kind, session=session)
        return jsonify({"ok": True, "items": [{"value": v, "label": l} for v, l in pairs]})
    return jsonify({"ok": False, "message": "إجراء غير صحيح"}), 400


# ============================================================
# ATTENDANCE SETTINGS
# ============================================================

@hr_bp.route("/attendance/settings")
@login_required
def attendance_settings():
    session = get_web_session()
    settings = {}
    rows = session.execute(text("SELECT setting_key, setting_value FROM attendance_settings")).fetchall()
    for row in rows:
        settings[row[0]] = row[1]
    # شهر البداية/النهاية قد لا يكون محفوظاً بعد — اعرض قيمة افتراضية من الشهر الحالي
    settings.setdefault("start_month", str(date.today().month))
    settings.setdefault("end_month", str(date.today().month % 12 + 1))
    settings.setdefault("start_day", "26")
    settings.setdefault("end_day", "25")
    try:
        ps, pe, pd = _settings_period(settings, date.today().year)
        preview_label = _period_label(ps, pe)
        preview_days = len(pd)
    except Exception:
        preview_label = ""
        preview_days = 0
    return render_template(
        "hr/attendance_settings.html", settings=settings, preview_label=preview_label,
        preview_days=preview_days, page_title="إعدادات سجلات الحضور والانصراف")


@hr_bp.route("/attendance/settings", methods=["POST"])
@login_required
def attendance_settings_save():
    session = get_web_session()
    from datetime import datetime as dt_now
    import uuid
    # الفترة من إعدادات (شهر+يوم البداية → شهر+نهاية)
    try:
        sm = min(max(int(request.form.get("start_month", date.today().month)), 1), 12)
        em = min(max(int(request.form.get("end_month", date.today().month % 12 + 1)), 1), 12)
        sd = min(max(int(request.form.get("start_day", "26")), 1), 31)
        ed = min(max(int(request.form.get("end_day", "25")), 1), 31)
    except (TypeError, ValueError):
        flash("قيم الشهر/اليوم غير صحيحة", "danger")
        return redirect(url_for("hr.attendance_settings"))
    probe = {"start_month": str(sm), "end_month": str(em),
             "start_day": str(sd), "end_day": str(ed)}
    try:
        ps, pe, pd = _settings_period(probe, date.today().year)
    except ValueError:
        flash("تاريخ غير صالح — تأكد من الشهر/اليوم المختارين", "danger")
        return redirect(url_for("hr.attendance_settings"))
    if len(pd) > 62:
        flash("الفترة المختارة أكبر من 62 يوماً — عدّل البداية والنهاية قبل الحفظ", "danger")
        return redirect(url_for("hr.attendance_settings"))
    updates = {
        'start_month': str(sm),
        'end_month': str(em),
        'start_day': str(sd),
        'end_day': str(ed),
        'enable_employees': 'true' if request.form.get('enable_employees') else 'false',
        'enable_drivers_reserve': 'true' if request.form.get('enable_drivers_reserve') else 'false',
        'enable_drivers_seasonal': 'true' if request.form.get('enable_drivers_seasonal') else 'false',
        'enable_national_transport': 'true' if request.form.get('enable_national_transport') else 'false',
        'enable_drivers_public': 'true' if request.form.get('enable_drivers_public') else 'false',
        'default_attendance': request.form.get('default_attendance', 'present'),
        'total_days': '30',
        'leave_annual': request.form.get('leave_annual', '30'),
        'leave_sick': request.form.get('leave_sick', '15'),
        'leave_emergency': request.form.get('leave_emergency', '7'),
        'leave_unpaid': request.form.get('leave_unpaid', '30'),
        'leave_hajj': request.form.get('leave_hajj', '15'),
        'leave_marriage': request.form.get('leave_marriage', '5'),
        'leave_bereavement': request.form.get('leave_bereavement', '5'),
        'leave_maternity': request.form.get('leave_maternity', '60'),
    }
    # upsert: مفاتيح الفترة الجديدة قد لا tồnج بعد
    for k, v in updates.items():
        session.execute(
            text("INSERT INTO attendance_settings (id, setting_key, setting_value, updated_at) "
                 "VALUES (:i, :k, :v, :u) "
                 "ON CONFLICT(setting_key) DO UPDATE SET setting_value = :v, updated_at = :u"),
            {'i': str(uuid.uuid4()), 'k': k, 'v': v, 'u': dt_now.utcnow()}
        )
    session.commit()
    flash("تم حفظ الإعدادات بنجاح — فترة الكشف: %s" % _period_label(ps, pe), "success")
    return redirect(url_for("hr.attendance_settings"))


# ============================================================
# LEAVE MANAGEMENT
# ============================================================

@hr_bp.route("/leave")
@login_required
def leave_list():
    session = get_web_session()
    tab = request.args.get("tab", "all").strip()

    q = session.query(LeaveRequest).join(Employee, LeaveRequest.employee_id == Employee.id)
    if tab and tab != "all":
        q = q.filter(LeaveRequest.status == tab)

    leaves = q.order_by(LeaveRequest.created_at.desc()).all()

    return render_template("hr/leave_list.html", leaves=leaves, tab=tab)


@hr_bp.route("/leave/request", methods=["GET", "POST"])
@login_required
def leave_request_form():
    session = get_web_session()
    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()
    leave_types = session.query(LeaveType).filter(
        LeaveType.is_active == True
    ).order_by(LeaveType.sort_order).all()

    current_year = date.today().year
    leave_balances_all = {}
    for emp in employees:
        balances = session.query(LeaveBalance).filter(
            LeaveBalance.employee_id == emp.id,
            LeaveBalance.year == current_year,
        ).all()
        existing_lt_ids = {b.leave_type_id for b in balances}
        for lt in leave_types:
            if lt.id not in existing_lt_ids and lt.default_days and lt.default_days > 0:
                new_balance = LeaveBalance(
                    employee_id=emp.id,
                    leave_type_id=lt.id,
                    year=current_year,
                    entitled_days=lt.default_days,
                    used_days=0,
                    carried_over=0,
                    adjusted=0,
                )
                session.add(new_balance)
                balances = list(balances) + [new_balance]
        emp_data = {}
        for b in balances:
            lt = b.leave_type
            emp_data[lt.name_ar if lt else ""] = {
                "total": b.entitled_days + b.carried_over + b.adjusted,
                "used": b.used_days,
                "remaining": b.remaining_days,
            }
        leave_balances_all[emp.id] = emp_data
    session.commit()

    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        leave_type_id = request.form.get("leave_type_id", "").strip()
        start_date_str = request.form.get("start_date", "").strip()
        end_date_str = request.form.get("end_date", "").strip()
        reason = request.form.get("reason", "").strip()
        notes = request.form.get("notes", "").strip()

        if not employee_id or not leave_type_id or not start_date_str or not end_date_str:
            flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
            return render_template(
                "hr/leave_request_form.html",
                employees=employees,
                leave_types=leave_types,
                leave_balances_all=leave_balances_all,
            )

        start_date = date.fromisoformat(start_date_str)
        end_date = date.fromisoformat(end_date_str)
        total_days = (end_date - start_date).days + 1

        employee = session.query(Employee).filter(Employee.id == employee_id).first()
        leave_type = session.query(LeaveType).filter(LeaveType.id == leave_type_id).first()

        balances_data = session.query(LeaveBalance).filter(
            LeaveBalance.employee_id == employee_id,
            LeaveBalance.year == current_year,
        ).all()
        balances = []
        for b in balances_data:
            lt = b.leave_type
            balances.append({
                "name": lt.name_ar if lt else "",
                "entitled": b.entitled_days + b.carried_over + b.adjusted,
                "used": b.used_days,
                "remaining": b.remaining_days,
                "is_selected": lt.id == leave_type_id if lt else False,
                "after": b.remaining_days - total_days if lt and lt.id == leave_type_id else b.remaining_days,
            })

        return render_template(
            "hr/leave_preview.html",
            employee=employee,
            leave_type=leave_type,
            start_date=start_date,
            end_date=end_date,
            total_days=total_days,
            reason=reason,
            notes=notes,
            balances=balances,
        )

    return render_template(
        "hr/leave_request_form.html",
        employees=employees,
        leave_types=leave_types,
        leave_balances_all=leave_balances_all,
    )


@hr_bp.route("/leave/request/confirm", methods=["POST"])
@login_required
def leave_request_confirm():
    session = get_web_session()
    employee_id = request.form.get("employee_id", "").strip()
    leave_type_id = request.form.get("leave_type_id", "").strip()
    start_date_str = request.form.get("start_date", "").strip()
    end_date_str = request.form.get("end_date", "").strip()

    if not employee_id or not leave_type_id or not start_date_str or not end_date_str:
        flash("بيانات غير مكتملة", "danger")
        return redirect(url_for("hr.leave_request_form"))

    start_date = date.fromisoformat(start_date_str)
    end_date = date.fromisoformat(end_date_str)
    total_days = (end_date - start_date).days + 1

    leave_request = LeaveRequest(
        employee_id=employee_id,
        leave_type_id=leave_type_id,
        start_date=start_date,
        end_date=end_date,
        total_days=total_days,
        reason=request.form.get("reason", "").strip() or None,
        notes=request.form.get("notes", "").strip() or None,
        status="pending",
        created_by=current_user.id,
    )
    session.add(leave_request)
    session.commit()
    flash("تم إرسال طلب الإجازة بنجاح — في انتظار موافقة المدير التنفيذي", "success")
    return redirect(url_for("hr.leave_list"))


@hr_bp.route("/leave/<id>")
@login_required
def leave_detail(id):
    session = get_web_session()
    leave = session.query(LeaveRequest).filter(LeaveRequest.id == id).first()
    if not leave:
        flash("طلب الإجازة غير موجود", "danger")
        return redirect(url_for("hr.leave_list"))

    balances_data = session.query(LeaveBalance).filter(
        LeaveBalance.employee_id == leave.employee_id,
        LeaveBalance.year == leave.start_date.year,
    ).all()
    balances = []
    for b in balances_data:
        lt = b.leave_type
        balances.append({
            "name": lt.name_ar if lt else "",
            "entitled": b.entitled_days + b.carried_over + b.adjusted,
            "used": b.used_days,
            "remaining": b.remaining_days,
            "is_leave_type": lt.id == leave.leave_type_id if lt else False,
        })

    return render_template("hr/leave_detail.html", leave=leave, balances=balances)


@hr_bp.route("/leave/<id>/approve", methods=["POST"])
@login_required
def leave_approve(id):
    session = get_web_session()
    leave_request = session.query(LeaveRequest).filter(LeaveRequest.id == id).first()
    if not leave_request:
        flash("طلب الإجازة غير موجود", "danger")
        return redirect(url_for("hr.leave_list"))

    if leave_request.status == "pending":
        if not _is_administrative_user(current_user):
            flash("الموافقة الأولية على الإجازات متاحة للشؤون الإدارية فقط", "danger")
            return redirect(url_for("hr.leave_detail", id=id))
        leave_request.status = "pending_executive"
        leave_request.hr_approved = True
        leave_request.hr_notes = request.form.get("hr_notes", "").strip() or None
        leave_request.hr_approved_at = datetime.utcnow()

        employee = session.query(Employee).filter(Employee.id == leave_request.employee_id).first()
        leave_type = session.query(LeaveType).filter(LeaveType.id == leave_request.leave_type_id).first()
        emp_name = employee.full_name_ar if employee else "موظف"
        lt_name = leave_type.name_ar if leave_type else ""
        notify_users = session.query(User).filter(
            User.is_deleted == False
        ).all()
        for u in notify_users:
            session.add(Notification(
                user_id=u.id,
                title="طلب إجازة بانتظار الاعتماد",
                message=f"طلب إجازة {lt_name} للموظف {emp_name} — من {leave_request.start_date} إلى {leave_request.end_date} ({leave_request.total_days} يوم)",
                notification_type="leave_pending_executive",
                reference_id=leave_request.id,
                reference_type="LeaveRequest",
            ))

        session.commit()
        flash("تمت موافقة قسم الشؤون الادارية — في انتظار موافقة المدير التنفيذي", "success")
    elif leave_request.status == "pending_executive":
        from src.web.app import user_is_admin
        if not user_is_admin(current_user):
            flash("الاعتماد النهائي للإجازات متاح للمدير التنفيذي فقط", "danger")
            return redirect(url_for("hr.leave_detail", id=id))
        leave_request.status = "approved"
        leave_request.final_approved_by = current_user.id
        leave_request.final_approved_at = datetime.utcnow()

        leave_type = session.query(LeaveType).filter(LeaveType.id == leave_request.leave_type_id).first()
        leave_status_map = {
            "سنوية": "annual_leave", "sick": "sick_leave", "مرضية": "sick_leave",
            "طارئة": "emergency_leave", "خاصة": "special_leave", "أمومة": "maternity_leave",
            "بدون راتب": "unpaid_leave", "حج": "hajj_leave", "زواج": "marriage_leave",
            "وفاة": "bereavement_leave",
        }
        att_status = "annual_leave"
        if leave_type:
            for key, val in leave_status_map.items():
                if key in (leave_type.name_ar or ""):
                    att_status = val
                    break

        from datetime import timedelta
        current_day = leave_request.start_date
        while current_day <= leave_request.end_date:
            existing = session.query(AttendanceRecord).filter(
                AttendanceRecord.employee_id == leave_request.employee_id,
                AttendanceRecord.record_date == current_day,
            ).first()
            if existing:
                existing.status = att_status
                existing.notes = f"إجازة معتمدة - {leave_request.id}"
            else:
                session.add(AttendanceRecord(
                    employee_id=leave_request.employee_id,
                    record_date=current_day,
                    status=att_status,
                    notes=f"إجازة معتمدة - {leave_request.id}",
                    entered_by=current_user.id,
                    is_manual_entry=True,
                ))
            current_day += timedelta(days=1)

        balance = session.query(LeaveBalance).filter(
            LeaveBalance.employee_id == leave_request.employee_id,
            LeaveBalance.leave_type_id == leave_request.leave_type_id,
            LeaveBalance.year == leave_request.start_date.year,
        ).first()
        if balance:
            balance.used_days += leave_request.total_days

        session.commit()
        flash("تم اعتماد طلب الإجازة نهائياً وإضافته لسجل الحضور", "success")
    else:
        flash("لا يمكن الموافقة على هذا الطلب", "warning")

    return redirect(url_for("hr.leave_list"))


@hr_bp.route("/leave/<id>/reject", methods=["POST"])
@login_required
def leave_reject(id):
    session = get_web_session()
    leave_request = session.query(LeaveRequest).filter(LeaveRequest.id == id).first()
    if not leave_request:
        flash("طلب الإجازة غير موجود", "danger")
        return redirect(url_for("hr.leave_list"))

    old_status = leave_request.status
    rejection_reason = request.form.get("rejection_reason", "").strip() or None

    leave_request.status = "rejected"
    leave_request.rejection_reason = rejection_reason
    leave_request.rejected_by = current_user.id
    leave_request.rejected_at = datetime.utcnow()

    if old_status == "pending":
        leave_request.hr_approved = False
        leave_request.hr_approved_at = datetime.utcnow()

    if old_status == "approved":
        balance = session.query(LeaveBalance).filter(
            LeaveBalance.employee_id == leave_request.employee_id,
            LeaveBalance.leave_type_id == leave_request.leave_type_id,
            LeaveBalance.year == leave_request.start_date.year,
        ).first()
        if balance and balance.used_days >= leave_request.total_days:
            balance.used_days -= leave_request.total_days

    session.commit()
    flash("تم رفض طلب الإجازة" + (" — تم إرجاع الأيام للرصيد" if old_status == "approved" else ""), "warning")
    return redirect(url_for("hr.leave_list"))


@hr_bp.route("/leave/<id>/cancel", methods=["POST"])
@login_required
def leave_cancel(id):
    session = get_web_session()
    leave_request = session.query(LeaveRequest).filter(LeaveRequest.id == id).first()
    if not leave_request:
        flash("طلب الإجازة غير موجود", "danger")
        return redirect(url_for("hr.leave_list"))

    if leave_request.status not in ("pending", "pending_executive"):
        flash("لا يمكن إلغاء هذا الطلب", "warning")
        return redirect(url_for("hr.leave_list"))

    leave_request.status = "cancelled"
    session.commit()
    flash("تم إلغاء طلب الإجازة", "warning")
    return redirect(url_for("hr.leave_list"))


@hr_bp.route("/leave/balances")
@login_required
def leave_balances():
    session = get_web_session()
    year = int(request.args.get("year", date.today().year))
    employee_id = request.args.get("employee_id", "").strip()

    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()

    leave_types = session.query(LeaveType).filter(
        LeaveType.is_active == True
    ).all()

    q = session.query(LeaveBalance).filter(LeaveBalance.year == year)
    if employee_id:
        q = q.filter(LeaveBalance.employee_id == employee_id)

    balances = q.all()

    return render_template(
        "hr/leave_balances.html",
        employees=employees,
        leave_types=leave_types,
        balances=balances,
        year=year,
        employee_id=employee_id,
    )


# ============================================================
# DISCIPLINARY ACTIONS
# ============================================================

@hr_bp.route("/disciplinary")
@login_required
def disciplinary_list():
    session = get_web_session()
    actions = session.query(DisciplinaryAction).join(
        Employee, DisciplinaryAction.employee_id == Employee.id
    ).order_by(DisciplinaryAction.created_at.desc()).all()
    driver_actions = session.query(DriverDisciplinaryAction).join(
        Driver, DriverDisciplinaryAction.driver_id == Driver.id
    ).order_by(DriverDisciplinaryAction.created_at.desc()).all()
    records = [(action.created_at, action, "employee") for action in actions]
    records.extend((action.created_at, action, "driver") for action in driver_actions)
    records.sort(key=lambda item: item[0] or datetime.min, reverse=True)
    return render_template("hr/disciplinary_list.html", records=records)


@hr_bp.route("/disciplinary/add", methods=["GET", "POST"])
@login_required
def disciplinary_add():
    session = get_web_session()
    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()
    drivers = session.query(Driver).filter(
        Driver.is_deleted == False, Driver.status == "active"
    ).order_by(Driver.full_name_ar).all()
    disciplinary_types = session.query(DisciplinaryType).filter(
        DisciplinaryType.is_active == True
    ).all()

    if request.method == "POST":
        target_type = request.form.get("target_type", "employee").strip()
        employee_id = request.form.get("employee_id", "").strip()
        driver_id = request.form.get("driver_id", "").strip()
        disciplinary_type_id = request.form.get("disciplinary_type_id", "").strip()
        decision_number = request.form.get("decision_number", "").strip()
        violation_date_str = request.form.get("violation_date", "").strip()
        violation_description = request.form.get("violation_description", "").strip()
        decision = request.form.get("decision", "").strip()
        effective_date_str = request.form.get("effective_date", "").strip()

        target_id = employee_id if target_type == "employee" else driver_id
        if target_type not in ("employee", "driver") or not all([target_id, disciplinary_type_id, decision_number, violation_date_str, violation_description, decision, effective_date_str]):
            flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
            return render_template(
                "hr/disciplinary_form.html",
                employees=employees,
                drivers=drivers,
                disciplinary_types=disciplinary_types,
            )

        action_class = DisciplinaryAction if target_type == "employee" else DriverDisciplinaryAction
        action_kwargs = dict(
            disciplinary_type_id=disciplinary_type_id,
            decision_number=decision_number,
            violation_date=date.fromisoformat(violation_date_str),
            violation_description=violation_description,
            decision=decision,
            effective_date=date.fromisoformat(effective_date_str),
            article_reference=request.form.get("article_reference", "").strip() or None,
            investigation_notes=request.form.get("investigation_notes", "").strip() or None,
            deduction_days=int(request.form.get("deduction_days") or 0) or None,
            deduction_amount=_parse_float(request.form.get("deduction_amount")),
            issued_by=request.form.get("issued_by", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            created_by=current_user.id,
        )
        action_kwargs["employee_id" if target_type == "employee" else "driver_id"] = target_id
        action = action_class(**action_kwargs)
        session.add(action)
        session.commit()
        flash("تم إضافة الإجراء التأديبي بنجاح", "success")
        return redirect(url_for("hr.disciplinary_list"))

    return render_template(
        "hr/disciplinary_form.html",
        employees=employees,
        drivers=drivers,
        disciplinary_types=disciplinary_types,
    )


# ============================================================
# CONTRACTS
# ============================================================

@hr_bp.route("/contracts")
@login_required
def contracts_list():
    session = get_web_session()
    contract_type_filter = request.args.get("contract_type", "").strip()
    search = request.args.get("search", "").strip()
    employee_contract_type_labels = {
        "permanent": "دائم", "temporary": "مؤقت", "part_time": "دوام جزئي",
        "probation": "تحت التجربة", "renewed": "مجدد",
    }
    status_labels = {
        "active": "ساري", "inactive": "متوقف", "expired": "منتهي",
        "terminated": "منتهٍ", "renewed": "مجدد", "draft": "مسودة",
        "pending_executive": "بانتظار الاعتماد", "approved": "معتمد",
        "printed": "تم الإصدار", "signed": "موقّع", "rejected": "مرفوض",
    }
    
    results = []
    
    # Employee contracts
    if contract_type_filter != "driver":
        emp_q = session.query(Contract).join(Employee, Contract.employee_id == Employee.id)
        emp_contracts = emp_q.order_by(Contract.created_at.desc()).all()
        
        for c in emp_contracts:
            name = c.employee.full_name_ar if c.employee else ""
            num = c.employee.employee_number if c.employee else ""
            if search and search not in name and search not in (c.contract_number or "") and search not in num:
                continue
            results.append({
                "id": c.id,
                "contract_number": c.contract_number or "",
                "person_name": name,
                "person_number": num,
                "contract_type": c.contract_type or "",
                "contract_type_label": employee_contract_type_labels.get(c.contract_type, c.contract_type or "غير محدد"),
                "start_date": c.start_date,
                "end_date": c.end_date,
                "status": c.status or "",
                "status_label": status_labels.get(c.status, c.status or "غير محدد"),
                "type_label": "موظف",
                "print_url": url_for("hr.contract_print", contract_id=c.id),
                "detail_url": url_for("hr.contracts_edit", id=c.id),
                "edit_url": url_for("hr.contracts_edit", id=c.id),
                "delete_url": url_for("hr.contract_delete", id=c.id),
            })
    
    # Driver contracts
    if contract_type_filter != "employee":
        from src.core.models.hr_models import DriverContract
        from src.core.models.base_models import Driver
        drv_q = session.query(DriverContract).join(Driver, DriverContract.driver_id == Driver.id)
        drv_contracts = drv_q.order_by(DriverContract.created_at.desc()).all()
        
        for c in drv_contracts:
            name = c.driver.full_name_ar if c.driver else ""
            num = c.driver.driver_number if c.driver else ""
            if search and search not in name and search not in (c.contract_number or "") and search not in num:
                continue
            type_map = {"reserve": "احتياط", "seasonal": "موسمي", "public_transport": "ركوبة عامة", "rent_to_own": "ايجار لغرض التمليك"}
            results.append({
                "id": c.id,
                "contract_number": c.contract_number or "",
                "person_name": name,
                "person_number": num,
                "contract_type": type_map.get(c.contract_type, c.contract_type or ""),
                "contract_type_label": type_map.get(c.contract_type, c.contract_type or "غير محدد"),
                "start_date": c.start_date,
                "end_date": c.end_date,
                "status": c.status or "",
                "status_label": status_labels.get(c.status, c.status or "غير محدد"),
                "type_label": "سائق",
                "print_url": url_for("hr.driver_contract_print", contract_id=c.id),
                "detail_url": url_for("hr.driver_contracts_edit", id=c.id),
                "edit_url": url_for("hr.driver_contracts_edit", id=c.id),
                "delete_url": url_for("hr.driver_contract_delete", contract_id=c.id),
            })
    
    results.sort(key=lambda x: x["start_date"] or "", reverse=True)
    
    return render_template(
        "hr/contracts_list.html", contracts=results, search=search,
        contract_type_filter=contract_type_filter,
        can_delete_contracts=_is_administrative_user(current_user),
    )


@hr_bp.route("/contracts/add", methods=["GET", "POST"])
@login_required
def contracts_add():
    session = get_web_session()
    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()

    selected_employee_id = request.args.get("employee_id", "").strip()

    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        contract_number = request.form.get("contract_number", "").strip()
        contract_type = request.form.get("contract_type", "").strip()
        start_date_str = request.form.get("start_date", "").strip()

        if not all([employee_id, contract_number, contract_type, start_date_str]):
            flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
            return render_template("hr/contract_form.html", employees=employees, contract=None)

        contract = Contract(
            employee_id=employee_id,
            contract_number=contract_number,
            contract_type=contract_type,
            start_date=date.fromisoformat(start_date_str),
            end_date=_parse_date(request.form.get("end_date")),
            probation_period_months=int(request.form.get("probation_period_months") or 0) or None,
            salary=_parse_float(request.form.get("salary")),
            allowances=_parse_float(request.form.get("allowances")),
            benefits=request.form.get("benefits", "").strip() or None,
            terms_and_conditions=request.form.get("terms_and_conditions", "").strip() or None,
            status=request.form.get("status", "active"),
            approved_by=request.form.get("approved_by", "").strip() or None,
            approval_date=_parse_date(request.form.get("approval_date")),
            notes=request.form.get("notes", "").strip() or None,
            created_by=current_user.id,
        )
        session.add(contract)
        session.commit()
        flash("تم إضافة العقد بنجاح", "success")
        return redirect(url_for("hr.contracts_list"))

    return render_template(
        "hr/contract_form.html",
        employees=employees,
        contract=None,
        selected_employee_id=selected_employee_id,
    )


# ============================================================
# SHIFTS
# ============================================================

@hr_bp.route("/shifts")
@login_required
def shifts_list():
    session = get_web_session()
    shifts = session.query(WorkShift).order_by(WorkShift.created_at.desc()).all()
    assignments = session.query(ShiftAssignment).join(
        Employee, ShiftAssignment.employee_id == Employee.id
    ).join(WorkShift, ShiftAssignment.shift_id == WorkShift.id).filter(
        ShiftAssignment.is_active == True
    ).all()

    return render_template("hr/shifts.html", shifts=shifts, assignments=assignments)


@hr_bp.route("/shifts/assign", methods=["GET", "POST"])
@login_required
def shifts_assign():
    session = get_web_session()
    employees = session.query(Employee).filter(
        Employee.is_deleted == False, Employee.status == "active"
    ).order_by(Employee.full_name_ar).all()
    shifts = session.query(WorkShift).filter(
        WorkShift.is_active == True
    ).all()

    if request.method == "POST":
        employee_id = request.form.get("employee_id", "").strip()
        shift_id = request.form.get("shift_id", "").strip()
        effective_from_str = request.form.get("effective_from", "").strip()

        if not all([employee_id, shift_id, effective_from_str]):
            flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
            return render_template(
                "hr/shift_assign.html",
                employees=employees,
                shifts=shifts,
            )

        assignment = ShiftAssignment(
            employee_id=employee_id,
            shift_id=shift_id,
            effective_from=date.fromisoformat(effective_from_str),
            effective_to=_parse_date(request.form.get("effective_to")),
            day_of_week=request.form.get("day_of_week", "").strip() or None,
            is_active=True,
        )
        session.add(assignment)
        session.commit()
        flash("تم تعيين الوردية بنجاح", "success")
        return redirect(url_for("hr.shifts_list"))

    return render_template(
        "hr/shift_assign.html",
        employees=employees,
        shifts=shifts,
    )


# ============================================================
# HR RULES SETTINGS
# ============================================================

@hr_bp.route("/rules")
@login_required
def rules_list():
    session = get_web_session()
    rules = session.query(HRRule).order_by(
        HRRule.category, HRRule.rule_key
    ).all()

    categories = {}
    for rule in rules:
        if rule.category not in categories:
            categories[rule.category] = []
        categories[rule.category].append(rule)

    return render_template("hr/hr_rules.html", categories=categories)


@hr_bp.route("/rules/save", methods=["POST"])
@login_required
def rules_save():
    session = get_web_session()
    rule_keys = request.form.getlist("rule_key")
    rule_values = request.form.getlist("rule_value")
    rule_ids = request.form.getlist("rule_id")

    for i, rule_key in enumerate(rule_keys):
        if not rule_key.strip():
            continue

        rule_value = rule_values[i] if i < len(rule_values) else ""
        rule_id = rule_ids[i] if i < len(rule_ids) else ""

        if rule_id:
            rule = session.query(HRRule).filter(HRRule.id == rule_id).first()
            if rule:
                rule.rule_value = rule_value.strip()
        else:
            category = request.form.get(f"category_{rule_key}", "").strip() or "general"
            existing = session.query(HRRule).filter(
                HRRule.category == category, HRRule.rule_key == rule_key.strip()
            ).first()
            if existing:
                existing.rule_value = rule_value.strip()
            else:
                new_rule = HRRule(
                    category=category,
                    rule_key=rule_key.strip(),
                    rule_value=rule_value.strip(),
                    rule_value_type=request.form.get(f"type_{rule_key}", "string").strip(),
                    description_ar=request.form.get(f"desc_{rule_key}", "").strip() or None,
                    is_active=True,
                )
                session.add(new_rule)

    session.commit()
    flash("تم حفظ القواعد بنجاح", "success")
    return redirect(url_for("hr.rules_list"))


# ============================================================
# DOCUMENT MANAGEMENT
# ============================================================

@hr_bp.route("/document/<id>/download")
@login_required
def document_download(id):
    session = get_web_session()
    doc = session.query(EmployeeDocumentRecord).filter(EmployeeDocumentRecord.id == id).first()
    if not doc:
        flash("المستند غير موجود", "danger")
        return redirect(url_for("hr.hr_employee_list"))
    flash(f"تحميل المستند: {doc.title}", "info")
    return redirect(url_for("hr.employee_documents", id=doc.employee_id))


@hr_bp.route("/documents/categories/save", methods=["POST"])
@login_required
def document_category_save():
    session = get_web_session()
    cat_id = request.form.get("id", "").strip()
    name_ar = request.form.get("name_ar", "").strip()
    code = request.form.get("code", "").strip()
    if not name_ar or not code:
        flash("الاسم والكود مطلوبان", "danger")
        return redirect(url_for("hr.document_categories"))

    if cat_id:
        cat = session.query(DocumentCategory).filter(DocumentCategory.id == cat_id).first()
        if cat:
            cat.name_ar = name_ar
            cat.code = code
            cat.name_en = request.form.get("name_en", "").strip() or None
            cat.sort_order = int(request.form.get("sort_order", 0))
    else:
        existing = session.query(DocumentCategory).filter(DocumentCategory.code == code).first()
        if existing:
            flash("كود التصنيف موجود مسبقاً", "danger")
            return redirect(url_for("hr.document_categories"))
        cat = DocumentCategory(
            name_ar=name_ar,
            name_en=request.form.get("name_en", "").strip() or None,
            code=code,
            sort_order=int(request.form.get("sort_order", 0)),
            is_active=True,
        )
        session.add(cat)

    session.commit()
    flash("تم حفظ التصنيف بنجاح", "success")
    return redirect(url_for("hr.document_categories"))


@hr_bp.route("/documents/categories/<id>/delete", methods=["POST"])
@login_required
def document_category_delete(id):
    session = get_web_session()
    cat = session.query(DocumentCategory).filter(DocumentCategory.id == id).first()
    if cat:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "document_category", cat.id, item_number=cat.name, item_title=cat.name)
        session.delete(cat)
        session.commit()
        flash("تم حذف التصنيف بنجاح", "success")
    return redirect(url_for("hr.document_categories"))


# ============================================================
# CONTRACT DETAIL / DELETE
# ============================================================

@hr_bp.route("/contract/<id>")
@login_required
def contract_detail(id):
    session = get_web_session()
    contract = session.query(Contract).filter(Contract.id == id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("hr.contracts_list"))
    employee = session.query(Employee).filter(Employee.id == contract.employee_id).first()
    return render_template("hr/contracts_list.html", contracts=[contract])


@hr_bp.route("/contract/<id>/delete", methods=["POST"])
@login_required
def contract_delete(id):
    if not _is_administrative_user(current_user):
        flash("حذف العقود متاح للشؤون الإدارية ومدير النظام فقط", "danger")
        return redirect(url_for("hr.contracts_list"))
    session = get_web_session()
    contract = session.query(Contract).filter(Contract.id == id).first()
    if contract:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "hr_contract", contract.id, item_number=contract.contract_number or str(id), item_title=contract.employee.full_name_ar if contract.employee else str(id))
        session.delete(contract)
        session.commit()
        flash("تم حذف العقد بنجاح", "success")
    return redirect(url_for("hr.contracts_list"))


@hr_bp.route("/contract/<contract_id>/print")
@login_required
def contract_print(contract_id):
    session = get_web_session()
    contract = session.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("hr.contracts_list"))
    employee = contract.employee
    from datetime import datetime
    now_date = datetime.now().strftime('%d/%m/%Y')
    return render_template("hr/contract_print.html", contract=contract, employee=employee, now_date=now_date)


# ============================================================
# DRIVER CONTRACTS (عقود السائقين)
# ============================================================

from src.core.models.hr_models import DriverContract, DriverContractTerm, DriverContractAttachment


def _is_administrative_user(user):
    from src.web.app import user_is_admin
    if user_is_admin(user):
        return True
    department = getattr(user, "department", None)
    code = (getattr(department, "code", "") or "").upper()
    name = f"{getattr(department, 'name_ar', '') or ''} {getattr(department, 'name_en', '') or ''}"
    return code == "ADM" or "الشؤون الادارية" in name or "administrative" in name.lower()


def _driver_contract_terms_snapshot(session):
    terms = session.query(DriverContractTerm).filter(
        DriverContractTerm.is_active == True
    ).order_by(DriverContractTerm.sort_order.asc(), DriverContractTerm.created_at.asc()).all()
    return json.dumps([
        {"number": index, "title": term.title, "body": term.body}
        for index, term in enumerate(terms, 1)
    ], ensure_ascii=False)


DEFAULT_DRIVER_CONTRACT_TERMS = [
    ("توفير الحافلة والسائق", "يلتزم الطرف الأول بتوفير حافلة مناسبة وسائق مؤهل ومرخص، وفق البيانات المسجلة في عقد السائق وخطة العمل المعتمدة."),
    ("أداء العمل", "يلتزم السائق بأداء العمل المكلف به بدقة وأمانة، والالتزام بمواعيد وخطوط السير والتعليمات المعتمدة من الشركة."),
    ("الإخطار بالأعطال", "يلتزم الطرف الأول بإخطار الطرف الثاني بأي تغيير أو عطل يؤثر في وسيلة النقل، وفي حال تعطل وسيلة النقل يتم توفير بديل مناسب فورًا."),
    ("الصيانة والسلامة", "يلتزم الطرف الأول بالمحافظة على صلاحية المركبة وإجراء الصيانة اللازمة، كما يلتزم السائق بقواعد السلامة والمرور والمحافظة على المركبة."),
    ("المقابل المالي", "اتفق الطرفان على أن تكون القيمة المالية الشهرية وفق الراتب والبدلات المسجلة في بيانات العقد، وتدفع في الموعد المتفق عليه."),
    ("خط السير", "يلتزم الطرف الثاني بالعمل وفق خط السير المحدد من الطرف الأول أو من ينوب عنه، ولا يجوز تغيير خط السير إلا بموافقة كتابية مسبقة."),
    ("التعليمات", "يلتزم الطرف الثاني بكافة التعليمات الصادرة عن الطرف الأول والخاصة بتنظيم العمل ونقل الركاب، والمتفق عليها مسبقًا لكل مهمة."),
    ("المراسلات", "تكون المراسلات والإخطارات المتعلقة بهذا العقد كتابية، وتوجه إلى البيانات المسجلة في المنظومة أو إلى العنوان المعتمد لكل طرف."),
    ("القانون والاختصاص", "يخضع هذا العقد فيما يتعلق بتطبيقه وتفسيره لأحكام القوانين واللوائح النافذة في ليبيا."),
    ("النسخ والتوقيع", "حرر هذا العقد من نسختين أصليتين، تسلم كل طرف نسخة للعمل بموجبها، ولا يكون أي تعديل نافذًا إلا بموجب ملحق مكتوب ومعتمد."),
]

@hr_bp.route("/driver-contracts")
@login_required
def driver_contracts_list():
    session = get_web_session()
    from src.core.models.base_models import Driver
    contracts = session.query(DriverContract).join(
        Driver, DriverContract.driver_id == Driver.id
    ).order_by(DriverContract.created_at.desc()).all()
    return render_template(
        "hr/driver_contracts_list.html",
        contracts=contracts,
        can_delete_driver_contracts=_is_administrative_user(current_user),
    )


@hr_bp.route("/driver-contracts/<contract_id>/delete", methods=["POST"])
@login_required
def driver_contract_delete(contract_id):
    if not _is_administrative_user(current_user):
        flash("حذف عقود السائقين متاح لمدير الشؤون الإدارية فقط", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
    else:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(
            session, "hr_driver_contract", contract.id,
            item_number=contract.contract_number or str(contract.id),
            item_title=contract.driver.full_name_ar if contract.driver else str(contract.id),
        )
        session.delete(contract)
        session.commit()
        flash(f"تم حذف العقد {contract.contract_number or ''} بنجاح", "success")
    return redirect(url_for("hr.driver_contracts_list"))


@hr_bp.route("/driver-contract-terms", methods=["GET", "POST"])
@login_required
def driver_contract_terms():
    session = get_web_session()
    if not _is_administrative_user(current_user):
        flash("هذه الصفحة مخصصة لموظفي الشؤون الإدارية", "danger")
        return redirect(url_for("hr.hr_dashboard"))
    if request.method == "GET" and session.query(DriverContractTerm).count() == 0:
        for index, (title, body) in enumerate(DEFAULT_DRIVER_CONTRACT_TERMS, 1):
            session.add(DriverContractTerm(title=title, body=body, sort_order=index, is_active=True, created_by=current_user.id))
        session.commit()
    if request.method == "POST":
        term_id = request.form.get("term_id", "").strip()
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        if not title or not body:
            flash("عنوان البند ونصه مطلوبان", "danger")
        else:
            try:
                sort_order = int(request.form.get("sort_order") or 1)
            except ValueError:
                sort_order = 1
            term = session.query(DriverContractTerm).filter(DriverContractTerm.id == term_id).first() if term_id else None
            if term is None:
                term = DriverContractTerm(created_by=current_user.id)
                session.add(term)
            term.title, term.body, term.sort_order = title, body, sort_order
            term.is_active = request.form.get("is_active") == "1"
            session.commit()
            flash("تم حفظ بند العقد", "success")
            return redirect(url_for("hr.driver_contract_terms"))
    terms = session.query(DriverContractTerm).order_by(DriverContractTerm.sort_order.asc(), DriverContractTerm.created_at.asc()).all()
    edit_id = request.args.get("edit", "")
    edit_term = session.query(DriverContractTerm).filter(DriverContractTerm.id == edit_id).first() if edit_id else None
    return render_template("hr/driver_contract_terms.html", terms=terms, edit_term=edit_term)


@hr_bp.route("/driver-contract-terms/preview")
@login_required
def driver_contract_terms_preview():
    if not _is_administrative_user(current_user):
        flash("هذه الصفحة مخصصة لموظفي الشؤون الإدارية", "danger")
        return redirect(url_for("hr.hr_dashboard"))
    session = get_web_session()
    terms = session.query(DriverContractTerm).filter(
        DriverContractTerm.is_active == True
    ).order_by(DriverContractTerm.sort_order.asc(), DriverContractTerm.created_at.asc()).all()
    return render_template("hr/driver_contract_terms_preview.html", terms=terms)


@hr_bp.route("/driver-contract-terms/<term_id>/toggle", methods=["POST"])
@login_required
def driver_contract_term_toggle(term_id):
    if not _is_administrative_user(current_user):
        flash("لا تملك صلاحية تعديل بنود العقود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    session = get_web_session()
    term = session.query(DriverContractTerm).filter(DriverContractTerm.id == term_id).first()
    if term:
        term.is_active = not term.is_active
        session.commit()
    return redirect(url_for("hr.driver_contract_terms"))


@hr_bp.route("/driver-contract-terms/<term_id>/delete", methods=["POST"])
@login_required
def driver_contract_term_delete(term_id):
    if not _is_administrative_user(current_user):
        flash("لا تملك صلاحية حذف بنود العقود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    session = get_web_session()
    term = session.query(DriverContractTerm).filter(DriverContractTerm.id == term_id).first()
    if term:
        session.delete(term)
        session.commit()
        flash("تم حذف بند العقد", "success")
    return redirect(url_for("hr.driver_contract_terms"))


@hr_bp.route("/driver-contracts/add", methods=["GET", "POST"])
@login_required
def driver_contracts_add():
    session = get_web_session()
    from src.core.models.base_models import Driver
    drivers = session.query(Driver).filter(
        Driver.is_deleted == False,
        Driver.status == "active",
        Driver.approval_status == "approved",
    ).order_by(Driver.created_at.desc()).all()

    if request.method == "POST":
        driver_id = request.form.get("driver_id", "").strip()
        contract_type = request.form.get("contract_type", "").strip()
        start_date_str = request.form.get("start_date", "").strip()
        contract_number = request.form.get("contract_number", "").strip() or None

        if not all([driver_id, contract_type, start_date_str]):
            flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
            return render_template("hr/driver_contract_form.html", drivers=drivers, contract=None)

        drv_check = session.query(Driver).filter(Driver.id == driver_id).first()
        if drv_check and (drv_check.approval_status != "approved" or drv_check.status != "active"):
            flash("لا يمكن إنشاء عقد — السائق غير معتمد من المدير التنفيذي", "danger")
            return render_template("hr/driver_contract_form.html", drivers=drivers, contract=None)

        duplicate_contracts = session.query(DriverContract).filter(
            DriverContract.driver_id == driver_id,
            DriverContract.status != "rejected",
        ).order_by(DriverContract.created_at.desc()).all()
        if duplicate_contracts and request.form.get("allow_duplicate") != "1":
            flash("تنبيه: يوجد عقد سابق لهذا السائق. راجع العقود قبل إنشاء عقد جديد، ثم أكد المتابعة إذا كان العقد الجديد مقصودًا.", "warning")
            return render_template("hr/driver_contract_form.html", drivers=drivers, contract=None, duplicate_warning=True)

        if not contract_number:
            from sqlalchemy import func
            max_num = session.query(func.max(DriverContract.contract_number)).filter(
                DriverContract.contract_number.isnot(None)
            ).scalar()
            if max_num and max_num.startswith("DC"):
                try:
                    num = int(max_num[2:]) + 1
                except ValueError:
                    num = 1
            else:
                num = 1
            contract_number = f"DC{num:04d}"

        start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        end_date_str = request.form.get("end_date", "").strip()
        end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date() if end_date_str else None

        contract = DriverContract(
            driver_id=driver_id,
            contract_number=contract_number,
            contract_type=contract_type,
            activity_type=request.form.get("activity_type", "").strip() or None,
            start_date=start_date,
            end_date=end_date,
            salary=float(request.form.get("salary") or 0),
            allowances=float(request.form.get("allowances") or 0),
            terms_and_conditions=request.form.get("terms_and_conditions", "").strip() or None,
            terms_snapshot=_driver_contract_terms_snapshot(session),
            approved_by=request.form.get("approved_by", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            status="pending_executive",
            administrative_approved_by=current_user.id,
            administrative_approved_at=datetime.utcnow(),
            created_by=current_user.id,
        )
        session.add(contract)
        session.flush()
        from src.core.models.base_models import User, Notification
        session.query(Notification).filter(
            Notification.reference_id == driver_id,
            Notification.reference_type == "Driver",
            Notification.notification_type == "driver_contract_required",
        ).update({"is_read": True, "read_at": datetime.utcnow()})
        from src.web.app import user_is_admin
        driver_name = drv_check.full_name_ar if drv_check else "السائق"
        for user in session.query(User).filter(User.is_deleted == False, User.is_active == True).all():
            if user_is_admin(user):
                session.add(Notification(
                    user_id=user.id,
                    title=f"عقد السائق بانتظار اعتماد المدير التنفيذي: {driver_name}",
                    message=f"تم إصدار العقد {contract_number} للسائق {driver_name} من الشؤون الإدارية، وهو بانتظار اعتمادك.",
                    notification_type="driver_contract_approval",
                    reference_id=contract.id,
                    reference_type="DriverContract",
                ))
        session.commit()
        flash(f"تم إضافة عقد السائق بنجاح - رقم {contract_number}", "success")
        return redirect(url_for("hr.driver_contracts_list"))

    return render_template("hr/driver_contract_form.html", drivers=drivers, contract=None)


@hr_bp.route("/driver-contracts/<id>/edit", methods=["GET", "POST"])
@login_required
def driver_contracts_edit(id):
    session = get_web_session()
    from src.core.models.base_models import Driver
    contract = session.query(DriverContract).filter(DriverContract.id == id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))

    drivers = session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.created_at.desc()).all()

    if request.method == "POST":
        if contract.status not in ("draft", "rejected", "pending_executive", "approved", "printed", "signed", "active"):
            flash("لا يمكن تعديل العقد بعد دخوله دورة الاعتماد", "warning")
            return redirect(url_for("hr.driver_contracts_list"))
        contract.driver_id = request.form.get("driver_id", contract.driver_id).strip()
        contract.contract_type = request.form.get("contract_type", contract.contract_type).strip()
        contract.activity_type = request.form.get("activity_type", "").strip() or None
        start_date_str = request.form.get("start_date", "").strip()
        if start_date_str:
            contract.start_date = datetime.strptime(start_date_str, "%Y-%m-%d").date()
        end_date_str = request.form.get("end_date", "").strip()
        contract.end_date = datetime.strptime(end_date_str, "%Y-%m-%d").date() if end_date_str else None
        contract.salary = float(request.form.get("salary") or contract.salary or 0)
        contract.allowances = float(request.form.get("allowances") or contract.allowances or 0)
        contract.terms_and_conditions = request.form.get("terms_and_conditions", "").strip() or None
        contract.approved_by = request.form.get("approved_by", "").strip() or None
        contract.notes = request.form.get("notes", "").strip() or None
        contract.status = "pending_executive"
        contract.administrative_approved_by = current_user.id
        contract.administrative_approved_at = datetime.utcnow()
        contract.executive_approved_by = None
        contract.executive_approved_at = None
        contract.rejection_reason = None
        contract.rejected_by = None
        contract.rejected_at = None
        session.flush()
        from src.core.models.base_models import User, Notification
        from src.web.app import user_is_admin
        driver_name = contract.driver.full_name_ar if contract.driver else "السائق"
        for user in session.query(User).filter(User.is_deleted == False, User.is_active == True).all():
            if user_is_admin(user):
                session.add(Notification(
                    user_id=user.id,
                    title=f"عقد السائق بانتظار اعتماد المدير التنفيذي: {driver_name}",
                    message=f"تمت إعادة إرسال العقد {contract.contract_number} للسائق {driver_name} بعد التعديل.",
                    notification_type="driver_contract_approval",
                    reference_id=contract.id,
                    reference_type="DriverContract",
                ))
        session.commit()
        flash("تم تعديل العقد بنجاح", "success")
        return redirect(url_for("hr.driver_contracts_list"))

    return render_template("hr/driver_contract_form.html", drivers=drivers, contract=contract)


@hr_bp.route("/driver-contracts/<contract_id>/approve-administrative", methods=["POST"])
@login_required
def driver_contract_approve_administrative(contract_id):
    if not _is_administrative_user(current_user):
        flash("اعتماد هذه المرحلة متاح للشؤون الإدارية فقط", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
    elif contract.status != "draft":
        flash("العقد ليس في حالة مسودة قابلة للاعتماد", "warning")
    else:
        contract.administrative_approved_by = current_user.id
        contract.administrative_approved_at = datetime.utcnow()
        contract.status = "pending_executive"
        from src.core.models.base_models import User, Notification
        from src.web.app import user_is_admin
        driver_name = contract.driver.full_name_ar if contract.driver else "السائق"
        for user in session.query(User).filter(User.is_deleted == False, User.is_active == True).all():
            if user_is_admin(user):
                session.add(Notification(
                    user_id=user.id,
                    title=f"عقد السائق بانتظار اعتماد المدير التنفيذي: {driver_name}",
                    message=f"العقد {contract.contract_number} الخاص بالسائق {driver_name} جاهز للاعتماد النهائي.",
                    notification_type="driver_contract_approval",
                    reference_id=contract.id,
                    reference_type="DriverContract",
                ))
        session.commit()
        flash("تم اعتماد العقد إداريًا وإرساله إلى مدير النظام للاعتماد النهائي", "success")
    return redirect(url_for("hr.driver_contracts_list"))


@hr_bp.route("/driver-contracts/<contract_id>/approve-executive", methods=["POST"])
@login_required
def driver_contract_approve_executive(contract_id):
    from src.web.app import user_is_admin
    if not user_is_admin(current_user):
        flash("اعتماد هذه المرحلة متاح لمدير النظام بصفته المدير التنفيذي فقط", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
    elif contract.status not in ("draft", "pending_executive"):
        flash("يجب اعتماد العقد إداريًا أولًا", "warning")
    else:
        if not contract.administrative_approved_at:
            contract.administrative_approved_by = contract.created_by
            contract.administrative_approved_at = contract.created_at or datetime.utcnow()
        contract.executive_approved_by = current_user.id
        contract.executive_approved_at = datetime.utcnow()
        contract.approved_by = current_user.full_name_ar or current_user.username
        contract.approval_date = date.today()
        contract.status = "approved"
        contract.rejection_reason = None
        contract.rejected_by = None
        contract.rejected_at = None
        from src.core.models.base_models import Notification
        if contract.administrative_approved_by:
            driver_name = contract.driver.full_name_ar if contract.driver else "السائق"
            session.add(Notification(
                user_id=contract.administrative_approved_by,
                title=f"تم اعتماد عقد السائق: {driver_name}",
                message=f"تم اعتماد العقد {contract.contract_number} للسائق {driver_name} من المدير التنفيذي، وأصبح جاهزًا للإصدار والطباعة.",
                notification_type="driver_contract_approved",
                reference_id=contract.id,
                reference_type="DriverContract",
            ))
        session.commit()
        flash("تم اعتماد العقد نهائيًا، وأصبح جاهزًا للطباعة", "success")
    return redirect(url_for("hr.driver_contracts_list"))


@hr_bp.route("/driver-contracts/<contract_id>/reject-executive", methods=["POST"])
@login_required
def driver_contract_reject_executive(contract_id):
    from src.web.app import user_is_admin
    if not user_is_admin(current_user):
        flash("رفض العقد متاح لمدير النظام بصفته المدير التنفيذي فقط", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    reason = request.form.get("rejection_reason", "").strip()
    if not reason:
        flash("سبب رفض العقد مطلوب", "danger")
        return redirect(url_for("hr.driver_contract_approval", contract_id=contract_id))
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract or contract.status not in ("draft", "pending_executive"):
        flash("العقد غير موجود أو لا ينتظر اعتماد المدير التنفيذي", "warning")
        return redirect(url_for("hr.driver_contracts_list"))
    contract.status = "rejected"
    contract.rejection_reason = reason
    contract.rejected_by = current_user.id
    contract.rejected_at = datetime.utcnow()
    from src.core.models.base_models import Notification
    if contract.administrative_approved_by:
        driver_name = contract.driver.full_name_ar if contract.driver else "السائق"
        session.add(Notification(
            user_id=contract.administrative_approved_by,
            title=f"تم رفض عقد السائق: {driver_name}",
            message=f"تم رفض العقد {contract.contract_number} للسائق {driver_name}. السبب: {reason}",
            notification_type="driver_contract_rejected",
            reference_id=contract.id,
            reference_type="DriverContract",
        ))
    session.commit()
    flash("تم رفض العقد وإبلاغ الشؤون الإدارية بالسبب", "warning")
    return redirect(url_for("hr.driver_contracts_list"))


@hr_bp.route("/driver-contracts/<contract_id>/approval")
@login_required
def driver_contract_approval(contract_id):
    from src.web.app import user_is_admin
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    if not user_is_admin(current_user):
        flash("صفحة اعتماد العقود مخصصة لمدير النظام", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    terms = json.loads(contract.terms_snapshot or "[]")
    return render_template("hr/driver_contract_approval.html", contract=contract, driver=contract.driver, terms=terms)


@hr_bp.route("/driver-contracts/<contract_id>/signed-upload", methods=["POST"])
@login_required
def driver_contract_signed_upload(contract_id):
    from werkzeug.utils import secure_filename
    import os
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    uploaded = request.files.get("signed_file")
    if not contract or not uploaded or not uploaded.filename:
        flash("اختر ملف العقد الموقع أولًا", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    if not contract.executive_approved_at:
        flash("لا يمكن رفع النسخة الموقعة قبل اكتمال الاعتمادين", "warning")
        return redirect(url_for("hr.driver_contracts_list"))
    filename = secure_filename(uploaded.filename)
    if not filename.lower().endswith((".pdf", ".png", ".jpg", ".jpeg")):
        flash("يسمح برفع PDF أو صور JPG وPNG فقط", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    folder = os.path.join("data", "uploads", "driver_contracts")
    os.makedirs(folder, exist_ok=True)
    stored = f"{contract.contract_number}_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{filename}"
    path = os.path.join(folder, stored)
    uploaded.save(path)
    last_version = session.query(DriverContractAttachment).filter(
        DriverContractAttachment.contract_id == contract.id
    ).order_by(DriverContractAttachment.version.desc()).first()
    next_version = (last_version.version + 1) if last_version else 1
    session.add(DriverContractAttachment(
        contract_id=contract.id,
        file_path=path.replace("\\", "/"),
        original_filename=uploaded.filename,
        version=next_version,
        uploaded_by=current_user.id,
        file_type="signed",
    ))
    contract.signed_attachment_path = path.replace("\\", "/")
    contract.signed_uploaded_by = current_user.id
    contract.signed_uploaded_at = datetime.utcnow()
    contract.status = "active"
    session.commit()
    flash("تم حفظ النسخة الإلكترونية الموقعة وأصبح العقد ساريًا", "success")
    return redirect(url_for("hr.driver_contracts_list"))


@hr_bp.route("/driver-contracts/<contract_id>/signed-file")
@login_required
def driver_contract_signed_file(contract_id):
    """عارض النسخة الموقعة مع الطباعة والتنزيل دون كشف مسار الملفات."""
    import os
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract or not contract.signed_attachment_path:
        flash("لا توجد نسخة موقعة لهذا العقد", "warning")
        return redirect(url_for("hr.driver_contracts_list"))
    path = os.path.abspath(contract.signed_attachment_path)
    root = os.path.abspath(os.path.join("data", "uploads", "driver_contracts"))
    if os.path.commonpath([path, root]) != root or not os.path.isfile(path):
        flash("ملف العقد الموقع غير موجود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    extension = os.path.splitext(path)[1].lower()
    return render_template(
        "hr/driver_contract_signed_view.html",
        contract=contract,
        file_url=url_for("hr.driver_contract_signed_raw", contract_id=contract_id),
        file_name=os.path.basename(path),
        is_pdf=extension == ".pdf",
        print_contract_id=contract.id,
    )


@hr_bp.route("/driver-contracts/<contract_id>/signed-file/raw")
@login_required
def driver_contract_signed_raw(contract_id):
    """تقديم ملف النسخة الموقعة للعارض أو التنزيل بعد التحقق من المسار."""
    import os
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract or not contract.signed_attachment_path:
        return ("الملف غير موجود", 404)
    path = os.path.abspath(contract.signed_attachment_path)
    root = os.path.abspath(os.path.join("data", "uploads", "driver_contracts"))
    if os.path.commonpath([path, root]) != root or not os.path.isfile(path):
        return ("الملف غير موجود", 404)
    return send_file(path, as_attachment=False, download_name=os.path.basename(path))


@hr_bp.route("/api/driver/<driver_id>")
@login_required
def api_driver_info(driver_id):
    from flask import jsonify
    from src.core.models.base_models import Driver
    session = get_web_session()
    driver = session.query(Driver).filter(Driver.id == driver_id).first()
    if not driver:
        return jsonify({"success": False}), 404
    return jsonify({
        "success": True,
        "id": driver.id,
        "full_name_ar": driver.full_name_ar,
        "driver_number": driver.driver_number,
        "phone": driver.phone or "",
        "license_type": driver.license_type or "",
        "join_date": driver.join_date.strftime('%Y-%m-%d') if driver.join_date else "",
        "national_id": driver.national_id or "",
        "nationality": driver.nationality or ("ليبيا" if (driver.national_id or "").strip() else "سوري"),
        "status": driver.status or "active",
        "contract_type": driver.contract_type or "",
        "activity_type": driver.activity_type or "",
        "id_type": driver.id_type or "",
        "id_number": driver.id_number or "",
    })


@hr_bp.route("/api/driver/<driver_id>/contracts")
@login_required
def api_driver_contracts(driver_id):
    session = get_web_session()
    contracts = session.query(DriverContract).filter(
        DriverContract.driver_id == driver_id,
        DriverContract.status != "rejected",
    ).order_by(DriverContract.created_at.desc()).all()
    labels = {
        "draft": "مسودة", "pending_executive": "بانتظار المدير التنفيذي",
        "approved": "معتمد", "printed": "تم الإصدار", "signed": "موقّع", "active": "ساري",
    }
    return jsonify({"success": True, "contracts": [{
        "id": c.id,
        "number": c.contract_number or "بدون رقم",
        "status": labels.get(c.status, c.status or "-"),
        "start_date": c.start_date.strftime("%Y-%m-%d") if c.start_date else "-",
        "end_date": c.end_date.strftime("%Y-%m-%d") if c.end_date else "مفتوح",
    } for c in contracts]})


@hr_bp.route("/driver-contract/<contract_id>/print")
@login_required
def driver_contract_print(contract_id):
    session = get_web_session()
    from src.core.models.hr_models import DriverContract
    from src.core.models.base_models import Driver
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("hr.driver_contracts_list"))
    if contract.status not in ("approved", "printed", "signed", "active") or not contract.administrative_approved_at or not contract.executive_approved_at:
        flash("لا يمكن طباعة العقد قبل اعتماد الشؤون الإدارية ومدير النظام", "warning")
        return redirect(url_for("hr.driver_contracts_list"))
    if contract.status == "approved":
        contract.status = "printed"
        session.commit()
    driver = contract.driver
    administrative_approver = session.query(User).filter(User.id == contract.administrative_approved_by).first() if contract.administrative_approved_by else None
    executive_approver = session.query(User).filter(User.id == contract.executive_approved_by).first() if contract.executive_approved_by else None
    from datetime import datetime
    now_date = datetime.now().strftime('%d/%m/%Y')
    terms = json.loads(contract.terms_snapshot or "[]")
    return render_template(
        "hr/driver_contract_print.html", contract=contract, driver=driver,
        now_date=now_date, terms=terms, print_contract_id=contract.id,
        administrative_approver=administrative_approver,
        executive_approver=executive_approver,
        printed_by=current_user,
        printed_by_title=current_user.job_title or (current_user.role.name_ar if current_user.role else None) or "مستخدم النظام",
        printable=True,
    )


@hr_bp.route("/driver-contract/<contract_id>/preview")
@login_required
def driver_contract_preview(contract_id):
    session = get_web_session()
    contract = session.query(DriverContract).filter(DriverContract.id == contract_id).first()
    if not contract:
        flash("العقد غير موجود", "danger")
        return redirect(url_for("drivers.drivers_list"))
    driver = contract.driver
    administrative_approver = session.query(User).filter(User.id == contract.administrative_approved_by).first() if contract.administrative_approved_by else None
    executive_approver = session.query(User).filter(User.id == contract.executive_approved_by).first() if contract.executive_approved_by else None
    terms = json.loads(contract.terms_snapshot or "[]")
    return render_template(
        "hr/driver_contract_print.html", contract=contract, driver=driver,
        now_date=datetime.now().strftime('%d/%m/%Y'), terms=terms,
        print_contract_id=None, administrative_approver=administrative_approver,
        executive_approver=executive_approver, printed_by=current_user,
        printed_by_title=current_user.job_title or (current_user.role.name_ar if current_user.role else None) or "مستخدم النظام",
        printable=False,
    )


# ============================================================
# SHIFT CRUD
# ============================================================

@hr_bp.route("/shifts/save", methods=["POST"])
@login_required
def shift_save():
    session = get_web_session()
    shift_id = request.form.get("shift_id", "").strip()
    name = request.form.get("name", "").strip()
    start_time_str = request.form.get("start_time", "").strip()
    end_time_str = request.form.get("end_time", "").strip()
    notes = request.form.get("notes", "").strip() or None

    if not name or not start_time_str or not end_time_str:
        flash("جميع الحقول المطلوبة يجب ملؤها", "danger")
        return redirect(url_for("hr.shifts_list"))

    if shift_id:
        shift = session.query(WorkShift).filter(WorkShift.id == shift_id).first()
        if shift:
            shift.name = name
            shift.start_time = _parse_time(start_time_str)
            shift.end_time = _parse_time(end_time_str)
            shift.notes = notes
    else:
        shift = WorkShift(
            name=name,
            start_time=_parse_time(start_time_str),
            end_time=_parse_time(end_time_str),
            notes=notes,
            is_active=True,
        )
        session.add(shift)

    session.commit()
    flash("تم حفظ الوردية بنجاح", "success")
    return redirect(url_for("hr.shifts_list"))


@hr_bp.route("/shifts/<id>/delete", methods=["POST"])
@login_required
def shift_delete(id):
    session = get_web_session()
    shift = session.query(WorkShift).filter(WorkShift.id == id).first()
    if shift:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "work_shift", shift.id, item_number=shift.name if hasattr(shift, 'name') else str(id), item_title=shift.name if hasattr(shift, 'name') else str(id))
        session.delete(shift)
        session.commit()
        flash("تم حذف الوردية بنجاح", "success")
    return redirect(url_for("hr.shifts_list"))


# ============================================================
# LEAVE DETAIL
# ============================================================


# ============================================================
# HELPER FUNCTIONS
# ============================================================

def _parse_date(value):
    if not value or not value.strip():
        return None
    try:
        return date.fromisoformat(value.strip())
    except (ValueError, TypeError):
        return None


def _parse_time(value):
    if not value or not value.strip():
        return None
    try:
        return time.fromisoformat(value.strip())
    except (ValueError, TypeError):
        return None


def _parse_float(value):
    if not value or not value.strip():
        return None
    try:
        return float(value.strip())
    except (ValueError, TypeError):
        return None


def _get_day_name(d):
    days_ar = {
        0: "الإثنين",
        1: "الثلاثاء",
        2: "الأربعاء",
        3: "الخميس",
        4: "الجمعة",
        5: "السبت",
        6: "الأحد",
    }
    return days_ar.get(d.weekday(), "")


# ============================================================
# EMPLOYEE LOANS (سلف الموظفين)
# ============================================================

from src.core.models.hr_models import EmployeeLoan, EmployeeLoanPayment

@hr_bp.route("/loans")
@login_required
def loans_list():
    session = get_web_session()
    status = request.args.get("status", None)
    query = session.query(EmployeeLoan)

    if status:
        query = query.filter(EmployeeLoan.status == status)

    loans = query.order_by(EmployeeLoan.created_at.desc()).all()

    total_amount = sum(l.amount for l in loans)
    total_remaining = sum(l.remaining_amount for l in loans)
    active_loans = sum(1 for l in loans if l.status == "active")

    employees = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active").all()

    return render_template("hr/loans_list.html",
                         page_title="سلف الموظفين",
                         loans=loans,
                         employees=employees,
                         total_amount=total_amount,
                         total_remaining=total_remaining,
                         active_loans=active_loans,
                         current_status=status)


@hr_bp.route("/loans/add", methods=["GET", "POST"])
@login_required
def loan_add():
    session = get_web_session()
    if request.method == "POST":
        # v2.94: تحقق خادمي — كان strptime(None) وfloat('') يُسقطان الصفحة بـ 500
        errors = []
        employee_id = request.form.get("employee_id")
        if not employee_id:
            errors.append("الموظف مطلوب")
        else:
            emp = session.query(Employee).filter(
                Employee.id == employee_id,
                Employee.is_deleted == False,
            ).first()
            if not emp:
                errors.append("الموظف غير موجود")
        amount = monthly = None
        try:
            amount = float(request.form.get("amount") or 0)
            if amount <= 0:
                errors.append("قيمة السلفة يجب أن تكون أكبر من صفر")
        except (ValueError, TypeError):
            errors.append("قيمة السلفة يجب أن تكون رقماً")
        try:
            monthly = float(request.form.get("monthly_deduction") or 0)
            if monthly < 0:
                errors.append("الخصم الشهري لا يكون سالباً")
        except (ValueError, TypeError):
            errors.append("الخصم الشهري يجب أن يكون رقماً")
        loan_d = due_d = None
        loan_raw = request.form.get("loan_date")
        if not loan_raw:
            errors.append("تاريخ السلفة مطلوب")
        else:
            try:
                loan_d = datetime.strptime(loan_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ السلفة غير صالح")
        due_raw = request.form.get("due_date")
        if due_raw:
            try:
                due_d = datetime.strptime(due_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ الاستحقاق غير صالح")
        if errors:
            flash("، ".join(errors), "danger")
        else:
            # توليد رقم السلفة
            from sqlalchemy import func
            max_num = session.query(func.max(EmployeeLoan.loan_number)).scalar()
            if max_num and max_num.startswith("LN"):
                try:
                    num = int(max_num[2:]) + 1
                except ValueError:
                    num = 1
            else:
                num = 1
            loan_number = f"LN{num:04d}"

            loan = EmployeeLoan(
                loan_number=loan_number,
                employee_id=employee_id,
                loan_type=request.form.get("loan_type", "advance"),
                amount=amount,
                remaining_amount=amount,
                monthly_deduction=monthly,
                loan_date=loan_d,
                due_date=due_d,
                reason=request.form.get("reason"),
                notes=request.form.get("notes"),
                approved_by=request.form.get("approved_by"),
            )
            session.add(loan)
            session.commit()
            flash(f"تم اضافة سلفة رقم {loan_number} بنجاح", "success")
            return redirect(url_for("hr.loans_list"))

    employees = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active").all()
    return render_template("hr/loan_form.html",
                         page_title="اضافة سلفة",
                         loan=None,
                         employees=employees)


@hr_bp.route("/loans/<loan_id>/edit", methods=["GET", "POST"])
@login_required
def loan_edit(loan_id):
    session = get_web_session()
    loan = session.query(EmployeeLoan).get(loan_id)
    if not loan:
        flash("السلفة غير موجودة", "danger")
        return redirect(url_for("hr.loans_list"))

    if request.method == "POST":
        # v2.94: تحقق خادمي — كان strptime(None) وfloat('') يُسقطان التعديل بـ 500
        errors = []
        amount = monthly = None
        try:
            amount = float(request.form.get("amount") or loan.amount)
            if amount <= 0:
                errors.append("قيمة السلفة يجب أن تكون أكبر من صفر")
        except (ValueError, TypeError):
            errors.append("قيمة السلفة يجب أن تكون رقماً")
        try:
            monthly = float(request.form.get("monthly_deduction") or loan.monthly_deduction)
            if monthly < 0:
                errors.append("الخصم الشهري لا يكون سالباً")
        except (ValueError, TypeError):
            errors.append("الخصم الشهري يجب أن يكون رقماً")
        loan_d = due_d = None
        loan_raw = request.form.get("loan_date")
        if not loan_raw:
            errors.append("تاريخ السلفة مطلوب")
        else:
            try:
                loan_d = datetime.strptime(loan_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ السلفة غير صالح")
        due_raw = request.form.get("due_date")
        if due_raw:
            try:
                due_d = datetime.strptime(due_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ الاستحقاق غير صالح")
        if errors:
            flash("، ".join(errors), "danger")
            employees = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active").all()
            return render_template("hr/loan_form.html",
                                 page_title=f"تعديل سلفة {loan.loan_number}",
                                 loan=loan,
                                 employees=employees)
        loan.loan_type = request.form.get("loan_type", loan.loan_type)
        loan.amount = amount
        loan.monthly_deduction = monthly
        loan.loan_date = loan_d
        loan.due_date = due_d
        loan.status = request.form.get("status", loan.status)
        loan.reason = request.form.get("reason")
        loan.notes = request.form.get("notes")
        loan.approved_by = request.form.get("approved_by")
        session.commit()
        flash(f"تم تعديل السلفة رقم {loan.loan_number} بنجاح", "success")
        return redirect(url_for("hr.loans_list"))

    employees = session.query(Employee).filter(Employee.is_deleted == False, Employee.status == "active").all()
    return render_template("hr/loan_form.html",
                         page_title=f"تعديل سلفة {loan.loan_number}",
                         loan=loan,
                         employees=employees)


@hr_bp.route("/loans/<loan_id>/payment", methods=["POST"])
@login_required
def loan_payment(loan_id):
    session = get_web_session()
    loan = session.query(EmployeeLoan).get(loan_id)
    if not loan:
        flash("السلفة غير موجودة", "danger")
        return redirect(url_for("hr.loans_list"))

    # v2.94: تحقق خادمي — float('') وstrptime(None) كانا 500
    try:
        amount = float(request.form.get("amount") or 0)
    except (ValueError, TypeError):
        flash("قيمة الدفعة يجب أن تكون رقماً", "danger")
        return redirect(url_for("hr.loans_list"))
    if amount <= 0:
        flash("المبلغ يجب ان يكون اكبر من صفر", "danger")
        return redirect(url_for("hr.loans_list"))
    pay_raw = request.form.get("payment_date")
    if not pay_raw:
        flash("تاريخ الدفعة مطلوب", "danger")
        return redirect(url_for("hr.loans_list"))
    try:
        pay_date = datetime.strptime(pay_raw, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        flash("تاريخ الدفعة غير صالح", "danger")
        return redirect(url_for("hr.loans_list"))

    # توليد رقم الدفعة
    last_payment = session.query(EmployeeLoanPayment).filter(EmployeeLoanPayment.loan_id == loan.id).count()
    payment = EmployeeLoanPayment(
        loan_id=loan.id,
        payment_number=last_payment + 1,
        amount=amount,
        payment_date=pay_date,
        notes=request.form.get("notes"),
    )
    session.add(payment)

    # تحديث المبلغ المتبقي
    loan.remaining_amount = max(0, loan.remaining_amount - amount)
    if loan.remaining_amount <= 0:
        loan.status = "completed"

    session.commit()
    flash(f"تم تسجيل دفعة بقيمة {amount:,.0f} د.ل للسلفة رقم {loan.loan_number}", "success")
    return redirect(url_for("hr.loans_list"))


@hr_bp.route("/loans/<loan_id>/delete", methods=["POST"])
@login_required
def loan_delete(loan_id):
    session = get_web_session()
    loan = session.query(EmployeeLoan).get(loan_id)
    if not loan:
        flash("السلفة غير موجودة", "danger")
        return redirect(url_for("hr.loans_list"))

    loan_number = loan.loan_number
    from src.web.routes.recycle_bin import add_to_recycle_bin
    add_to_recycle_bin(session, "employee_loan", loan.id, item_number=loan_number, item_title=f"سلفة {loan_number}")
    session.delete(loan)
    session.commit()
    flash(f"تم حذف السلفة رقم {loan_number}", "success")
    return redirect(url_for("hr.loans_list"))


@hr_bp.route("/drivers-list")
@login_required
def hr_drivers_list():
    from src.core.models.base_models import Driver
    session = get_web_session()
    search = request.args.get("search", "").strip()
    status_filter = request.args.get("status", "").strip()
    q = session.query(Driver).filter(Driver.is_deleted == False)
    if search:
        q = q.filter(
            (Driver.full_name_ar.ilike(f"%{search}%"))
            | (Driver.driver_number.ilike(f"%{search}%"))
            | (Driver.phone.ilike(f"%{search}%"))
        )
    if status_filter:
        q = q.filter(Driver.status == status_filter)
    drivers = q.order_by(Driver.created_at.desc()).all()
    return render_template("hr/drivers_list_hr.html", drivers=drivers, search=search, status_filter=status_filter)


# ============================================================
# NOTIFICATIONS
# ============================================================

@hr_bp.route("/notifications")
@login_required
def notifications_list():
    session = get_web_session()
    from src.web.app import user_is_admin
    if user_is_admin(current_user):
        from src.core.models.base_models import Driver
        from src.core.models.hr_models import DriverContract
        driver_notification_types = (
            "driver_pending_executive", "driver_approved", "driver_rejected",
            "driver_contract_required", "driver_contract_approval",
            "driver_contract_approved", "driver_contract_rejected",
        )
        old_driver_notifications = session.query(Notification).filter(
            Notification.user_id == current_user.id,
            Notification.notification_type.in_(driver_notification_types),
        ).all()
        for notice in old_driver_notifications:
            driver = None
            if notice.reference_type == "Driver" and notice.reference_id:
                driver = session.query(Driver).filter(Driver.id == notice.reference_id).first()
            elif notice.reference_type == "DriverContract" and notice.reference_id:
                linked_contract = session.query(DriverContract).filter(DriverContract.id == notice.reference_id).first()
                driver = linked_contract.driver if linked_contract else None
            if driver and driver.full_name_ar not in (notice.title or ""):
                notice.title = f"{notice.title}: {driver.full_name_ar}"
            if driver and driver.full_name_ar not in (notice.message or ""):
                notice.message = f"السائق: {driver.full_name_ar} ({driver.driver_number}) — {notice.message or ''}".strip(" —")
        existing_driver_refs = {
            row[0] for row in session.query(Notification.reference_id).filter(
                Notification.user_id == current_user.id,
                Notification.notification_type == "driver_contract_required",
                Notification.reference_id.isnot(None),
            ).all()
        }
        contracted_driver_ids = {row[0] for row in session.query(DriverContract.driver_id).distinct().all()}
        eligible_drivers = session.query(Driver).filter(
            Driver.is_deleted == False,
            Driver.status == "active",
            Driver.approval_status == "approved",
        ).all()
        for driver in eligible_drivers:
            if driver.id not in contracted_driver_ids and driver.id not in existing_driver_refs:
                session.add(Notification(
                    user_id=current_user.id,
                    title=f"سائق بانتظار عقد العمل: {driver.full_name_ar}",
                    message=f"السائق {driver.full_name_ar} ({driver.driver_number}) معتمد وينتظر إنشاء عقد العمل.",
                    notification_type="driver_contract_required",
                    reference_id=driver.id,
                    reference_type="Driver",
                ))
        existing_contract_refs = {
            row[0] for row in session.query(Notification.reference_id).filter(
                Notification.user_id == current_user.id,
                Notification.notification_type == "driver_contract_approval",
                Notification.reference_id.isnot(None),
            ).all()
        }
        pending_contracts = session.query(DriverContract).filter(
            DriverContract.status.in_(["draft", "pending_executive"])
        ).all()
        for contract in pending_contracts:
            if contract.id not in existing_contract_refs:
                session.add(Notification(
                    user_id=current_user.id,
                    title=f"عقد السائق بانتظار اعتماد المدير التنفيذي: {contract.driver.full_name_ar if contract.driver else 'السائق'}",
                    message=f"العقد {contract.contract_number} الخاص بالسائق {contract.driver.full_name_ar if contract.driver else 'السائق'} بانتظار اعتمادك.",
                    notification_type="driver_contract_approval",
                    reference_id=contract.id,
                    reference_type="DriverContract",
                ))
        session.commit()
    notifications = session.query(Notification).filter(
        Notification.user_id == current_user.id
    ).order_by(Notification.created_at.desc()).limit(100).all()
    search = request.args.get("q", "").strip().lower()
    department_filter = request.args.get("department", "").strip()
    approval_filter = request.args.get("approval", "").strip()
    sort = request.args.get("sort", "date_desc").strip()
    from types import SimpleNamespace
    from src.core.models.marketing_models import WorkOrder
    approval_rows = []
    for notice in notifications:
        row = {
            "id": notice.id, "notice": notice, "sender": "النظام", "department": "عام",
            "subject": notice.title, "details": notice.message or "", "status": "notice",
            "status_label": "تنبيه", "approved_by": "", "approved_at": None,
            "action_url": None, "detail_url": None, "is_approval": False, "can_approve": False,
        }
        if notice.notification_type == "driver_contract_approval" and notice.reference_id:
            contract = session.query(DriverContract).filter(DriverContract.id == notice.reference_id).first()
            if contract:
                approver = session.query(User).filter(User.id == contract.executive_approved_by).first() if contract.executive_approved_by else None
                row.update(sender="الشؤون الإدارية", department="الشؤون الإدارية", subject="اعتماد عقد سائق",
                           details=f"السائق: {contract.driver.full_name_ar if contract.driver else '-'} — رقم العقد: {contract.contract_number or '-'}",
                           status="approved" if contract.executive_approved_at else "pending",
                           status_label="تم الاعتماد" if contract.executive_approved_at else "بانتظار الاعتماد",
                           approved_by=approver.full_name_ar if approver else (contract.approved_by or ""),
                            approved_at=contract.executive_approved_at, is_approval=True,
                            can_approve=bool(current_user.is_admin),
                           action_url=url_for("hr.driver_contract_approve_executive", contract_id=contract.id) if not contract.executive_approved_at else None,
                           detail_url=url_for("hr.driver_contract_approval", contract_id=contract.id))
        elif notice.notification_type == "work_order_awaiting_movement" and notice.reference_id:
            order = session.query(WorkOrder).filter(WorkOrder.id == notice.reference_id).first()
            if order:
                row.update(sender="التسويق", department="الحركة", subject="اعتماد أمر تشغيل",
                           details=f"رقم الأمر: {order.order_number or '-'} — العميل: {order.client.name_ar if order.client else '-'}",
                           status="approved" if order.movement_approved else "pending",
                           status_label="تم الاعتماد" if order.movement_approved else "بانتظار الاعتماد",
                           approved_by=order.movement_approved_by or "", approved_at=order.movement_approved_at,
                            is_approval=True,
                            can_approve=bool(current_user.is_admin or getattr(getattr(current_user, "department", None), "code", None) == "OPS"),
                            action_url=url_for("marketing.work_order_approve", order_id=order.id) if not order.movement_approved else None,
                            detail_url=url_for("marketing.work_order_detail", order_id=order.id))
        elif notice.notification_type in ("driver_pending_executive", "driver_approved", "driver_rejected") and notice.reference_id:
            from src.core.models.base_models import Driver
            driver = session.query(Driver).filter(Driver.id == notice.reference_id).first()
            if driver:
                is_pending = driver.approval_status == "pending"
                is_rejected = driver.approval_status == "rejected"
                row.update(sender="قسم الحركة", department="الحركة", subject="اعتماد سائق",
                           details=f"السائق: {driver.full_name_ar} — الرقم: {driver.driver_number}",
                           status="pending" if is_pending else ("rejected" if is_rejected else "approved"),
                           status_label="بانتظار الاعتماد" if is_pending else ("مرفوض" if is_rejected else "تم الاعتماد"),
                           is_approval=True, can_approve=bool(current_user.is_admin),
                           action_url=url_for("drivers.drivers_approve", id=driver.id) if is_pending else None,
                           detail_url=url_for("drivers.drivers_detail", id=driver.id))
        elif notice.notification_type == "leave_pending_executive" and notice.reference_id:
            leave_request = session.query(LeaveRequest).filter(LeaveRequest.id == notice.reference_id).first()
            if leave_request:
                employee = session.query(Employee).filter(Employee.id == leave_request.employee_id).first()
                approver = session.query(User).filter(User.id == leave_request.final_approved_by).first() if leave_request.final_approved_by else None
                row.update(sender="الشؤون الإدارية", department="الشؤون الإدارية", subject="اعتماد طلب إجازة",
                           details=f"الموظف: {employee.full_name_ar if employee else '-'} — من {leave_request.start_date} إلى {leave_request.end_date}",
                           status="approved" if leave_request.status == "approved" else "pending",
                           status_label="تم الاعتماد" if leave_request.status == "approved" else "بانتظار الاعتماد",
                           approved_by=approver.full_name_ar if approver else "", approved_at=leave_request.final_approved_at,
                           is_approval=True, can_approve=bool(current_user.is_admin),
                           action_url=url_for("hr.leave_approve", id=leave_request.id) if leave_request.status == "pending_executive" else None,
                           detail_url=url_for("hr.leave_detail", id=leave_request.id))
        elif notice.notification_type.endswith("_rejected"):
            row.update(status="rejected", status_label="مرفوض")
        approval_rows.append(SimpleNamespace(**row))
    if search:
        approval_rows = [r for r in approval_rows if search in f"{r.sender} {r.subject} {r.details} {r.approved_by}".lower()]
    if department_filter:
        approval_rows = [r for r in approval_rows if r.department == department_filter]
    if approval_filter == "pending":
        approval_rows = [r for r in approval_rows if r.status == "pending"]
    elif approval_filter == "approved":
        approval_rows = [r for r in approval_rows if r.status == "approved"]
    if sort == "date_asc":
        approval_rows.sort(key=lambda r: r.notice.created_at or datetime.min)
    elif sort == "department":
        approval_rows.sort(key=lambda r: r.department)
    elif sort == "approved_by":
        approval_rows.sort(key=lambda r: r.approved_by or "")
    unread_count = session.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.is_read == False,
    ).count()
    departments = sorted({r.department for r in approval_rows if r.department})
    return render_template("hr/notifications.html", notifications=notifications, approval_rows=approval_rows,
                           unread_count=unread_count, search=search, department_filter=department_filter,
                           approval_filter=approval_filter, sort=sort, departments=departments)


def _notification_backup(notif):
    return {
        "id": notif.id, "user_id": notif.user_id, "title": notif.title, "message": notif.message,
        "notification_type": notif.notification_type, "reference_id": notif.reference_id,
        "reference_type": notif.reference_type, "is_read": notif.is_read,
        "read_at": notif.read_at.isoformat() if notif.read_at else None,
        "created_at": notif.created_at.isoformat() if notif.created_at else None,
    }


@hr_bp.route("/notifications/delete/<id>", methods=["POST"])
@login_required
def notification_delete(id):
    session = get_web_session()
    notif = session.query(Notification).filter(Notification.id == id, Notification.user_id == current_user.id).first()
    if not notif:
        flash("الإشعار غير موجود", "danger")
    elif not notif.is_read:
        flash("لا يمكن حذف الإشعار إلا بعد قراءته", "warning")
    else:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "notification", notif.id, item_title=notif.title, original_data=_notification_backup(notif))
        session.delete(notif)
        session.commit()
        flash("تم نقل الإشعار إلى سلة المحذوفات", "success")
    return redirect(url_for("hr.notifications_list"))


@hr_bp.route("/notifications/delete-completed", methods=["POST"])
@login_required
def notifications_delete_completed():
    session = get_web_session()
    ids = request.form.getlist("notification_ids")
    query = session.query(Notification).filter(Notification.user_id == current_user.id, Notification.is_read == True)
    if ids:
        query = query.filter(Notification.id.in_(ids))
    notifications = query.all()
    from src.web.routes.recycle_bin import add_to_recycle_bin
    for notif in notifications:
        add_to_recycle_bin(session, "notification", notif.id, item_title=notif.title, original_data=_notification_backup(notif))
        session.delete(notif)
    session.commit()
    flash(f"تم نقل {len(notifications)} إشعار مكتمل إلى سلة المحذوفات", "success")
    return redirect(url_for("hr.notifications_list"))


@hr_bp.route("/notifications/read/<id>", methods=["POST"])
@login_required
def notification_read(id):
    session = get_web_session()
    notif = session.query(Notification).filter(
        Notification.id == id,
        Notification.user_id == current_user.id,
    ).first()
    if notif:
        notif.is_read = True
        notif.read_at = datetime.utcnow()
        session.commit()
        if notif.notification_type == "leave_pending_executive" and notif.reference_id:
            return redirect(url_for("hr.leave_list", tab="pending_executive"))
        if notif.notification_type == "driver_contract_approval" and notif.reference_id:
            return redirect(url_for("hr.driver_contract_approval", contract_id=notif.reference_id))
        if notif.notification_type in ("driver_contract_pending", "driver_contract_required", "driver_contract_approved", "driver_contract_rejected") and notif.reference_id:
            return redirect(url_for("hr.driver_contracts_list"))
        if notif.notification_type == "finance_claim_pending" and notif.reference_id:
            return redirect(url_for("finance.claim_detail", claim_id=notif.reference_id))
        if notif.notification_type == "finance_claim_fully_collected" and notif.reference_id:
            # v2.73: فتح مربع «الاعتمادات ← القسم المالي» في صفحة أمر التشغيل مباشرة
            from src.core.models.marketing_models import FinancialClaim
            _cl = session.query(FinancialClaim).filter(
                FinancialClaim.id == notif.reference_id).first()
            if _cl and _cl.work_order_id:
                return redirect(url_for("marketing.work_order_detail",
                                        order_id=_cl.work_order_id) + "#finance-approval")
            return redirect(url_for("finance.claim_detail", claim_id=notif.reference_id))
        if notif.notification_type == "work_order_awaiting_movement" and notif.reference_id:
            # v2.75: فتح مربع «قسم الحركة» في صفحة أمر التشغيل مباشرة
            return redirect(url_for("marketing.work_order_detail",
                                    order_id=notif.reference_id) + "#movement-approval")
        if notif.notification_type in ("driver_pending_executive", "driver_approved", "driver_rejected", "driver_comment") and notif.reference_id:
            return redirect(url_for("drivers.drivers_detail", id=notif.reference_id))
        if notif.notification_type in ("points_deduction", "points_reward"):
            # v2.80: إشعار النقاط (خصم/مكافأة) يفتح صفحة «نقاطي»
            return redirect(url_for("hr.points_my"))
    return redirect(url_for("hr.notifications_list"))


@hr_bp.route("/notifications/read-all", methods=["POST"])
@login_required
def notifications_read_all():
    session = get_web_session()
    session.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.is_read == False,
    ).update({"is_read": True, "read_at": datetime.utcnow()})
    session.commit()
    flash("تم تحديد الكل كمقروء", "success")
    return redirect(url_for("hr.notifications_list"))


@hr_bp.route("/notifications/count")
@login_required
def notifications_count():
    session = get_web_session()
    # v2.80: فحص دوري للقاعدة التلقائية (رسالة بلا رد) - مرة كل دقيقتين كحد أقصى
    try:
        _points_check_no_reply(session)
    except Exception:
        session.rollback()
    unread_q = session.query(Notification).filter(
        Notification.user_id == current_user.id,
        Notification.is_read == False,
    )
    count = unread_q.count()
    latest = unread_q.order_by(Notification.created_at.desc()).first()
    payload = {"count": count, "is_admin": bool(current_user.is_admin)}
    if latest:
        # v2.75: رابط مباشر حسب نوع المرجع — نقرة البلاطة المنبثقة تفتح الهدف
        latest_url = url_for("hr.notifications_list")
        if latest.reference_type == "work_order" and latest.reference_id:
            latest_url = url_for("marketing.work_order_detail",
                                 order_id=latest.reference_id)
        elif latest.reference_type == "financial_claim" and latest.reference_id:
            latest_url = url_for("finance.claim_detail", claim_id=latest.reference_id)
        elif latest.reference_type == "points_transaction" and latest.reference_id:
            # v2.80: إشعار النقاط يفتح صفحة «نقاطي»
            latest_url = url_for("hr.points_my")
        elif latest.reference_type == "daily_report" and latest.reference_id:
            # v2.98: إشعار تقرير اليومية يفتح التقرير المُرسل
            latest_url = url_for("daily.sent_view", report_id=latest.reference_id)
        payload["latest"] = {
            "title": latest.title or "",
            "message": latest.message or "",
            "type": latest.notification_type or "",
            "url": latest_url,
        }
    return jsonify(payload)


# ============================================================
# POINTS SYSTEM - نظام نقاط الموظفين (العقوبات والمكافآت)
# v2.80: صفحة العقوبات بالنقط (مدير النظام فقط) + صفحة «نقاطي»
# ============================================================

POINTS_SETTING_DEFAULTS = {
    "points.point_value": "1",       # قيمة النقطة الواحدة (د.ل)
    "points.no_reply_enabled": "0",  # قاعدة: رسالة بلا رد
    "points.no_reply_minutes": "30",
    "points.no_reply_points": "5",
    "points.last_no_reply_check": "",
}


def _points_setting(session, key):
    from src.core.models.base_models import Setting
    row = session.query(Setting).filter(Setting.key == key).first()
    if row and row.value not in (None, ""):
        return row.value
    return POINTS_SETTING_DEFAULTS.get(key, "")


def _points_setting_float(session, key):
    try:
        return float(_points_setting(session, key))
    except (TypeError, ValueError):
        try:
            return float(POINTS_SETTING_DEFAULTS.get(key, 0))
        except (TypeError, ValueError):
            return 0.0


def _points_set_setting(session, key, value):
    from src.core.models.base_models import Setting
    row = session.query(Setting).filter(Setting.key == key).first()
    if row:
        row.value = str(value)
    else:
        session.add(Setting(key=key, value=str(value), value_type="string",
                            category="points", description="نظام نقاط الموظفين"))


def _points_balance(session, user_id):
    from src.core.models.hr_models import PointsTransaction
    from sqlalchemy import func
    rew = session.query(func.coalesce(func.sum(PointsTransaction.points), 0.0)).filter(
        PointsTransaction.user_id == user_id, PointsTransaction.txn_type == "reward").scalar()
    ded = session.query(func.coalesce(func.sum(PointsTransaction.points), 0.0)).filter(
        PointsTransaction.user_id == user_id, PointsTransaction.txn_type == "deduction").scalar()
    return float(rew or 0) - float(ded or 0)


def _points_recalc_balances(session, user_id):
    """إعادة حساب الرصيد التراكمي (balance_after) بعد تعديل/حذف حركة."""
    from src.core.models.hr_models import PointsTransaction
    # v2.80: autoflush مُعطَّل في الجلسة — نُثبّت الحذف/التعديلات المعلّقة قبل الاستعلام
    session.flush()
    txns = session.query(PointsTransaction).filter(
        PointsTransaction.user_id == user_id
    ).order_by(PointsTransaction.created_at.asc(), PointsTransaction.id.asc()).all()
    bal = 0.0
    for t in txns:
        bal += t.points if t.txn_type == "reward" else -t.points
        t.balance_after = round(bal, 2)


def _points_notify(session, user_id, txn, point_value):
    """إشعار مخصص لصاحب الحساب فقط عند خصم/إضافة نقاطه."""
    if txn.txn_type == "deduction":
        title = f"خصم {txn.points:g} نقطة من رصيدك"
        lead = "تم خصم"
    else:
        title = f"مكافأة {txn.points:g} نقطة لرصيدك"
        lead = "تمت إضافة"
    balance = txn.balance_after
    message = (
        f"{lead} {txn.points:g} نقطة. السبب: {txn.reason}. "
        f"رصيدك الحالي: {balance:g} نقطة (≈ {balance * point_value:,.2f} د.ل)"
    )
    session.add(Notification(
        user_id=user_id,
        title=title,
        message=message,
        notification_type="points_deduction" if txn.txn_type == "deduction" else "points_reward",
        reference_id=txn.id,
        reference_type="points_transaction",
    ))


def _points_require_admin():
    """صلاحية إدارة النقاط: مدير النظام فقط."""
    from src.web.app import user_is_admin
    if not current_user.is_authenticated or not user_is_admin(current_user):
        flash("الوصول لهذه الصفحة لمدير النظام فقط", "danger")
        return False
    return True


def _points_check_no_reply(session) -> int:
    """قاعدة تلقائية: مراسلة (رسالة) أُرسلت لموظف ولم يرد عليها خلال المدة
    المحددة → خصم نقاط لصاحب الحساب مرة واحدة فقط (منع تكرار)."""
    from datetime import timedelta
    from src.core.models.base_models import (
        Setting, Correspondence, CorrespondenceAction, CorrespondenceStatus,
    )
    from src.core.models.hr_models import PointsTransaction
    from sqlalchemy import func

    enabled = _points_setting(session, "points.no_reply_enabled") == "1"
    # throttle: مرة كل دقيقتين كحد أقصى
    last_raw = _points_setting(session, "points.last_no_reply_check")
    now = datetime.utcnow()
    try:
        last = datetime.strptime(last_raw, "%Y-%m-%d %H:%M:%S") if last_raw else None
    except ValueError:
        last = None
    if last and (now - last).total_seconds() < 120:
        return 0
    _points_set_setting(session, "points.last_no_reply_check", now.strftime("%Y-%m-%d %H:%M:%S"))
    session.commit()
    if not enabled:
        return 0

    minutes = int(_points_setting_float(session, "points.no_reply_minutes") or 30)
    penalty = float(_points_setting_float(session, "points.no_reply_points") or 0)
    if minutes <= 0 or penalty <= 0:
        return 0
    cutoff = now - timedelta(minutes=minutes)

    terminal_codes = [s.id for s in session.query(CorrespondenceStatus).filter(
        CorrespondenceStatus.is_terminal == True).all()]
    sends = session.query(CorrespondenceAction).filter(
        CorrespondenceAction.action_type == "إرسال",
        CorrespondenceAction.to_employee_id.isnot(None),
        CorrespondenceAction.action_date <= cutoff,
    ).order_by(CorrespondenceAction.action_date.asc()).limit(200).all()

    created = 0
    for act in sends:
        corr = session.query(Correspondence).get(act.correspondence_id)
        if not corr or corr.is_deleted or corr.status_id in terminal_codes:
            continue
        replied = session.query(func.count(CorrespondenceAction.id)).filter(
            CorrespondenceAction.correspondence_id == act.correspondence_id,
            CorrespondenceAction.from_employee_id == act.to_employee_id,
            CorrespondenceAction.action_date > act.action_date,
        ).scalar() or 0
        if replied:
            continue
        user = session.query(User).filter(
            User.employee_id == act.to_employee_id,
            User.is_deleted == False,
        ).first()
        if not user:
            continue
        dup = session.query(PointsTransaction.id).filter(
            PointsTransaction.source == "message_no_reply",
            PointsTransaction.source_ref == str(act.id),
        ).first()
        if dup:
            continue
        pv = _points_setting_float(session, "points.point_value") or 1.0
        reason = (f"عدم الرد على الرسالة (مراسلة {corr.reference_number} - {corr.subject[:60]}) "
                  f"خلال {minutes} دقيقة")
        txn = PointsTransaction(
            user_id=user.id,
            txn_type="deduction",
            points=penalty,
            reason=reason,
            source="message_no_reply",
            source_ref=str(act.id),
            balance_after=round(_points_balance(session, user.id) - penalty, 2),
        )
        session.add(txn)
        session.flush()
        _points_notify(session, user.id, txn, pv)
        created += 1
    if created:
        session.commit()
    return created


@hr_bp.route("/points")
@login_required
def points_admin():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    import json as _json
    from src.core.models.hr_models import PointsProfile, PointsTransaction, PointsTemplate
    from src.core.models.base_models import Role
    from sqlalchemy import func as _func

    with get_web_session() as session:
        pv = _points_setting_float(session, "points.point_value") or 1.0
        users = session.query(User).filter(
            User.is_deleted == False
        ).order_by(User.full_name_ar.asc()).all()
        profiles = {p.user_id: p for p in session.query(PointsProfile).all()}
        balances = {u.id: _points_balance(session, u.id) for u in users}
        # v2.81: قوالب جاهزة (حسب الدور / طبيعة العمل) + قائمة الأدوار لنموذج الإضافة
        templates = session.query(PointsTemplate).filter(
            PointsTemplate.is_active == True
        ).order_by(PointsTemplate.created_at.desc()).all()
        roles = session.query(Role).order_by(Role.name_ar.asc()).all()
        templates_json = _json.dumps([{
            "i": t.id, "n": t.name_ar, "t": t.txn_type, "p": t.points, "r": t.reason,
            "role": t.role_id, "job": t.job_title,
        } for t in templates], ensure_ascii=False)

        month = request.args.get("month") or datetime.utcnow().strftime("%Y-%m")
        try:
            m_year, m_month = int(month[:4]), int(month[5:7])
            m_start = datetime(m_year, m_month, 1)
            m_end = datetime(m_year + 1, 1, 1) if m_month == 12 else datetime(m_year, m_month + 1, 1)
        except (ValueError, TypeError):
            month = datetime.utcnow().strftime("%Y-%m")
            m_start = datetime(datetime.utcnow().year, datetime.utcnow().month, 1)
            m_end = datetime(datetime.utcnow().year + 1, 1, 1) if datetime.utcnow().month == 12 else datetime(datetime.utcnow().year, datetime.utcnow().month + 1, 1)

        total_ded = float(session.query(_func.coalesce(_func.sum(PointsTransaction.points), 0.0)).filter(
            PointsTransaction.txn_type == "deduction").scalar() or 0)
        month_reward_rows = session.query(PointsTransaction).filter(
            PointsTransaction.txn_type == "reward",
            PointsTransaction.created_at >= m_start,
            PointsTransaction.created_at < m_end,
        ).all()
        month_reward_points = sum(t.points for t in month_reward_rows)
        total_balance_value = sum(balances.values()) * pv

        bonus_rows = [t for t in month_reward_rows if not t.settled_month]
        bonus_by_user = {}
        for t in bonus_rows:
            b = bonus_by_user.setdefault(t.user_id, {"points": 0.0, "count": 0})
            b["points"] += t.points
            b["count"] += 1
        user_names = {u.id: u.full_name_ar for u in users}
        bonus_report = [
            {"user_id": uid, "name": user_names.get(uid, uid), "points": round(v["points"], 2),
             "value": round(v["points"] * pv, 2), "count": v["count"]}
            for uid, v in bonus_by_user.items()
        ]
        bonus_report.sort(key=lambda r: -r["points"])

        latest_txns = session.query(PointsTransaction).order_by(
            PointsTransaction.created_at.desc()).limit(150).all()

        user_txns = {}
        for uid in balances:
            rows = session.query(PointsTransaction).filter(
                PointsTransaction.user_id == uid
            ).order_by(PointsTransaction.created_at.desc()).limit(30).all()
            user_txns[uid] = [{
                "d": t.created_at.strftime("%Y-%m-%d %H:%M") if t.created_at else "",
                "t": t.txn_type,
                "p": t.points,
                "r": t.reason,
                "b": t.balance_after,
                "s": t.source,
            } for t in rows]

        return render_template(
            "hr/points_admin.html",
            page_title="نظام نقاط الموظفين",
            users=users,
            profiles=profiles,
            balances=balances,
            point_value=pv,
            settings={
                "point_value": pv,
                "no_reply_enabled": _points_setting(session, "points.no_reply_enabled") == "1",
                "no_reply_minutes": _points_setting(session, "points.no_reply_minutes") or "30",
                "no_reply_points": _points_setting(session, "points.no_reply_points") or "5",
            },
            total_deductions=round(total_ded, 2),
            month=month,
            month_reward_points=round(month_reward_points, 2),
            month_reward_value=round(month_reward_points * pv, 2),
            total_balance_value=round(total_balance_value, 2),
            bonus_report=bonus_report,
            latest_txns=latest_txns,
            user_names=user_names,
            user_txns_json=_json.dumps(user_txns, ensure_ascii=False),
            templates=templates,
            roles=roles,
            templates_json=templates_json,
            role_names={r.id: (r.name_ar or r.name) for r in roles},
        )


@hr_bp.route("/points/my")
@login_required
def points_my():
    from src.core.models.hr_models import PointsProfile, PointsTransaction
    with get_web_session() as session:
        pv = _points_setting_float(session, "points.point_value") or 1.0
        balance = _points_balance(session, current_user.id)
        profile = session.query(PointsProfile).filter(
            PointsProfile.user_id == current_user.id).first()
        txns = session.query(PointsTransaction).filter(
            PointsTransaction.user_id == current_user.id
        ).order_by(PointsTransaction.created_at.desc()).all()
        month = datetime.utcnow().strftime("%Y-%m")
        month_pts = sum(t.points for t in txns
                        if t.txn_type == "reward" and t.created_at
                        and t.created_at.strftime("%Y-%m") == month)
        # v2.81: صفة الحساب ودوره وطبيعة عمله - تظهر في بطاقة الهوية أعلى «نقاطي»
        role = getattr(current_user, "role", None)
        dept = getattr(current_user, "department", None)
        emp_row = None
        if getattr(current_user, "employee_id", None):
            emp_row = session.get(Employee, current_user.employee_id)
        identity = {
            "full_name": current_user.full_name_ar,
            "username": current_user.username,
            "role": (role.name_ar or role.name) if role else None,
            "job_title": getattr(current_user, "job_title", None),
            "department": dept.name_ar if dept else None,
            "employee_number": emp_row.employee_number if emp_row else None,
        }
        return render_template(
            "hr/points_my.html",
            page_title="نقاطي",
            balance=balance,
            balance_value=round(balance * pv, 2),
            point_value=pv,
            profile=profile,
            salary_points=round((profile.salary or 0) / pv, 2) if profile and pv else 0,
            txns=txns,
            month_reward_points=round(month_pts, 2),
            month_reward_value=round(month_pts * pv, 2),
            identity=identity,
        )


@hr_bp.route("/points/settings", methods=["POST"])
@login_required
def points_settings_save():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    with get_web_session() as session:
        pv = float(request.form.get("point_value") or 0)
        if pv <= 0:
            flash("سعر النقطة يجب أن يكون أكبر من صفر", "danger")
            return redirect(url_for("hr.points_admin"))
        _points_set_setting(session, "points.point_value", pv)
        _points_set_setting(session, "points.no_reply_enabled",
                            "1" if request.form.get("no_reply_enabled") == "on" else "0")
        try:
            minutes = max(1, int(request.form.get("no_reply_minutes") or 30))
            penalty = max(0.0, float(request.form.get("no_reply_points") or 0))
        except ValueError:
            minutes, penalty = 30, 0
        _points_set_setting(session, "points.no_reply_minutes", minutes)
        _points_set_setting(session, "points.no_reply_points", penalty)
        session.commit()
        flash("تم حفظ إعدادات النظام بنجاح", "success")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/txn/add", methods=["POST"])
@login_required
def points_txn_add():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsProfile, PointsTransaction
    with get_web_session() as session:
        user_id = request.form.get("user_id") or ""
        txn_type = request.form.get("txn_type") or ""
        reason = (request.form.get("reason") or "").strip()
        try:
            points = float(request.form.get("points") or 0)
        except ValueError:
            points = 0
        user = session.query(User).filter(User.id == user_id, User.is_deleted == False).first()
        if not user:
            flash("يجب اختيار المستخدم", "danger")
            return redirect(url_for("hr.points_admin"))
        if txn_type not in ("deduction", "reward"):
            flash("نوع الحركة غير صحيح", "danger")
            return redirect(url_for("hr.points_admin"))
        if points <= 0:
            flash("عدد النقاط يجب أن يكون أكبر من صفر", "danger")
            return redirect(url_for("hr.points_admin"))
        if not reason:
            flash("يجب ذكر سبب الخصم/الإضافة", "danger")
            return redirect(url_for("hr.points_admin"))
        pv = _points_setting_float(session, "points.point_value") or 1.0
        current_balance = _points_balance(session, user.id)
        signed = points if txn_type == "reward" else -points
        txn = PointsTransaction(
            user_id=user.id,
            txn_type=txn_type,
            points=points,
            reason=reason,
            source="manual",
            balance_after=round(current_balance + signed, 2),
            created_by=current_user.id,
            created_by_name=current_user.full_name_ar,
        )
        session.add(txn)
        session.flush()
        _points_notify(session, user.id, txn, pv)
        session.commit()
        verb = "إضافة" if txn_type == "reward" else "خصم"
        flash(f"تم {verb} {points:g} نقطة لـ {user.full_name_ar} وإشعاره بالسبب", "success")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/txn/<txn_id>/edit", methods=["POST"])
@login_required
def points_txn_edit(txn_id):
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsTransaction
    with get_web_session() as session:
        txn = session.query(PointsTransaction).get(txn_id)
        if not txn:
            flash("حركة النقاط غير موجودة", "danger")
            return redirect(url_for("hr.points_admin"))
        txn_type = request.form.get("txn_type") or txn.txn_type
        reason = (request.form.get("reason") or "").strip()
        try:
            points = float(request.form.get("points") or 0)
        except ValueError:
            points = 0
        if txn_type not in ("deduction", "reward") or points <= 0 or not reason:
            flash("بيانات التعديل غير صحيحة (النوع/النقاط/السبب مطلوبة)", "danger")
            return redirect(url_for("hr.points_admin"))
        txn.txn_type = txn_type
        txn.points = points
        txn.reason = reason
        _points_recalc_balances(session, txn.user_id)
        session.commit()
        flash("تم تعديل الحركة وإعادة حساب الأرصدة", "success")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/txn/<txn_id>/delete", methods=["POST"])
@login_required
def points_txn_delete(txn_id):
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsTransaction
    with get_web_session() as session:
        txn = session.query(PointsTransaction).get(txn_id)
        if txn:
            uid = txn.user_id
            session.delete(txn)
            _points_recalc_balances(session, uid)
            session.commit()
            flash("تم حذف الحركة وإعادة حساب الأرصدة", "success")
        else:
            flash("الحركة غير موجودة", "danger")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/profile", methods=["POST"])
@login_required
def points_profile_save():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsProfile
    with get_web_session() as session:
        user_id = request.form.get("user_id") or ""
        try:
            salary = max(0.0, float(request.form.get("salary") or 0))
        except ValueError:
            salary = 0
        user = session.query(User).filter(User.id == user_id, User.is_deleted == False).first()
        if not user:
            flash("المستخدم غير موجود", "danger")
            return redirect(url_for("hr.points_admin"))
        profile = session.query(PointsProfile).filter(PointsProfile.user_id == user_id).first()
        if profile:
            profile.salary = salary
        else:
            session.add(PointsProfile(user_id=user_id, salary=salary))
        session.commit()
        pv = _points_setting_float(session, "points.point_value") or 1.0
        flash(f"تم حفظ مرتب {user.full_name_ar}: {salary:,.2f} د.ل (= {salary / pv:,.2f} نقطة)", "success")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/bonus/close", methods=["POST"])
@login_required
def points_bonus_close():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsTransaction
    with get_web_session() as session:
        month = request.form.get("month") or datetime.utcnow().strftime("%Y-%m")
        try:
            m_year, m_month = int(month[:4]), int(month[5:7])
            m_start = datetime(m_year, m_month, 1)
            m_end = datetime(m_year + 1, 1, 1) if m_month == 12 else datetime(m_year, m_month + 1, 1)
        except (ValueError, TypeError):
            flash("شهر غير صحيح", "danger")
            return redirect(url_for("hr.points_admin"))
        rows = session.query(PointsTransaction).filter(
            PointsTransaction.txn_type == "reward",
            PointsTransaction.created_at >= m_start,
            PointsTransaction.created_at < m_end,
            PointsTransaction.settled_month.is_(None),
        ).all()
        pv = _points_setting_float(session, "points.point_value") or 1.0
        total_pts = sum(t.points for t in rows)
        for t in rows:
            t.settled_month = month
        session.commit()
        flash(f"تم احتساب مكافآت شهر {month}: {len(rows)} حركة | "
              f"{total_pts:g} نقطة = {total_pts * pv:,.2f} د.ل (أُغلقت للترحيل)", "success")
    return redirect(url_for("hr.points_admin") + f"?month={month}")


# ---------------------------------------------------------------
# v2.81: قوالب النقاط الجاهزة (حسب الدور / طبيعة العمل)
# ---------------------------------------------------------------

@hr_bp.route("/points/templates/add", methods=["POST"])
@login_required
def points_templates_add():
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsTemplate
    with get_web_session() as session:
        name_ar = (request.form.get("name_ar") or "").strip()
        reason = (request.form.get("reason") or "").strip()
        txn_type = request.form.get("txn_type") or ""
        try:
            points = float(request.form.get("points") or 0)
        except ValueError:
            points = 0
        role_id = (request.form.get("role_id") or "").strip() or None
        job_title = (request.form.get("job_title") or "").strip() or None
        if not name_ar:
            flash("اسم القالب مطلوب", "danger")
            return redirect(url_for("hr.points_admin"))
        if txn_type not in ("deduction", "reward"):
            flash("نوع القالب غير صحيح", "danger")
            return redirect(url_for("hr.points_admin"))
        if points <= 0:
            flash("عدد نقاط القالب يجب أن يكون أكبر من صفر", "danger")
            return redirect(url_for("hr.points_admin"))
        if not reason:
            flash("سبب القالب مطلوب (يظهر للموظف)", "danger")
            return redirect(url_for("hr.points_admin"))
        if role_id:
            from src.core.models.base_models import Role
            if not session.get(Role, role_id):
                flash("الدور المحدد غير موجود", "danger")
                return redirect(url_for("hr.points_admin"))
        session.add(PointsTemplate(
            name_ar=name_ar, role_id=role_id, job_title=job_title,
            txn_type=txn_type, points=points, reason=reason,
        ))
        session.commit()
        scope = "للجميع"
        if role_id:
            from src.core.models.base_models import Role
            r = session.get(Role, role_id)
            scope = f"لدور «{r.name_ar or r.name}»" if r else "لدور محدد"
        elif job_title:
            scope = f"لوظيفة تحتوي «{job_title}»"
        flash(f"تم حفظ القالب «{name_ar}» ({scope})", "success")
    return redirect(url_for("hr.points_admin"))


@hr_bp.route("/points/templates/<tid>/delete", methods=["POST"])
@login_required
def points_template_delete(tid):
    if not _points_require_admin():
        return redirect(url_for("hr.hr_dashboard"))
    from src.core.models.hr_models import PointsTemplate
    with get_web_session() as session:
        t = session.get(PointsTemplate, tid)
        if t:
            session.delete(t)
            session.commit()
            flash("تم حذف القالب", "success")
        else:
            flash("القالب غير موجود", "danger")
    return redirect(url_for("hr.points_admin"))

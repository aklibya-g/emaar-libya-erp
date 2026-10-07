# -*- coding: utf-8 -*-
"""تقرير اليومية — كشف الأعمال المنجزة للموظف خلال يوم عمله (v2.98)."""
from __future__ import annotations

import json
from datetime import datetime, date, timedelta

from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_required, current_user
from sqlalchemy import or_

from src.core.database.connection import get_web_session
from src.core.models.base_models import AuditLog, DailyReport, Notification, User

daily_bp = Blueprint("daily", __name__, url_prefix="/daily-work")

# ============================================================
# خرائط التسمية
# ============================================================

TABLE_LABELS = {
    "marketing_contracts": "عقد",
    "marketing_work_orders": "أمر تشغيل",
    "marketing_clients": "عميل / جهة",
    "marketing_work_order_annexes": "ملحق أمر تشغيل",
    "marketing_work_order_buses": "حافلة أمر التشغيل",
    "marketing_trips": "رحلة تسويقية",
    "marketing_school_driver_entitlements": "مستحق سائق مدارس",
    "contracts": "عقد قديم",
    "drivers": "سائق",
    "driver_contracts": "عقد سائق",
    "driver_licenses": "رخصة سائق",
    "driver_documents": "مستند سائق",
    "driver_trips": "رحلة سائق",
    "driver_payouts": "دفعة سائق",
    "driver_suspensions": "إيقاف سائق",
    "driver_attendance_records": "حضور سائق",
    "driver_approval_messages": "رسالة اعتماد سائق",
    "vehicles": "سيارة",
    "vehicle_types": "نوع سيارة",
    "vehicle_maintenance": "صيانة سيارة",
    "vehicle_expenses": "مصروف سيارة",
    "vehicle_fuel": "تعبئة وقود",
    "vehicle_stoppages": "توقف سيارة",
    "vehicle_breakdowns": "عطل سيارة",
    "vehicle_documents": "مستند سيارة",
    "employees": "موظف",
    "employee_leaves": "إجازة موظف",
    "employee_loans": "سلفة موظف",
    "employee_loan_payments": "دفعة سلفة",
    "employee_evaluations": "تقييم موظف",
    "employee_documents": "مستند موظف",
    "leave_requests": "طلب إجازة",
    "overtime_requests": "طلب عمل إضافي",
    "attendance_approvals": "اعتماد حضور",
    "attendance_records": "سجل حضور",
    "disciplinary_actions": "إجراء تأديبي",
    "promotions": "ترقية",
    "transfers": "نقل",
    "terminations": "إنهاء خدمة",
    "work_shifts": "وردية",
    "shift_assignments": "تكليف وردية",
    "holidays": "عطلة رسمية",
    "users": "مستخدم",
    "roles": "دور صلاحيات",
    "departments": "قسم",
    "positions": "منصب",
    "companies": "شركة",
    "cities": "مدينة",
    "correspondence": "مراسلة واردة",
    "correspondence_actions": "إجراء مراسلة",
    "customers": "عميل",
    "customer_interactions": "تفاعل عميل",
    "suppliers": "مورّد",
    "purchase_requests": "طلب شراء",
    "purchase_request_lines": "بند طلب شراء",
    "items": "صنف",
    "item_categories": "تصنيف صنف",
    "stock_transactions": "حركة مخزون",
    "warehouses": "مستودع",
    "maintenance_requests": "طلب صيانة",
    "maintenance_logs": "سجل صيانة",
    "maintenance_schedules": "جدولة صيانة",
    "maintenance_items": "بند صيانة",
    "executive_meetings": "اجتماع مدير تنفيذي",
    "financial_claims": "مطالبة مالية",
    "payment_receipts": "سند قبض",
    "alerts": "تنبيه",
    "settings": "إعداد",
    "document_categories": "تصنيف مستند",
    "document_templates": "قالب مستند",
    "generated_documents": "مستند مُنشأ",
    "approval_marks": "علامة اعتماد",
    "approval_steps": "خطوة اعتماد",
    "print_logs": "سجل طباعة",
    "notifications": "إشعار",
    "deleted_items": "قيد سلة المحذوفات",
}

FIELD_LABELS = {
    "title": "العنوان",
    "name_ar": "الاسم",
    "name": "الاسم",
    "full_name_ar": "الاسم",
    "contract_number": "رقم العقد",
    "order_number": "رقم أمر التشغيل",
    "client_number": "رقم العميل",
    "employee_number": "رقم الموظف",
    "driver_number": "رقم السائق",
    "plate_number": "رقم اللوحة",
    "start_date": "تاريخ البداية",
    "end_date": "تاريخ النهاية",
    "due_date": "تاريخ الاستحقاق",
    "total_value": "القيمة",
    "amount": "المبلغ",
    "bus_count": "عدد الحافلات",
    "status": "الحالة",
    "description": "الوصف",
    "notes": "الملاحظات",
    "phone": "الهاتف",
    "address": "العنوان",
    "client_id": "العميل",
    "employee_id": "الموظف",
    "role_id": "الدور",
    "department_id": "القسم",
    "is_active": "مفعّل",
    "is_deleted": "محذوف",
    "activity_type": "نوع الخدمة",
    "amendment_description": "وصف التعديل",
    "amendment_value": "قيمة التعديل",
    "amendment_bus_count": "حافلات التعديل",
    "responsible_name": "المسؤول",
    "entity_address": "عنوان الجهة",
    "is_draft": "مسودة",
    "final_value": "القيمة النهائية",
    "pricing_mode": "وضع التسعير",
    "trip_type": "نوع الرحلة",
    "destination": "الوجهة",
    "departure_date": "تاريخ الخروج",
    "return_date": "تاريخ العودة",
}

ACTION_LABELS = {"insert": "إضافة", "update": "تعديل", "delete": "حذف"}

MODULE_LABELS = {
    "marketing": "التسويق التجاري",
    "drivers": "إدارة السائقين",
    "driver_hr": "ملفات السائقين",
    "vehicles": "السيارات",
    "hr": "الموارد البشرية",
    "finance": "المالية",
    "movement": "الحركة",
    "maintenance": "الصيانة",
    "employees": "الموظفون",
    "users": "المستخدمون",
    "correspondence": "المراسلات",
    "warehouses": "المستودعات",
    "departments": "الأقسام",
    "settings": "الإعدادات",
    "reports": "التقارير",
    "recycle": "سلة المحذوفات",
    "approvals": "الاعتمادات",
    "systemlog": "سجل النظام",
    "printlogs": "سجل الطباعة",
    "design_lab": "مختبر التصميم",
    "customers": "العملاء",
    "dashboard": "لوحة التحكم",
    "daily": "تقرير اليومية",
    "auth": "الدخول",
    "web": "عام",
}

# entity_type → (endpoint, اسم معامل المعرّف) — تحقق منها من المسارات القائمة
ENTITY_LINKS = {
    "marketing_contracts": ("marketing.contract_detail", "contract_id"),
    "marketing_work_orders": ("marketing.work_order_detail", "order_id"),
    "marketing_clients": ("marketing.client_edit", "client_id"),
    "drivers": ("drivers.drivers_detail", "id"),
    "vehicles": ("vehicles.vehicle_detail", "id"),
    "employees": ("employees.employees_detail", "id"),
    "financial_claims": ("finance.claim_detail", "claim_id"),
}

MODULE_HOME = {
    "marketing": "marketing.dashboard",
    "drivers": "drivers.drivers_list",
    "driver_hr": "driver_hr.driver_list",
    "vehicles": "vehicles.vehicle_dashboard",
    "hr": "hr.hr_dashboard",
    "finance": "finance.finance_dashboard",
    "movement": "movement.movement_dashboard",
    "maintenance": "maintenance.dashboard",
    "employees": "employees.employees_list",
    "users": "users.users_list",
    "correspondence": "correspondence.correspondence_list",
    "warehouses": "warehouses.warehouses_dashboard",
    "customers": "customers.customers_list",
    "dashboard": "dashboard.dashboard_view",
}

AR_DAYS = ["الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد"]
AR_MONTHS = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

MANAGER_KEYWORDS = ["admin", "super", "general manager", "مدير", "نظام", "عام"]


# ============================================================
# أدوات مساعدة
# ============================================================

def _is_manager(user) -> bool:
    if getattr(user, "username", None) == "admin":
        return True
    role = getattr(user, "role", None)
    if role:
        role_name = (getattr(role, "name", "") or "") + " " + (getattr(role, "name_ar", "") or "")
        role_name = role_name.lower()
        for kw in MANAGER_KEYWORDS:
            if kw.lower() in role_name:
                return True
    return False


def _filters():
    scope = (request.values.get("scope") or "day").strip()
    if scope not in ("day", "month", "year"):
        scope = "day"
    d_val = (request.values.get("d") or "").strip()
    m_val = (request.values.get("m") or "").strip()
    y_val = (request.values.get("y") or "").strip()
    q = (request.values.get("q") or "").strip()[:100]
    user = (request.values.get("user") or "").strip()
    today = date.today()
    if scope == "day":
        value = d_val
        try:
            value = date.fromisoformat(value).isoformat()
        except (ValueError, TypeError):
            value = today.isoformat()
    elif scope == "month":
        value = m_val
        try:
            datetime.strptime(value, "%Y-%m")
        except (ValueError, TypeError):
            value = today.strftime("%Y-%m")
    else:
        value = y_val
        if not (value.isdigit() and len(value) == 4):
            value = str(today.year)
    return scope, value, q, user


def _target_url(a) -> str | None:
    link = ENTITY_LINKS.get(a.entity_type or "")
    if link and a.entity_id:
        endpoint, param = link
        try:
            return url_for(endpoint, **{param: a.entity_id})
        except Exception:
            pass
    path = a.request_path or ""
    if path.startswith("/") and not path.startswith("//"):
        return path
    home = MODULE_HOME.get(a.module or "")
    if home:
        try:
            return url_for(home)
        except Exception:
            pass
    return None


def _fields_of(a) -> list[str]:
    keys = set()
    for raw in (a.new_values, a.old_values):
        if not raw:
            continue
        try:
            keys |= set(json.loads(raw).keys())
        except Exception:
            pass
    keys -= {"updated_at", "created_at"}  # أختام الوقت ليست تغييراً إدارياً
    return [FIELD_LABELS.get(k, k) for k in sorted(keys)]


def _row(a) -> dict:
    action_ar = ACTION_LABELS.get(a.action, a.action)
    entity_ar = TABLE_LABELS.get(a.entity_type or "", a.entity_type or "-")
    label = (a.entity_label or "").strip()
    fields = _fields_of(a)
    if a.action == "insert":
        purpose = f"إضافة {entity_ar}" + (f": {label}" if label else "")
    elif a.action == "delete":
        purpose = f"حذف {entity_ar}" + (f": {label}" if label else "")
    else:
        purpose = f"تعديل {entity_ar}" + (f": {label}" if label else "")
    return {
        "time": a.timestamp.strftime("%H:%M"),
        "date": a.timestamp.strftime("%Y-%m-%d"),
        "action": a.action,
        "action_ar": action_ar,
        "entity_ar": entity_ar,
        "label": label,
        "purpose": purpose,
        "details": "، ".join(fields) if (a.action == "update" and fields) else "",
        "module_ar": MODULE_LABELS.get(a.module or "", a.module or "-"),
        "username": a.username or "-",
        "url": _target_url(a),
        "ip": a.ip_address or "",
    }


def _query_rows(scope, value, q, user_param):
    """إرجاع (صفوف جاهزة للعرض، قائمة السجلات الخام)."""
    session = get_web_session()
    qa = session.query(AuditLog)
    # جلسات الدخول تُسجَّل يدوياً في auth.py لغرض سجل النظام — ليست عملاً إدارياً
    qa = qa.filter(AuditLog.entity_type != "user_session")
    if scope == "day":
        d0 = datetime.strptime(value, "%Y-%m-%d")
        qa = qa.filter(AuditLog.timestamp >= d0,
                       AuditLog.timestamp < d0 + timedelta(days=1))
    elif scope == "month":
        y, m = int(value[:4]), int(value[5:7])
        d0 = datetime(y, m, 1)
        d1 = datetime(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
        qa = qa.filter(AuditLog.timestamp >= d0, AuditLog.timestamp < d1)
    else:
        y = int(value)
        qa = qa.filter(AuditLog.timestamp >= datetime(y, 1, 1),
                       AuditLog.timestamp < datetime(y + 1, 1, 1))
    target_user = _resolve_user(user_param)
    if target_user == "__all__":
        pass
    elif target_user:
        qa = qa.filter(AuditLog.user_id == target_user)
    if q:
        like = f"%{q}%"
        qa = qa.filter(or_(
            AuditLog.entity_label.like(like),
            AuditLog.username.like(like),
            AuditLog.module.like(like),
            AuditLog.entity_type.like(like),
            AuditLog.new_values.like(like),
            AuditLog.old_values.like(like),
        ))
    audits = qa.order_by(AuditLog.timestamp.asc(), AuditLog.id.asc()).all()
    return [_row(a) for a in audits], audits


def _resolve_user(user_param) -> str:
    """إرجاع معرّف المستخدم، أو '__all__' للجميع (مدير فقط)، أو معرّفي افتراضياً."""
    me = current_user.get_id()
    if not user_param or user_param == me:
        return me
    if user_param == "__all__":
        return "__all__" if current_user.is_admin else me
    if current_user.is_admin:
        return user_param
    return me


def _stats(rows) -> dict:
    return {
        "total": len(rows),
        "insert": sum(1 for r in rows if r["action"] == "insert"),
        "update": sum(1 for r in rows if r["action"] == "update"),
        "delete": sum(1 for r in rows if r["action"] == "delete"),
    }


def _scope_label(scope, value) -> str:
    if scope == "day":
        try:
            d = date.fromisoformat(value)
            return f"{AR_DAYS[d.isoweekday() - 1]} {d.day} {AR_MONTHS[d.month - 1]} {d.year}"
        except Exception:
            return value
    if scope == "month":
        try:
            y, m = int(value[:4]), int(value[5:7])
            return f"{AR_MONTHS[m - 1]} {y}"
        except Exception:
            return value
    return f"عام {value}"


def _current_user_row():
    session = get_web_session()
    return session.query(User).filter(User.id == current_user.get_id()).first()


# ============================================================
# المسارات
# ============================================================

@daily_bp.route("/")
@login_required
def index():
    scope, value, q, user = _filters()
    if user == "__all__" and not current_user.is_admin:
        flash("عرض كل الموظفين متاح للمدير فقط", "danger")
        user = ""
    rows, audits = _query_rows(scope, value, q, user)
    stats = _stats(rows)

    session = get_web_session()
    users_opts = []
    if current_user.is_admin:
        users_opts = session.query(User).order_by(User.username).all()

    sent_q = session.query(DailyReport)
    if not current_user.is_admin:
        sent_q = sent_q.filter(DailyReport.sender_id == current_user.get_id())
    sent_reports = sent_q.order_by(DailyReport.created_at.desc()).limit(30).all()

    return render_template(
        "daily/index.html",
        page_title="تقرير اليومية",
        scope=scope, value=value, q=q, user=user,
        rows=rows, stats=stats,
        scope_label=_scope_label(scope, value),
        users_opts=users_opts, sent_reports=sent_reports,
        today=date.today().isoformat(),
    )


@daily_bp.route("/print")
@login_required
def print_report():
    scope, value, q, user = _filters()
    if user == "__all__" and not current_user.is_admin:
        user = ""
    rows, _ = _query_rows(scope, value, q, user)
    stats = _stats(rows)
    u = _current_user_row()
    return render_template(
        "daily/print.html",
        rows=rows, stats=stats,
        scope=scope, value=value,
        scope_label=_scope_label(scope, value),
        employee=u, is_snapshot=False,
        generated_at=datetime.now(),
    )


@daily_bp.route("/send", methods=["POST"])
@login_required
def send_report():
    # يُرسل الموظف يوميته هو دائماً (لا يُرسل عن غيره)
    scope, value, q, _user = _filters()
    rows, _ = _query_rows(scope, value, q, "")
    stats = _stats(rows)
    params = {"scope": scope}
    if scope == "day":
        params["d"] = value
    elif scope == "month":
        params["m"] = value
    else:
        params["y"] = value
    if q:
        params["q"] = q
    if not rows:
        flash("لا توجد أعمال مسجلة في هذا النطاق لإرسالها", "warning")
        return redirect(url_for("daily.index", **params))

    sender_name = current_user.full_name_ar or current_user.username
    report = DailyReport(
        sender_id=current_user.get_id(),
        sender_name=sender_name,
        report_date=date.today(),
        scope=scope,
        scope_value=value,
        total_count=stats["total"],
        insert_count=stats["insert"],
        update_count=stats["update"],
        delete_count=stats["delete"],
        entries_json=json.dumps(rows, ensure_ascii=False),
    )
    session = get_web_session()
    session.add(report)
    session.flush()

    managers = [u for u in session.query(User).all()
                if _is_manager(u) and u.id != current_user.get_id()]
    title = f"تقرير يومية العمل: {sender_name} — {_scope_label(scope, value)}"
    message = (f"أرسل {sender_name} تقرير عمله ({_scope_label(scope, value)}) "
               f"ويضم {stats['total']} عملية: "
               f"إضافة {stats['insert']}، تعديل {stats['update']}، حذف {stats['delete']}.")
    for m in managers:
        session.add(Notification(
            user_id=m.id,
            title=title,
            message=message,
            notification_type="daily_report",
            reference_id=report.id,
            reference_type="daily_report",
        ))
    session.commit()

    if managers:
        flash(f"تم إرسال تقرير اليومية إلى {len(managers)} من المديرين", "success")
    else:
        flash("تم حفظ التقرير — لا يوجد مدير آخر لإرساله إليه", "warning")
    return redirect(url_for("daily.index", **params))


@daily_bp.route("/sent/<report_id>")
@login_required
def sent_view(report_id):
    session = get_web_session()
    report = session.query(DailyReport).filter(DailyReport.id == report_id).first()
    if not report:
        flash("التقرير غير موجود", "danger")
        return redirect(url_for("daily.index"))
    if report.sender_id != current_user.get_id() and not current_user.is_admin:
        flash("لا يمكنك الاطلاع على تقرير موظف آخر", "danger")
        return redirect(url_for("daily.index"))
    try:
        rows = json.loads(report.entries_json or "[]")
    except Exception:
        rows = []
    return render_template(
        "daily/sent_view.html",
        page_title="تقرير يومية مُرسل",
        report=report, rows=rows,
        scope_label=_scope_label(report.scope, report.scope_value or ""),
    )


@daily_bp.route("/sent/<report_id>/print")
@login_required
def sent_print(report_id):
    session = get_web_session()
    report = session.query(DailyReport).filter(DailyReport.id == report_id).first()
    if not report or (report.sender_id != current_user.get_id() and not current_user.is_admin):
        flash("التقرير غير موجود أو لا تملك صلاحية", "danger")
        return redirect(url_for("daily.index"))
    try:
        rows = json.loads(report.entries_json or "[]")
    except Exception:
        rows = []
    emp = session.query(User).filter(User.id == report.sender_id).first()
    return render_template(
        "daily/print.html",
        rows=rows,
        stats={"total": report.total_count, "insert": report.insert_count,
               "update": report.update_count, "delete": report.delete_count},
        scope=report.scope, value=report.scope_value or "",
        scope_label=_scope_label(report.scope, report.scope_value or ""),
        employee=emp, is_snapshot=True,
        generated_at=report.created_at,
    )

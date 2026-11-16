"""سجل تقارير الطباعة (v2.63)
التقاط كل طباعة فعلية للصفحات (beforeprint من المتصفح) وكل تنزيل PDF
(من خلال after_request في app.py)، مع الحساب الذي طبعها والوقت،
وإعادة الفتح/إعادة الطباعة من صفحة السجل.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import Blueprint, render_template, request, jsonify, redirect, url_for, flash
from flask_login import login_required, current_user

from src.core.database.connection import get_web_session
from src.core.models import PrintLog

printlogs_bp = Blueprint("printlogs", __name__, url_prefix="/print-logs")

MONTHS_AR = ["يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو",
             "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر"]

MODULE_AR = {
    "hr": "الشؤون الإدارية",
    "marketing": "التسويق التجاري",
    "finance": "المالية",
    "movement": "الحركة",
    "correspondence": "المراسلات",
    "reports": "التقارير",
    "vehicles": "المركبات",
    "maintenance": "الصيانة",
    "warehouses": "المخازن",
    "employees": "الموظفون",
    "drivers": "السائقون",
    "driver_hr": "شؤون السائقين",
    "driver-hr": "شؤون السائقين",
    "users": "المستخدمون",
    "settings": "الإعدادات",
    "dashboard": "لوحة التحكم",
    "approvals": "الاعتمادات",
    "printlogs": "سجل الطباعة",
    "print-logs": "سجل الطباعة",
    "system-log": "سجل النظام",
    "design-lab": "مختبر التصميم",
    "customers": "العملاء",
    "departments": "الأقسام",
    "recycle": "سلة المحذوفات",
    "design_lab": "مختبر التصميم",
}

DEDUP_SECONDS = 5


def _strip_autoprint(url: str) -> str:
    """إزالة معامل autoprint من الرابط قبل حفظه (وإلا فتح «عرض» سيطبع تلقائياً)."""
    if "autoprint=" not in url:
        return url
    base, _, query = url.partition("?")
    if not query:
        return url
    frag = ""
    if "#" in query:
        query, _, frag = query.partition("#")
        frag = "#" + frag
    keep = [p for p in query.split("&") if p and not p.startswith("autoprint=")]
    return base + (("?" + "&".join(keep)) if keep else "") + frag


def _module_of(url: str) -> str:
    path = url.split("?", 1)[0].strip("/")
    return path.split("/", 1)[0] if path else ""


def _record(session, *, title, url, kind, user, contract_id=None, document_type=None, department_name=None, document_version=None) -> bool:
    """إدراج صف في السجل مع منع التكرار خلال 5 ثوانٍ لنفس الرابط/الحساب."""
    url = _strip_autoprint(str(url or "").strip())[:1000]
    title = str(title or "").strip()[:300] or url
    if not url.startswith("/") or url.startswith("//"):
        return False
    cutoff = datetime.utcnow() - timedelta(seconds=DEDUP_SECONDS)
    recent = (session.query(PrintLog)
              .filter(PrintLog.user_id == user.get_id(),
                      PrintLog.url == url,
                      PrintLog.printed_at >= cutoff)
              .first())
    if recent is not None:
        return False
    session.add(PrintLog(
        title_ar=title,
        url=url,
        kind=kind,
        module=_module_of(url) or None,
        user_id=user.get_id(),
        username=getattr(user, "username", None),
        contract_id=contract_id,
        document_type=document_type,
        department_name=department_name,
        document_version=document_version,
    ))
    session.commit()
    return True


def record_pdf(req, resp, user) -> None:
    """استدعاء من after_request في app.py عند تنزيل ملف PDF."""
    try:
        cd = resp.headers.get("Content-Disposition") or ""
        fname = cd.split("filename=", 1)[1].strip().strip('"') if "filename=" in cd else ""
        url = req.path + (("?" + req.query_string.decode("utf-8", "ignore")) if req.query_string else "")
        session = get_web_session()
        _record(session, title=_pdf_title(req, fname), url=url, kind="pdf", user=user)
    except Exception:
        try:
            get_web_session().rollback()
        except Exception:
            pass


def _pdf_title(req, fname: str) -> str:
    """عنوان عربي حي لملف PDF حسب مصدره."""
    ep = req.endpoint or ""
    try:
        if ep == "hr.attendance_report_pdf":
            ptype = "السائقين" if req.args.get("person_type") == "drivers" else "الموظفين"
            title = f"كشف الحضور — {ptype}"
            m = req.args.get("month", "")
            if m.isdigit() and 1 <= int(m) <= 12:
                y = req.args.get("year") or str(datetime.now().year)
                title += f" — {MONTHS_AR[int(m) - 1]} {y}"
            return title
        if ep == "marketing.school_drivers_pdf":
            m_raw = req.args.get("month") or str(datetime.now().month)
            m = int(m_raw) if m_raw.isdigit() and 1 <= int(m_raw) <= 12 else datetime.now().month
            y = req.args.get("year") or str(datetime.now().year)
            return f"كشف المستحقات الشهرية للسائقين — {MONTHS_AR[m - 1]} {y}"
        if ep == "correspondence.correspondence_pdf":
            from src.core.models import Correspondence
            cid = (req.view_args or {}).get("id")
            cor = get_web_session().query(Correspondence).filter(Correspondence.id == cid).first()
            if cor is not None:
                return f"مراسلة {cor.reference_number}"
        if fname and fname.lower().endswith(".pdf"):
            return fname.rsplit(".", 1)[0]
    except Exception:
        pass
    return "تقرير PDF"


def _sidebar_perms(user_id):
    from src.core.models import UserSidebarPermission
    return {sp.module_name: sp for sp in
            (get_web_session().query(UserSidebarPermission)
             .filter(UserSidebarPermission.user_id == user_id).all())}


@printlogs_bp.route("/record", methods=["POST"])
@login_required
def record():
    data = request.get_json(silent=True) or {}
    kind = "pdf" if str(data.get("kind") or "") == "pdf" else "page"
    session = None
    try:
        session = get_web_session()
        ok = _record(session,
                     title=str(data.get("title") or ""),
                     url=str(data.get("url") or ""),
                     kind=kind,
                     user=current_user,
                     contract_id=data.get("contract_id"),
                     document_type=data.get("document_type"),
                     department_name=data.get("department_name"),
                     document_version=data.get("document_version"))
    except Exception:
        try:
            if session is not None:
                session.rollback()
        except Exception:
            pass
        return jsonify({"ok": False}), 500
    return jsonify({"ok": True, "recorded": ok})


@printlogs_bp.route("/")
@login_required
def index():
    rows = _sidebar_perms(current_user.id)
    sp_view = rows.get("printlogs")
    sp_open = rows.get("printlogs_open")
    is_admin = bool(current_user.is_admin)
    # الافتراضي: الجميع يرى السجل ما لم تُلغَ الصلاحية صراحةً (إلا المدير دائماً)
    can_view = is_admin or sp_view is None or bool(sp_view.can_view)
    can_open = is_admin or sp_open is None or bool(sp_open.can_view)
    if not can_view:
        flash("لا تملك صلاحية رؤية سجل تقارير الطباعة", "warning")
        return redirect(url_for("dashboard.dashboard_view"))

    session = get_web_session()
    now = datetime.utcnow()

    user_filter = request.args.get("user", "").strip()
    days = request.args.get("days", "30").strip()
    kind_filter = request.args.get("kind", "").strip()
    search = request.args.get("q", "").strip()
    try:
        days_n = max(1, min(365, int(days)))
    except ValueError:
        days_n = 30
    since = now - timedelta(days=days_n)

    q = session.query(PrintLog).filter(PrintLog.printed_at >= since)
    if user_filter:
        q = q.filter(PrintLog.user_id == user_filter)
    if kind_filter in ("page", "pdf"):
        q = q.filter(PrintLog.kind == kind_filter)
    if search:
        q = q.filter(PrintLog.title_ar.contains(search))
    entries = q.order_by(PrintLog.printed_at.desc()).limit(300).all()

    user_ids = {e.user_id for e in entries if e.user_id}
    names = {}
    usernames = {}
    roles = {}
    if user_ids:
        from src.core.models import User
        for u in session.query(User).filter(User.id.in_(user_ids)).all():
            names[u.id] = u.full_name_ar or u.username
            usernames[u.id] = u.username
            roles[u.id] = u.job_title or (u.role.name_ar if u.role else None) or "مستخدم النظام"

    from src.core.models import User
    users = session.query(User).filter(User.is_deleted == False).order_by(User.full_name_ar).all()

    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    today_count = session.query(PrintLog).filter(PrintLog.printed_at >= day_start).count()
    week_count = session.query(PrintLog).filter(PrintLog.printed_at >= now - timedelta(days=7)).count()
    total_count = session.query(PrintLog).count()

    return render_template(
        "print_logs.html",
        entries=entries,
        names=names,
        usernames=usernames,
        roles=roles,
        users=users,
        user_filter=user_filter,
        days=str(days_n),
        kind_filter=kind_filter,
        search=search,
        can_open=can_open,
        module_ar=MODULE_AR,
        today_count=today_count,
        week_count=week_count,
        total_count=total_count,
        now=now,
    )

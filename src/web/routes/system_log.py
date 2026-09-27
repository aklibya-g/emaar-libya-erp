"""سجل النظام: المتصلون الآن + الدخول/الخروج + التعديلات (للمدير)."""
from __future__ import annotations

from datetime import datetime, timedelta

from flask import Blueprint, render_template, request, jsonify, g
from flask_login import login_required, current_user

from src.core.database.connection import get_web_session

systemlog_bp = Blueprint("systemlog", __name__, url_prefix="/systemlog")

ONLINE_WINDOW = 90  # ثانية: يُعتبر المستخدم متصلًا إذا كان آخر نشاط خلالها


def _require_admin():
    if not current_user.is_authenticated:
        return False
    try:
        from src.web.app import user_is_admin
        return bool(user_is_admin(current_user))
    except Exception:
        return False


# ---------------------------------------------------------------
# APIs (لكل المستخدمين المصادَقين)
# ---------------------------------------------------------------

@systemlog_bp.route("/api/ping")
@login_required
def api_ping():
    """نبض البقاء — يحدّث last_seen_at ويُرجع عدّاد المتصلين."""
    from src.core.models.base_models import UserSession
    session = get_web_session()
    now = datetime.utcnow()
    try:
        us = (session.query(UserSession)
              .filter(UserSession.user_id == current_user.id,
                      UserSession.logout_at.is_(None))
              .order_by(UserSession.login_at.desc()).first())
        if us is not None:
            us.last_seen_at = now
            session.commit()
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
    return jsonify(_online_payload(now))


def _online_rows(now=None):
    from src.core.models.base_models import UserSession, User
    now = now or datetime.utcnow()
    cutoff = now - timedelta(seconds=ONLINE_WINDOW)
    session = get_web_session()
    rows = (session.query(UserSession, User)
            .join(User, UserSession.user_id == User.id)
            .filter(UserSession.last_seen_at >= cutoff,
                    UserSession.logout_at.is_(None),
                    User.is_deleted == False)
            .order_by(UserSession.last_seen_at.desc())
            .all())
    seen = set()
    out = []
    for us, user in rows:
        if user.id in seen:
            continue
        seen.add(user.id)
        out.append({
            "id": user.id,
            "name": user.full_name_ar or user.username,
            "role": (user.role.name_ar if user.role else "") or "",
            "dept": (user.department.name_ar if user.department else "") or "",
            "initial": (user.full_name_ar or user.username or "U")[0],
            "login_at": us.login_at.strftime("%H:%M") if us.login_at else "",
            "last_seen": us.last_seen_at.strftime("%H:%M:%S") if us.last_seen_at else "",
            "ip": us.ip_address or "",
            "agent": us.user_agent or "",
            "is_me": user.id == current_user.id,
        })
    return out


def _online_payload(now=None):
    rows = _online_rows(now)
    return {"count": len(rows), "online": rows}


@systemlog_bp.route("/api/online")
@login_required
def api_online():
    return jsonify(_online_payload())


# ---------------------------------------------------------------
# صفحة السجل (للمدير فقط)
# ---------------------------------------------------------------

@systemlog_bp.route("/")
@login_required
def index():
    if not _require_admin():
        flash_msg = "هذه الصفحة متاحة لمدير النظام فقط"
        from flask import flash
        flash(flash_msg, "warning")
        from flask import redirect, url_for
        return redirect(url_for("dashboard.dashboard_view"))

    from src.core.models.base_models import UserSession, User, AuditLog
    session = get_web_session()
    now = datetime.utcnow()

    # --- فلاتر ---
    tab = request.args.get("tab", "online")
    user_filter = request.args.get("user", "").strip()
    days = request.args.get("days", "7").strip()
    action_filter = request.args.get("action", "").strip()
    try:
        days_n = max(1, min(365, int(days)))
    except ValueError:
        days_n = 7
    since = now - timedelta(days=days_n)

    # --- المتصلون الآن ---
    online = _online_rows(now)

    # --- سجل الدخول/الخروج ---
    q = (session.query(UserSession, User)
         .join(User, UserSession.user_id == User.id)
         .filter(UserSession.login_at >= since))
    if user_filter:
        q = q.filter(UserSession.user_id == user_filter)
    sessions = q.order_by(UserSession.login_at.desc()).limit(300).all()

    # --- التعديلات ---
    qa = session.query(AuditLog).filter(AuditLog.timestamp >= since)
    if user_filter:
        qa = qa.filter(AuditLog.user_id == user_filter)
    if action_filter:
        qa = qa.filter(AuditLog.action == action_filter)
    audits = qa.order_by(AuditLog.timestamp.desc()).limit(300).all()

    # --- قائمة المستخدمين للفلتر ---
    users = session.query(User).filter(User.is_deleted == False).order_by(User.full_name_ar).all()

    # إحصاءات سريعة
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    from sqlalchemy import func
    logins_today = (session.query(func.count(UserSession.id))
                    .filter(UserSession.login_at >= today_start).scalar() or 0)
    edits_today = (session.query(func.count(AuditLog.id))
                   .filter(AuditLog.timestamp >= today_start,
                           AuditLog.action.in_(["insert", "update", "delete"])).scalar() or 0)

    return render_template(
        "system_log.html",
        tab=tab,
        online=online,
        sessions=sessions,
        audits=audits,
        users=users,
        user_filter=user_filter,
        days=str(days_n),
        action_filter=action_filter,
        now=now,
        online_window=ONLINE_WINDOW,
        logins_today=logins_today,
        edits_today=edits_today,
    )

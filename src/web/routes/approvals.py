from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_required, current_user
from datetime import datetime, timedelta

from src.core.database.connection import get_web_session
from src.core.models.base_models import User, Department, UserSidebarPermission, Notification
from src.core.models.approvals_models import ExecutiveMeeting

approvals_bp = Blueprint("approvals", __name__, url_prefix="/approvals")

REMIND_DAYS = 3


def _is_admin(user) -> bool:
    from src.web.app import user_is_admin
    return bool(user_is_admin(user))


def _sidebar_perm(session, user):
    return session.query(UserSidebarPermission).filter(
        UserSidebarPermission.user_id == user.id,
        UserSidebarPermission.module_name == "approvals",
    ).first()


def can_view_meetings(session, user) -> bool:
    """الأصل: المنع — لا يرى الجدول إلا المدير أو مصرّح (حساب/قسم)."""
    if _is_admin(user):
        return True
    sp = _sidebar_perm(session, user)
    if sp and sp.can_view:
        return True
    dept_id = getattr(user, "department_id", None)
    if dept_id:
        dept = session.query(Department).filter(Department.id == dept_id).first()
        if dept and getattr(dept, "can_view_meetings", False):
            return True
    return False


def _can_manage(session, user, action) -> bool:
    if _is_admin(user):
        return True
    sp = _sidebar_perm(session, user)
    return bool(sp and getattr(sp, action, False))


def _meeting_viewers(session):
    """كل من يحق له رؤية الاجتماعات (للتنبيهات): المديرون + المصرّح لهم + أقسامهم."""
    from src.web.app import user_is_admin
    viewers = {}
    users = session.query(User).filter(
        User.is_deleted == False, User.is_active == True
    ).all()
    granted_depts = {
        d.id for d in session.query(Department).filter(
            Department.is_deleted == False,
            Department.can_view_meetings == True,
        ).all()
    }
    for u in users:
        if user_is_admin(u):
            viewers[u.id] = u
            continue
        sp = session.query(UserSidebarPermission).filter(
            UserSidebarPermission.user_id == u.id,
            UserSidebarPermission.module_name == "approvals",
        ).first()
        if sp and sp.can_view:
            viewers[u.id] = u
        elif u.department_id and u.department_id in granted_depts:
            viewers[u.id] = u
    return list(viewers.values())


def _notify_upcoming(session):
    """تذكير يومي بالاجتماعات القادمة: قبل الموعد بـ3 أيام وكل يوم حتى يوم الاجتماع.
    تنبيه واحد لكل مشاهِد يومياً (يُطوى الأقدم المقروء تلقائياً)."""
    now = datetime.now()
    today = now.date()
    upcoming = session.query(ExecutiveMeeting).filter(
        ExecutiveMeeting.status == "scheduled",
        ExecutiveMeeting.meeting_at >= now,
        ExecutiveMeeting.meeting_at <= now + timedelta(days=REMIND_DAYS),
    ).all()
    if not upcoming:
        return 0
    viewers = _meeting_viewers(session)
    created = 0
    for m in upcoming:
        days_left = (m.meeting_at.date() - today).days
        if days_left == 0:
            when_txt = "اليوم"
        elif days_left == 1:
            when_txt = "غداً"
        elif days_left == 2:
            when_txt = "بعد يومين"
        else:
            when_txt = "بعد %d أيام" % days_left
        for u in viewers:
            latest = session.query(Notification).filter(
                Notification.user_id == u.id,
                Notification.notification_type == "meeting_reminder",
                Notification.reference_id == m.id,
            ).order_by(Notification.created_at.desc()).first()
            if latest and latest.created_at.date() >= today:
                continue  # تم التذكير اليوم — لا تكرار
            session.query(Notification).filter(
                Notification.user_id == u.id,
                Notification.notification_type == "meeting_reminder",
                Notification.reference_id == m.id,
                Notification.is_read == False,
            ).update({"is_read": True, "read_at": now}, synchronize_session=False)
            session.add(Notification(
                user_id=u.id,
                title="تذكير اجتماع (%s): %s" % (when_txt, m.title),
                message="اجتماع المدير التنفيذي %s بتاريخ %s%s" % (
                    when_txt,
                    m.meeting_at.strftime("%Y-%m-%d %H:%M"),
                    (" — المكان: %s" % m.location) if m.location else "",
                ),
                notification_type="meeting_reminder",
                reference_id=m.id,
                reference_type="executive_meeting",
            ))
            created += 1
    if created:
        session.commit()
    return created


@approvals_bp.route("/")
@login_required
def approvals_dashboard():
    session = get_web_session()
    if not can_view_meetings(session, current_user):
        flash("ليس لديك صلاحية رؤية جدول اجتماعات المدير التنفيذي", "danger")
        return redirect(url_for("dashboard.dashboard_view"))
    _notify_upcoming(session)
    now = datetime.now()
    meetings = session.query(ExecutiveMeeting).order_by(
        ExecutiveMeeting.meeting_at.desc()
    ).all()
    upcoming = [m for m in meetings
                if m.status == "scheduled" and now <= m.meeting_at <= now + timedelta(days=REMIND_DAYS)]
    can_add = _can_manage(session, current_user, "can_add")
    can_edit = _can_manage(session, current_user, "can_edit")
    can_delete = _can_manage(session, current_user, "can_delete")
    return render_template(
        "approvals/dashboard.html",
        page_title="اجتماعات المدير التنفيذي",
        meetings=meetings,
        upcoming=upcoming,
        now=now,
        can_add=can_add,
        can_edit=can_edit,
        can_delete=can_delete,
    )


def _save_meeting_form(meeting=None):
    title = request.form.get("title", "").strip()
    at_raw = request.form.get("meeting_at", "").strip()
    if not title or not at_raw:
        return None, "عنوان الاجتماع والتاريخ/الوقت مطلوبان"
    try:
        meeting_at = datetime.strptime(at_raw, "%Y-%m-%dT%H:%M")
    except ValueError:
        return None, "صيغة التاريخ/الوقت غير صالحة"
    data = dict(
        title=title,
        meeting_at=meeting_at,
        location=request.form.get("location", "").strip() or None,
        attendees=request.form.get("attendees", "").strip() or None,
        notes=request.form.get("notes", "").strip() or None,
        result=request.form.get("result", "").strip() or None,
        status=request.form.get("status", "scheduled") if meeting else "scheduled",
    )
    return data, None


@approvals_bp.route("/add", methods=["GET", "POST"])
@login_required
def meeting_add():
    session = get_web_session()
    if not _can_manage(session, current_user, "can_add"):
        flash("ليس لديك صلاحية تسجيل الاجتماعات", "danger")
        return redirect(url_for("approvals.approvals_dashboard"))
    if request.method == "POST":
        data, err = _save_meeting_form()
        if err:
            flash(err, "danger")
            return render_template("approvals/meeting_form.html",
                                   page_title="تسجيل موعد جديد", meeting=None)
        m = ExecutiveMeeting(created_by=current_user.id, **data)
        session.add(m)
        session.commit()
        flash("تم تسجيل الموعد بنجاح", "success")
        return redirect(url_for("approvals.approvals_dashboard"))
    return render_template("approvals/meeting_form.html",
                           page_title="تسجيل موعد جديد", meeting=None)


@approvals_bp.route("/<meeting_id>/edit", methods=["GET", "POST"])
@login_required
def meeting_edit(meeting_id):
    session = get_web_session()
    if not _can_manage(session, current_user, "can_edit"):
        flash("ليس لديك صلاحية تعديل الاجتماعات", "danger")
        return redirect(url_for("approvals.approvals_dashboard"))
    m = session.query(ExecutiveMeeting).filter(ExecutiveMeeting.id == meeting_id).first()
    if not m:
        flash("الموعد غير موجود", "danger")
        return redirect(url_for("approvals.approvals_dashboard"))
    if request.method == "POST":
        data, err = _save_meeting_form(meeting=m)
        if err:
            flash(err, "danger")
            return render_template("approvals/meeting_form.html",
                                   page_title="تعديل الموعد", meeting=m)
        for k, v in data.items():
            setattr(m, k, v)
        m.updated_by = current_user.id
        session.commit()
        # إلغاء تنبيهات سابقة غير مقروءة عند التأجيل/التعديل ليعاد التنبيه بالتاريخ الجديد
        session.query(Notification).filter(
            Notification.notification_type == "meeting_reminder",
            Notification.reference_id == m.id,
            Notification.is_read == False,
        ).delete(synchronize_session=False)
        session.commit()
        flash("تم تعديل الموعد بنجاح", "success")
        return redirect(url_for("approvals.approvals_dashboard"))
    return render_template("approvals/meeting_form.html",
                           page_title="تعديل الموعد", meeting=m)


@approvals_bp.route("/<meeting_id>/delete", methods=["POST"])
@login_required
def meeting_delete(meeting_id):
    session = get_web_session()
    if not _can_manage(session, current_user, "can_delete"):
        flash("ليس لديك صلاحية حذف الاجتماعات", "danger")
        return redirect(url_for("approvals.approvals_dashboard"))
    m = session.query(ExecutiveMeeting).filter(ExecutiveMeeting.id == meeting_id).first()
    if not m:
        flash("الموعد غير موجود", "danger")
    else:
        session.query(Notification).filter(
            Notification.notification_type == "meeting_reminder",
            Notification.reference_id == m.id,
        ).delete(synchronize_session=False)
        session.delete(m)
        session.commit()
        flash("تم حذف الموعد", "success")
    return redirect(url_for("approvals.approvals_dashboard"))

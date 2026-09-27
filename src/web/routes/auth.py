from flask import Blueprint, render_template, redirect, url_for, request, flash
from flask_login import login_user, logout_user, login_required, current_user
from src.core.database.connection import get_web_session
from src.core.security.auth_service import AuthService

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")


def _client_ip():
    return request.headers.get("X-Forwarded-For", request.remote_addr or "")[:45] or None


def _log_session_action(session, user, action, entity_id=None, label=None):
    """سطر في audit_logs لتسجيل الدخول/الخروج."""
    try:
        from src.core.models.base_models import AuditLog
        from datetime import datetime
        session.add(AuditLog(
            user_id=user.id if user else None,
            username=(user.username if user else None),
            action=action,
            module="auth",
            entity_type="user_session",
            entity_id=entity_id,
            entity_label=label or (user.full_name_ar if user else None),
            ip_address=_client_ip(),
            timestamp=datetime.utcnow(),
        ))
        session.flush()
    except Exception:
        pass


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard.dashboard_view"))

    session = get_web_session()
    from src.core.models.base_models import User
    users = session.query(User).filter(User.is_active == True).order_by(User.full_name_ar).all()

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()

        if not username or not password:
            flash("يرجى إدخال اسم المستخدم وكلمة المرور", "danger")
            return render_template("auth/login.html", users=users)

        auth_service = AuthService(session)
        user = auth_service.authenticate(username, password)
        if user:
            from src.web.app import FlaskUser
            flask_user = FlaskUser(user)
            login_user(flask_user, remember=bool(request.form.get("remember")))

            # --- سجل الجلسة (دخول) ---
            try:
                from src.core.models.base_models import UserSession
                from datetime import datetime
                us = UserSession(
                    user_id=user.id,
                    login_at=datetime.utcnow(),
                    last_seen_at=datetime.utcnow(),
                    ip_address=_client_ip(),
                    user_agent=(request.user_agent.string or "")[:400] or None,
                )
                session.add(us)
                session.flush()
                from flask import session as flask_session
                flask_session["user_session_id"] = us.id
                _log_session_action(session, user, "login", entity_id=us.id)
                session.commit()
            except Exception:
                try:
                    session.rollback()
                except Exception:
                    pass

            flash(f"مرحباً {user.full_name_ar}", "success")
            next_page = request.args.get("next")
            return redirect(next_page or url_for("dashboard.dashboard_view"))
        else:
            flash("اسم المستخدم أو كلمة المرور غير صحيحة", "danger")

    return render_template("auth/login.html", users=users)


@auth_bp.route("/logout")
@login_required
def logout():
    session = get_web_session()
    # --- سجل الجلسة (خروج) ---
    try:
        from src.core.models.base_models import UserSession
        from datetime import datetime
        from flask import session as flask_session
        us_id = flask_session.get("user_session_id")
        us = None
        if us_id:
            us = session.query(UserSession).filter(UserSession.id == us_id).first()
        if us is None:
            us = (session.query(UserSession)
                  .filter(UserSession.user_id == current_user.id,
                          UserSession.logout_at.is_(None))
                  .order_by(UserSession.login_at.desc()).first())
        if us is not None and us.logout_at is None:
            us.logout_at = datetime.utcnow()
            us.last_seen_at = us.logout_at
            from flask_login import current_user as cu
            _log_session_action(session, cu, "logout", entity_id=us.id)
            session.commit()
    except Exception:
        try:
            session.rollback()
        except Exception:
            pass
    try:
        from flask import session as flask_session
        flask_session.pop("user_session_id", None)
    except Exception:
        pass

    logout_user()
    flash("تم تسجيل الخروج بنجاح", "info")
    return redirect(url_for("auth.login"))

from __future__ import annotations

import os
from flask import Flask
from flask_login import LoginManager
from flask_wtf.csrf import CSRFProtect
from src.core.database.connection import init_database, SessionLocal, get_web_session, close_web_session
from src.core.models.base_models import User
from src.app.config import ensure_directories, settings as app_settings


def fmt_time_12(value) -> str:
    """تحويل زمن الرحلة (time أو نص) إلى صيغة 12 ساعة مع ص/م بدل 24 ساعة."""
    if value is None or value == "":
        return "-"
    if isinstance(value, str):
        for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p"):
            try:
                from datetime import datetime as _d
                value = _d.strptime(value.strip(), fmt).time()
                break
            except ValueError:
                continue
        else:
            return value
    h = int(getattr(value, "hour", 0))
    m = int(getattr(value, "minute", 0))
    period = "ص" if h < 12 else "م"
    h12 = h % 12 or 12
    return f"{h12:02d}:{m:02d} {period}"



def user_is_admin(user) -> bool:
    if getattr(user, "username", None) == "admin":
        return True
    role = getattr(user, "role", None)
    if role:
        role_name = getattr(role, "name", "") or ""
        role_name_ar = getattr(role, "name_ar", "") or ""
        admin_keywords = ["admin", "super", "general manager", "مدير", "نظام", "عام"]
        for kw in admin_keywords:
            if kw.lower() in role_name.lower() or kw.lower() in role_name_ar.lower():
                return True
    return False


class FlaskUser:
    def __init__(self, user):
        self.id = user.id
        self.username = user.username
        self.full_name_ar = user.full_name_ar
        self.full_name_en = user.full_name_en
        self.role_id = user.role_id
        self.department_id = user.department_id
        # v2.67: يُنسخ عند الإنشاء (والجلسة مفتوحة) — كان الحذف/الاعتماد يرمي
        # AttributeError لأن is_finance يقرأ self.department غير الموجود
        self.department = getattr(user, "department", None)
        self.employee_id = user.employee_id
        self.email = user.email
        self.phone = user.phone
        self.job_title = getattr(user, "job_title", None)
        self.role = user.role
        self.signature_path = getattr(user, "signature_path", None)
        self.stamp_path = getattr(user, "stamp_path", None)

    def get_id(self):
        return self.id

    @property
    def is_active(self):
        return True

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False

    @property
    def is_admin(self):
        return user_is_admin(self)

    @property
    def role_name(self):
        return self.role.name if self.role else ""

    @property
    def is_finance(self):
        if self.username == "admin":
            return True
        # v2.67: وقاية دفاعية — أي نقص في السجل لا يُسقط المسار بـ500
        dept = getattr(self, "department", None)
        if dept and getattr(dept, "code", None) == "FIN":
            return True
        role = getattr(self, "role", None)
        if role:
            role_name = getattr(role, 'name', '') or ''
            role_name_ar = getattr(role, 'name_ar', '') or ''
            finance_keywords = ['finance', 'financial', 'مالية', 'مالي']
            for kw in finance_keywords:
                if kw.lower() in role_name.lower() or kw.lower() in role_name_ar.lower():
                    return True
        return False


def create_app() -> Flask:
    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(__file__), "templates"),
        static_folder=os.path.join(os.path.dirname(__file__), "static"),
    )
    app.config["SECRET_KEY"] = app_settings.security.secret_key
    app.config["SQLALCHEMY_DATABASE_URI"] = app_settings.database.get_url()
    app.config["SESSION_TYPE"] = "filesystem"
    app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.jinja_env.auto_reload = True
    app.jinja_env.add_extension('jinja2.ext.do')
    app.url_map.strict_slashes = False

    ensure_directories()
    init_database()

    # تسجيل تلقائي للتعديلات (audit_logs)
    try:
        from src.web.audit import install_audit_listeners
        install_audit_listeners()
    except Exception:
        pass

    login_manager = LoginManager()
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "الرجاء تسجيل الدخول"
    login_manager.login_message_category = "warning"

    csrf = CSRFProtect()
    csrf.init_app(app)
    app.csrf = csrf

    @login_manager.user_loader
    def load_user(user_id: str):
        session = SessionLocal()
        try:
            user = session.query(User).filter(User.id == user_id, User.is_active == True, User.is_deleted == False).first()
            if user:
                return FlaskUser(user)
            return None
        finally:
            session.close()

    from src.web.routes.auth import auth_bp
    from src.web.routes.dashboard import dashboard_bp
    from src.web.routes.employees import employees_bp
    from src.web.routes.correspondence import correspondence_bp
    from src.web.routes.drivers import drivers_bp
    from src.web.routes.customers import customers_bp
    from src.web.routes.warehouses import warehouses_bp
    from src.web.routes.departments import departments_bp
    from src.web.routes.settings import settings_bp
    from src.web.routes.users import users_bp, marks_user_for
    from src.web.routes.reports import reports_bp
    from src.web.routes.hr import hr_bp
    from src.web.routes.driver_hr import driver_hr_bp
    from src.web.routes.vehicles import vehicle_bp
    from src.web.routes.marketing import marketing_bp
    from src.web.routes.movement import movement_bp
    from src.web.routes.recycle_bin import recycle_bp
    from src.web.routes.finance import finance_bp
    from src.web.routes.maintenance import maintenance_bp
    from src.web.routes.approvals import approvals_bp
    from src.web.routes.design_lab import design_lab_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(employees_bp)
    app.register_blueprint(correspondence_bp)
    app.register_blueprint(drivers_bp)
    app.register_blueprint(customers_bp)
    app.register_blueprint(warehouses_bp)
    app.register_blueprint(departments_bp)
    app.register_blueprint(settings_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(reports_bp)
    app.register_blueprint(hr_bp)
    app.register_blueprint(driver_hr_bp)
    app.register_blueprint(vehicle_bp)
    app.register_blueprint(marketing_bp)

    csrf.exempt(app.view_functions["hr.attendance_cell_save"])
    csrf.exempt(app.view_functions["hr.attendance_approve"])
    csrf.exempt(app.view_functions["marketing.trips_approve"])
    app.register_blueprint(movement_bp)
    app.register_blueprint(recycle_bp)
    app.register_blueprint(finance_bp)
    app.register_blueprint(maintenance_bp)
    app.register_blueprint(approvals_bp)
    csrf.exempt(app.view_functions["finance.generate_claims"])
    csrf.exempt(app.view_functions["finance.add_receipt"])
    csrf.exempt(app.view_functions["finance.confirm_receipt"])
    csrf.exempt(app.view_functions["finance.approve_claim"])
    csrf.exempt(app.view_functions["finance.pay_payout"])

    from src.web.routes.system_log import systemlog_bp
    app.register_blueprint(systemlog_bp)
    csrf.exempt(app.view_functions["systemlog.api_ping"])
    csrf.exempt(app.view_functions["systemlog.api_online"])

    from src.web.routes.daily import daily_bp
    app.register_blueprint(daily_bp)

    # v2.63: سجل تقارير الطباعة (الصفحات عبر beforeprint من المتصفح،
    # وملفات PDF عبر خطاف after_request أسفله)
    from src.web.routes.print_logs import printlogs_bp
    app.register_blueprint(printlogs_bp)

    app.register_blueprint(design_lab_bp)

    # v2.53: حلّ «صاحب الصفة» — تُستدعى من قوالب صناديق الاعتماد أسفل المستندات
    app.jinja_env.globals["marks_user_for"] = marks_user_for

    # v2.59: عرض زمن الرحلة بصيغة 12 ساعة (ص/م) بدل الصيغة العسكرية 24 ساعة
    app.jinja_env.globals["fmt_time_12"] = fmt_time_12

    # v2.54: مزامنة جدول signs مع ملفات القرص عند الإقلاع (ترحيل + تعافٍ)
    try:
        from src.web.routes.users import backfill_signs
        backfill_signs()
    except Exception:
        pass

    _last_seen_memory: dict = {}

    @app.template_filter("fromjson")
    def _fromjson_filter(value):
        import json as _json
        if not value:
            return {}
        if isinstance(value, (dict, list)):
            return value
        try:
            parsed = _json.loads(value)
            return parsed if isinstance(parsed, (dict, list)) else {}
        except Exception:
            return {}

    @app.before_request
    def open_session():
        get_web_session()

    @app.before_request
    def track_presence():
        """تحديث بيانات التدقيق + نبض البقاء (last_seen)."""
        import time as _time
        from flask import request as _req, g as _g, has_request_context
        from flask_login import current_user as _cu

        _g.audit_user_id = None
        _g.audit_username = None
        _g.audit_ip = _req.headers.get("X-Forwarded-For", _req.remote_addr or "")[:45] or None
        _g.audit_module = _req.blueprint or "web"
        # v2.98: مسار الصفحة القادمة منها الإجراء (للتنقل المباشر من كشف اليومية)
        try:
            from urllib.parse import urlsplit as _urlsplit
            _ref_path = _urlsplit(_req.headers.get("Referer", "") or "").path
            _g.audit_path = (_ref_path if _ref_path.startswith("/") else (_req.path or ""))[:300] or None
        except Exception:
            _g.audit_path = (_req.path or "")[:300] or None

        if not (_cu.is_authenticated and _cu.is_active):
            return
        _g.audit_user_id = _cu.get_id()
        _g.audit_username = getattr(_cu, "username", None)

        # تجاهل الملفات الثابتة
        path = _req.path or ""
        if path.startswith("/static/") or path.endswith((".css", ".js", ".png", ".jpg", ".svg", ".ico", ".woff", ".woff2")):
            return

        # نبض البقاء: بمهلة 30 ثانية لكل مستخدم
        now = _time.time()
        uid = _cu.get_id()
        last = _last_seen_memory.get(uid, 0)
        if now - last < 30:
            return
        _last_seen_memory[uid] = now
        try:
            from datetime import datetime as _dt
            from src.core.models.base_models import UserSession
            session = get_web_session()
            us = (session.query(UserSession)
                  .filter(UserSession.user_id == uid, UserSession.logout_at.is_(None))
                  .order_by(UserSession.login_at.desc()).first())
            if us is not None:
                us.last_seen_at = _dt.utcnow()
                session.commit()
        except Exception:
            try:
                session.rollback()
            except Exception:
                pass


    @app.teardown_appcontext
    def close_session(exc=None):
        close_web_session()

    @app.after_request
    def log_pdf_prints(response):
        """v2.63: أي تنزيل PDF (تقرير/كشف/مراسلة) يُسجَّل كعملية طباعة فعلية."""
        try:
            from flask import has_request_context
            from flask import request as _req
            from flask_login import current_user as _cu
            if (has_request_context() and _req.method == "GET"
                    and response.status_code == 200 and _cu.is_authenticated):
                ct = (response.content_type or "").lower()
                cd = (response.headers.get("Content-Disposition") or "").lower()
                if "application/pdf" in ct or ".pdf" in cd:
                    from src.web.routes.print_logs import record_pdf
                    record_pdf(_req, response, _cu)
        except Exception:
            pass
        return response

    @app.context_processor
    def inject_globals():
        from flask_login import current_user
        from src.web.contract_types import DEFAULT_CONTRACT_TYPES, DEFAULT_ACTIVITY_TYPES, DEFAULT_WORK_LOCATIONS, DEFAULT_LICENSE_AUTHORITIES, DEFAULT_NATIONALITIES, DEFAULT_LICENSE_TYPES, get_contract_types, get_activity_types, get_type_list
        sidebar_perms = {}
        corr_perms = {}
        unread_notifications = 0
        pending_driver_approvals = 0
        is_movement = False
        movement_pending_drivers = 0
        movement_rejected_drivers = 0
        driver_contract_types = DEFAULT_CONTRACT_TYPES
        driver_activity_types = DEFAULT_ACTIVITY_TYPES
        driver_work_places = DEFAULT_WORK_LOCATIONS
        driver_license_authorities = DEFAULT_LICENSE_AUTHORITIES
        driver_nationalities = DEFAULT_NATIONALITIES
        driver_license_rules = {"large_bus": "ثالثة", "small_bus": "ثانية", "taxi": "اولي"}
        driver_license_types = DEFAULT_LICENSE_TYPES
        company_info = None
        if current_user.is_authenticated:
            session = get_web_session()
            from src.core.models.base_models import UserSidebarPermission, UserCorrespondencePermission, Notification, Setting, Company
            company_info = session.query(Company).filter(Company.is_deleted == False).first()
            for sp in session.query(UserSidebarPermission).filter(UserSidebarPermission.user_id == current_user.id).all():
                sidebar_perms[sp.module_name] = sp
            for cp in session.query(UserCorrespondencePermission).filter(UserCorrespondencePermission.user_id == current_user.id).all():
                corr_perms[cp.target_department_id] = cp
            unread_notifications = session.query(Notification).filter(
                Notification.user_id == current_user.id,
                Notification.is_read == False,
            ).count()
            is_movement = any(
                m.module_name == "movement" and m.can_view
                for m in sidebar_perms.values()
            )
            if current_user.is_admin:
                from src.core.models.base_models import Driver as _Driver
                pending_driver_approvals = session.query(_Driver).filter(
                    _Driver.is_deleted == False,
                    _Driver.approval_status == "pending",
                ).count()
            if is_movement:
                from src.core.models.base_models import Driver as _Driver
                movement_pending_drivers = session.query(_Driver).filter(
                    _Driver.is_deleted == False,
                    _Driver.approval_status == "pending",
                ).count()
                movement_rejected_drivers = session.query(_Driver).filter(
                    _Driver.is_deleted == False,
                    _Driver.approval_status == "rejected",
                ).count()
            try:
                driver_contract_types = get_contract_types(session)
                driver_activity_types = get_activity_types(session)
                driver_work_places = get_type_list("workplace", session=session)
                driver_license_authorities = get_type_list("license_authority", session=session)
                driver_nationalities = get_type_list("nationality", session=session)
                driver_license_types = DEFAULT_LICENSE_TYPES
                driver_license_rules = {
                    "large_bus": "ثالثة",
                    "small_bus": "ثانية",
                }
                for row in session.query(Setting).filter(Setting.key.in_([
                    "driver_large_bus_license_rule", "driver_small_bus_license_rule"
                ])).all():
                    if row.key == "driver_large_bus_license_rule": driver_license_rules["large_bus"] = row.value
                    if row.key == "driver_small_bus_license_rule": driver_license_rules["small_bus"] = row.value
            except Exception:
                driver_contract_types = DEFAULT_CONTRACT_TYPES
                driver_activity_types = DEFAULT_ACTIVITY_TYPES
                driver_work_places = DEFAULT_WORK_LOCATIONS
                driver_license_authorities = DEFAULT_LICENSE_AUTHORITIES
                driver_nationalities = DEFAULT_NATIONALITIES
                driver_license_rules = {"large_bus": "ثالثة", "small_bus": "ثانية", "taxi": "اولي"}
                driver_license_types = DEFAULT_LICENSE_TYPES
        try:
            with open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "VERSION"), encoding="utf-8") as _vf:
                app_version = _vf.read().strip() or "unknown"
        except Exception:
            app_version = "unknown"
        return {
            "app_name": "المنظومة الذكية للنقل",
            "company_name": "شركة امارات ليبيا لنقل الركاب",
            "app_version": app_version,
            "sidebar_perms": sidebar_perms,
            "corr_perms": corr_perms,
            "unread_notifications": unread_notifications,
            "pending_driver_approvals": pending_driver_approvals,
            "is_movement": is_movement,
            "movement_pending_drivers": movement_pending_drivers,
            "movement_rejected_drivers": movement_rejected_drivers,
            "driver_contract_types": driver_contract_types,
            "driver_activity_types": driver_activity_types,
            "driver_work_places": driver_work_places,
            "driver_license_authorities": driver_license_authorities,
            "driver_nationalities": driver_nationalities,
            "driver_license_rules": driver_license_rules,
            "driver_license_types": driver_license_types,
            "company_info": company_info,
        }

    return app

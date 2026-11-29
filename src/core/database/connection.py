from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Generator, Optional

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker, DeclarativeBase
from sqlalchemy.pool import StaticPool

from src.app.config import settings


class Base(DeclarativeBase):
    pass


_db_url = settings.database.get_url()
_is_sqlite = "sqlite" in _db_url
# StaticPool (اتصال واحد مشترك) يُستخدم فقط مع sqlite في الذاكرة؛ القاعدة الملفية
# تحتاج اتصالاً لكل جلسة (وإلا نالنا sqlite3.InterfaceError مع الخادم متعدد الخيوط)
_use_static_pool = _is_sqlite and ":memory:" in _db_url

engine = create_engine(
    _db_url,
    echo=settings.database.echo,
    pool_pre_ping=settings.database.pool_pre_ping,
    connect_args={"check_same_thread": False} if _is_sqlite else {},
    poolclass=StaticPool if _use_static_pool else None,
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragma(dbapi_conn, connection_record):
    if _is_sqlite:
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, expire_on_commit=False)


_web_session_local = threading.local()


def get_web_session() -> Session:
    """جلسة لكل خيط (thread) — خادم Flask متعدد الخيوط (threaded=True).

    بدون هذا كان يُرجع جلسة واحدة مشتركة لكل الطلبات، فيغلق teardown الطلب
    المنتهي جلسة الطلب الآخر أثناء عمله → InvalidRequestError وصفحة 500 متقطعة.
    """
    sess = getattr(_web_session_local, "session", None)
    if sess is None or not sess.is_active:
        sess = SessionLocal()
        _web_session_local.session = sess
    return sess


def close_web_session() -> None:
    sess = getattr(_web_session_local, "session", None)
    if sess is not None:
        sess.close()
        _web_session_local.session = None


def get_session() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Generator[Session, None, None]:
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_database() -> None:
    import src.core.models  # noqa: F401
    import src.core.models.hr_models  # noqa: F401
    import src.core.models.marketing_models  # noqa: F401
    import src.core.models.maintenance_models  # noqa: F401
    import src.core.models.approvals_models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    _ensure_columns()
    _backfill_new_columns()
    _reconcile_departments()


def _reconcile_departments() -> None:
    """مواءمة جدول الأقسام مع أقسام الشركة الحقيقية في القائمة الجانبية (آمن للتكرار).

    يضمن وجود الأقسام السبعة فقط بأسمائها الحقيقية، ينشئ المفقود (قسم التسويق
    التجاري)، ويلين الأقسام التجريبية/غير الحقيقية ما لم تكن مرجوقة لمستخدم.
    """
    canonical = [
        ("OPS", "قسم الحركة", "Movement", 1),
        ("ADM", "قسم الشؤون الادارية", "Administrative Affairs", 2),
        ("MKT", "قسم التسويق التجاري", "Commercial Marketing", 3),
        ("MNT", "قسم الصيانة", "Maintenance", 4),
        ("FIN", "قسم المالية", "Finance", 5),
        ("COR", "قسم المراسلات", "Correspondence", 6),
        ("WH", "قسم المخازن", "Warehouses", 7),
    ]
    try:
        import uuid as _uuid
        from datetime import datetime as _dt
        now = _dt.now().strftime("%Y-%m-%d %H:%M:%S.%f")
        codes_sql = ",".join(f"'{c[0]}'" for c in canonical)
        with engine.begin() as conn:
            company = conn.execute(
                text("SELECT company_id FROM departments WHERE company_id IS NOT NULL LIMIT 1")
            ).scalar()
            if company is None:
                company = conn.execute(text("SELECT id FROM companies LIMIT 1")).scalar()
            for code, name_ar, name_en, sort in canonical:
                row = conn.execute(
                    text("SELECT id FROM departments WHERE code = :c OR name_ar = :ar LIMIT 1"),
                    {"c": code, "ar": name_ar},
                ).first()
                if row:
                    conn.execute(
                        text(
                            "UPDATE departments SET code = :c, name_ar = :ar, name_en = :en, "
                            "sort_order = :so, is_active = 1, is_deleted = 0, deleted_at = NULL "
                            "WHERE id = :id"
                        ),
                        {"c": code, "ar": name_ar, "en": name_en, "so": sort, "id": row[0]},
                    )
                else:
                    conn.execute(
                        text(
                            "INSERT INTO departments (id, name_ar, name_en, code, company_id, "
                            "sort_order, created_at, can_view_meetings, is_active, is_deleted) "
                            "VALUES (:id, :ar, :en, :c, :co, :so, :now, 0, 1, 0)"
                        ),
                        {"id": str(_uuid.uuid4()), "ar": name_ar, "en": name_en, "c": code,
                         "co": company, "so": sort, "now": now},
                    )
            conn.execute(
                text(
                    "UPDATE departments SET is_deleted = 1, deleted_at = :now "
                    f"WHERE is_deleted = 0 AND (code IS NULL OR code NOT IN ({codes_sql})) "
                    "AND NOT EXISTS (SELECT 1 FROM users u WHERE u.department_id = departments.id) "
                    "AND NOT EXISTS (SELECT 1 FROM employees e WHERE e.department_id = departments.id)"
                ),
                {"now": now},
            )
    except Exception:
        pass


def _backfill_new_columns() -> None:
    """تعبئة قيم الأعمدة المضافة حديثاً في صفوف قواعد البيانات القديمة (آمن للتكرار)."""
    try:
        with engine.begin() as conn:
            conn.execute(text("UPDATE vehicles SET is_deleted = 0 WHERE is_deleted IS NULL"))
            conn.execute(text("UPDATE vehicles SET has_vehicle_manual = 1 WHERE has_vehicle_manual IS NULL"))
            conn.execute(text(
                "UPDATE vehicles SET insurance_expiry = ("
                "SELECT insurance_expiry FROM vehicles "
                "WHERE insurance_expiry IS NOT NULL "
                "GROUP BY insurance_expiry ORDER BY COUNT(*) DESC, insurance_expiry DESC LIMIT 1) "
                "WHERE insurance_expiry IS NULL"
            ))
            conn.execute(text(
                "UPDATE vehicles SET registration_expiry = ("
                "SELECT registration_expiry FROM vehicles "
                "WHERE registration_expiry IS NOT NULL "
                "GROUP BY registration_expiry ORDER BY COUNT(*) DESC, registration_expiry DESC LIMIT 1) "
                "WHERE registration_expiry IS NULL"
            ))
            # v2.203: تصاريح القيادة القائمة قبل عمود المصدر = تلقائية
            conn.execute(text("UPDATE driving_permits SET source = 'auto' WHERE source IS NULL"))
    except Exception:
        pass


def _ensure_columns() -> None:
    """إضافة أي أعمدة ناقصة في الجداول الموجودة (آمن للتكرار)."""
    from sqlalchemy import inspect
    try:
        inspector = inspect(engine)
        for table in Base.metadata.sorted_tables:
            if not inspector.has_table(table.name):
                continue
            existing = {c["name"] for c in inspector.get_columns(table.name)}
            for col in table.columns:
                if col.name in existing:
                    continue
                col_type = col.type.compile(engine.dialect)
                with engine.begin() as conn:
                    conn.execute(
                        text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}')
                    )
    except Exception:
        pass


def reset_database() -> None:
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)

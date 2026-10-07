"""تسجيل تلقائي للتعديلات في audit_logs (يُستدعى من create_app)."""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import event
from sqlalchemy.orm import Session

# الجداول التي لا نسجّل تعديلاتها (ضجيج/تكرار)
SKIP_TABLES = {
    "audit_logs",
    "user_sessions",
    "notifications",
    "attendance_daily",
    "attendance_logs",
    "settings",
}
# الحقول التي لا نسجّل قيمها (أمان)
SKIP_COLUMNS = {"password_hash", "password", "token", "secret"}
# إذا تغيّرت هذه الحقول فقط → لا نسجّل
TRIVIAL_ONLY = {"updated_at", "created_at"}
# أسماء العرض الممكنة للسجل
LABEL_ATTRS = (
    "full_name_ar", "name_ar", "name", "title", "username",
    "plate_number", "key", "code",
)


def _short(value, limit: int = 300):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=" ", timespec="seconds")
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str)
    else:
        text = str(value)
    return text if len(text) <= limit else text[:limit] + "…"


def _label(obj) -> str | None:
    for attr in LABEL_ATTRS:
        try:
            val = getattr(obj, attr, None)
        except Exception:
            val = None
        if val:
            return str(val)[:200]
    return None


def _changes(obj, attrs) -> dict:
    """إرجاع {field: [old, new]} للتغييرات الفعلية."""
    from sqlalchemy.orm.attributes import get_history
    out = {}
    for attr in attrs:
        key = attr.key
        if key in SKIP_COLUMNS:
            continue
        try:
            hist = get_history(obj, key)
        except Exception:
            continue
        if not hist.has_changes():
            continue
        old = hist.deleted[0] if hist.deleted else None
        new = hist.added[0] if hist.added else None
        out[key] = [_short(old), _short(new)]
    return out


def _before_flush(session: Session, flush_context, instances) -> None:
    try:
        from flask import has_request_context, g
        if not has_request_context():
            return
        user_id = getattr(g, "audit_user_id", None)
        username = getattr(g, "audit_username", None)
        if not user_id:
            return
    except Exception:
        return

    try:
        ip = getattr(g, "audit_ip", None)
    except Exception:
        ip = None
    try:
        req_path = getattr(g, "audit_path", None)
    except Exception:
        req_path = None

    from src.core.models.base_models import AuditLog, UserSession

    rows = []

    def _add(action, obj, changes, mapper=None):
        table = mapper.local_table if mapper is not None else getattr(obj, "__tablename__", None)
        if table is None:
            return
        table_name = table.name if hasattr(table, "name") else str(table)
        if table_name in SKIP_TABLES or table_name == UserSession.__tablename__:
            return
        if action == "update" and not changes:
            return
        if action == "update" and set(changes.keys()) <= TRIVIAL_ONLY:
            return
        label = None
        entity_id = None
        try:
            entity_id = str(getattr(obj, "id", "") or "") or None
        except Exception:
            pass
        # ملاحظة: قيم الـ PK الافتراضية (UUID) تُنفَّذ أثناء تنفيذ INSERT وليس قبله،
        # لذا نستدعيها يدويًا هنا حتى يُسجَّل entity_id بشكل صحيح.
        if action == "insert" and entity_id is None:
            try:
                pk_name = mapper.primary_key[0].key
                col_default = mapper.columns[pk_name].default
                fn = getattr(col_default, "arg", None)
                if col_default is not None and callable(fn):
                    try:
                        new_pk = fn()
                    except TypeError:
                        # SQLAlchemy قد يلف الدالة بمعامل سياق (ctx)
                        new_pk = fn(None)
                    if isinstance(new_pk, (str, int)):
                        setattr(obj, pk_name, new_pk)
                        entity_id = str(new_pk) or None
            except Exception:
                pass
        # في الإضافة: نسجّل كل قيم الحقول في new_values
        if action == "insert" and not changes:
            try:
                changes = {}
                for attr in mapper.column_attrs:
                    key = attr.key
                    if key in SKIP_COLUMNS:
                        continue
                    try:
                        val = getattr(obj, key)
                    except Exception:
                        continue
                    changes[key] = [None, _short(val)]
            except Exception:
                changes = {}
        # v2.98: عند الحذف نسجّل آخر قيم السجل في old_values ليظهر الكشف بتفاصيله
        if action == "delete" and not changes:
            try:
                changes = {}
                for attr in mapper.column_attrs:
                    key = attr.key
                    if key in SKIP_COLUMNS:
                        continue
                    try:
                        val = getattr(obj, key)
                    except Exception:
                        continue
                    changes[key] = [_short(val), None]
            except Exception:
                changes = {}
        try:
            label = _label(obj)
        except Exception:
            label = None
        rows.append(AuditLog(
            user_id=user_id,
            username=username,
            action=action,
            module=(getattr(g, "audit_module", None) or "web"),
            entity_type=table_name,
            entity_id=entity_id,
            entity_label=label,
            old_values=json.dumps({k: v[0] for k, v in changes.items()}, ensure_ascii=False, default=str) if changes else None,
            new_values=json.dumps({k: v[1] for k, v in changes.items()}, ensure_ascii=False, default=str) if changes else None,
            ip_address=ip,
            request_path=req_path,
            timestamp=datetime.utcnow(),
        ))

    # الإضافات
    for obj in list(session.new):
        if isinstance(obj, AuditLog):
            continue
        mapper = _mapper_for(obj)
        if mapper is None:
            continue
        _add("insert", obj, {}, mapper=mapper)

    # التعديلات
    for obj in list(session.dirty):
        if isinstance(obj, AuditLog):
            continue
        if not session.is_modified(obj, include_collections=False):
            continue
        mapper = _mapper_for(obj)
        if mapper is None:
            continue
        try:
            changes = _changes(obj, mapper.column_attrs)
        except Exception:
            changes = {}
        _add("update", obj, changes, mapper=mapper)

    # الحذف
    for obj in list(session.deleted):
        if isinstance(obj, AuditLog):
            continue
        mapper = _mapper_for(obj)
        if mapper is None:
            continue
        _add("delete", obj, {}, mapper=mapper)

    if rows:
        session.add_all(rows)


def _mapper_for(obj):
    try:
        from sqlalchemy import inspect as sa_inspect
        state = sa_inspect(obj)
        return state.mapper
    except Exception:
        return None


_installed = False


def install_audit_listeners() -> None:
    """تثبيت المستمع — يُستدعى مرة واحدة عند إنشاء التطبيق."""
    global _installed
    if _installed:
        return
    _installed = True
    event.listen(Session, "before_flush", _before_flush)

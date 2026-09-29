"""ديكوريترات حماية مشتركة لمسارات الويب."""

from functools import wraps

from flask import flash, redirect, url_for
from flask_login import current_user


def has_marks(user) -> bool:
    """True إذا كان للمستخدم توقيع وختم مرفوعان."""
    return bool(getattr(user, "signature_path", None) and getattr(user, "stamp_path", None))


def require_marks(fn):
    """يمنع تنفيذ إجراء الاعتماد ما لم يرفع المستخدم توقيعه وختمه."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not (current_user.is_authenticated and has_marks(current_user)):
            flash(
                "لا يمكن الاعتماد: يجب رفع التوقيع والختم أولاً من صفحة الملف الشخصي.",
                "warning",
            )
            return redirect(url_for("users.profile"))
        return fn(*args, **kwargs)

    return wrapper

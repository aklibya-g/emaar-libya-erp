import io
import os
import re

from flask import Blueprint, render_template, redirect, url_for, request, flash, abort, send_file, jsonify
from flask_login import login_required, current_user
from src.core.database.connection import get_web_session
from src.core.models.base_models import User, Role, Department, UserSidebarPermission, UserCorrespondencePermission, ApprovalMark, Sign
from src.core.security.auth_service import AuthService
from src.core.utils.uploads import (
    save_image_upload, delete_upload, resolve_upload,
    validate_image_data, strip_image_background,
    sniff_image_mime, restore_upload_bytes, write_upload_bytes,
)

users_bp = Blueprint("users", __name__, url_prefix="/users")


def _is_xhr():
    return request.headers.get("X-Requested-With") == "XMLHttpRequest"


def _marks_urls(user):
    """روابط صور التوقيع/الختم الحالية مع مُبطل كاش (v=timestamp)."""
    import time

    v = int(time.time())
    return {
        "signature_url": url_for("users.user_media", id=user.id, kind="signature", v=v) if user.signature_path else None,
        "stamp_url": url_for("users.user_media", id=user.id, kind="stamp", v=v) if user.stamp_path else None,
    }


def _image_has_transparency(data):
    """هل تحوي الصورة بكسلات شفافة أصلاً (-alpha)؟ تُستخدم للتمييز في reason."""
    try:
        import io

        from PIL import Image

        im = Image.open(io.BytesIO(data))
        if im.mode not in ("RGBA", "LA") and not (im.mode == "P" and "transparency" in im.info):
            return False
        alpha = im.convert("RGBA").getchannel("A")
        return alpha.getextrema()[0] < 255
    except Exception:
        return False


# --- v2.53: حلّ «صاحب الصفة» لصناديق الاعتماد أسفل المستندات المطبوعة/PDF ---

_MARKS_LABEL_ALIASES = {
    "المدير العام": ["المدير العام", "المدير التنفيذي"],
    "المدير التنفيذي": ["المدير التنفيذي", "المدير العام"],
    "مدير قسم الشؤون الادارية": ["مدير قسم الشؤون الادارية", "مدير الشؤون الادارية"],
    "مدير الشؤون الادارية": ["مدير الشؤون الادارية", "مدير قسم الشؤون الادارية"],
    "قسم التسويق التجاري": ["قسم التسويق التجاري", "رئيس قسم التسويق"],
    "رئيس قسم التسويق": ["رئيس قسم التسويق", "قسم التسويق التجاري"],
    "اعتماد قسم المالية": ["المحاسب", "قسم المالية"],
    "قسم المالية": ["المحاسب", "قسم المالية"],
    "مدير إدارة الحركة": ["مدير إدارة الحركة", "مسؤول إدارة الحركة"],
    "مسؤول إدارة الحركة": ["مسؤول إدارة الحركة", "مدير إدارة الحركة"],
    "مسؤول الموارد البشرية": ["مسؤول الموارد البشرية", "مدير قسم الشؤون الادارية"],
}
_MARKS_EXTERNAL_LABELS = {"جهة العقد"}


def marks_user_for(label, fallback=True):
    """المستخدم صاحب مربع الاعتماد المذكور في `label` (v2.53 — مُحسّن v2.55).

    القاعدة: تطابق `job_title` أو الاسم الكامل أو اسم الدور أولاً (يُفضَّل من لديه
    توقيع مرفوع)، ثم **مطابقة تحتوية** (v2.55): العنوان يقرأ صاحبه من بيانات
    المستخدم نفسه — وصف «قسم الشؤون الادارية» يكفي لتطابق مربع «مدير قسم
    الشؤون الادارية» فتُقرأ الاسم والصفة من سجل صاحب الوصف، ثم المستخدم الحالي
    — هو من يطبع/يصدر المستند — وإن كان المربع لجهة خارجية فلا يُرجِع أحداً.
    يُستخدم من القوالب: `marks_user_for('المدير التنفيذي')`
    أو `marks_user_for('خالد علي', false)` للبحث الصارم بلا بديل.
    """
    norm = " ".join(str(label or "").split())
    if not norm:
        return current_user if (fallback and current_user.is_authenticated) else None
    if norm in _MARKS_EXTERNAL_LABELS:
        return None
    cands = _MARKS_LABEL_ALIASES.get(norm, [norm])
    rows = []
    try:
        from sqlalchemy import or_

        from src.core.models.base_models import Role

        session = get_web_session()
        rows = (
            session.query(User)
            .outerjoin(Role, User.role_id == Role.id)
            .filter(User.is_deleted == False, User.is_active == True)
            .filter(or_(
                User.job_title.in_(cands),
                User.full_name_ar.in_(cands),
                Role.name_ar.in_(cands),
                Role.name.in_(cands),
            ))
            .all()
        )
    except Exception:
        rows = []
    if not rows:
        # مطابقة تحتوية (v2.55): أطول وصف/دور يطابق العنوان يفوز، ثم من لديه توقيع
        try:
            from src.core.models.base_models import Role

            session = get_web_session()
            pool = (
                session.query(User)
                .outerjoin(Role, User.role_id == Role.id)
                .filter(User.is_deleted == False, User.is_active == True)
                .all()
            )
            scored = []
            for u in pool:
                for f in (u.job_title, u.role.name_ar if u.role else None):
                    if not f:
                        continue
                    f = " ".join(str(f).split())
                    if len(f) < 4:
                        continue
                    if any(len(c) >= 4 and (f in c or c in f) for c in cands):
                        scored.append((-len(f), not bool(u.signature_path), u))
            if scored:
                scored.sort(key=lambda t: (t[0], t[1]))
                rows = [scored[0][2]]
        except Exception:
            rows = []
    if rows:
        rows.sort(key=lambda u: (not bool(u.signature_path), not bool(u.stamp_path)))
        return rows[0]
    return current_user if (fallback and current_user.is_authenticated) else None


# ---------- v2.54: التوقيع والختم داخل القاعدة نفسها (جدول signs) ----------
# النسخة الدائمة: تُقرأ أولاً عند العرض والطباعة، وإن فُقد ملف القرص أُعيد
# بناؤها منها تلقياً — فلا يضيع التوقيع بحذف ملفات data/uploads.

def _sign_attr(kind):
    return "signature_path" if kind == "signature" else "stamp_path"


def store_sign(user, kind, data, filename=None, session=None):
    """يخزّن بايتات صورة التوقيع/الختم في جدول signs (استبدال لكل نوع)."""
    import hashlib

    sess = session or get_web_session()
    row = sess.query(Sign).filter(Sign.user_id == user.id, Sign.kind == kind).first()
    if row is None:
        row = Sign(user_id=user.id, kind=kind)
        sess.add(row)
    row.filename = filename or row.filename
    row.mime = sniff_image_mime(data)
    row.sha256 = hashlib.sha256(data).hexdigest()
    row.data = data
    return row


def delete_sign(user, kind, session=None):
    """يحذف النسخة من القاعدة حتى لا تعود الصورة بعد حذف الملف."""
    sess = session or get_web_session()
    sess.query(Sign).filter(Sign.user_id == user.id, Sign.kind == kind).delete(
        synchronize_session=False
    )


def _heal_sign_file(user, kind, data, session=None):
    """يُزامن ملف القرص مع نسخة القاعدة. يعيد True لو تغيّر شيء في القاعدة.

    - الملف مفقود (أو مساره ضاع): يُعاد بناؤه من القاعدة.
    - الملف موجود ومختلفاً عن القاعدة (رفع على إصدار قديم لم يكن يكتب الجدول):
      القاعدة تتبع الملف (يُستورد) — فالصورة الأحدث من المستخدم هي الأحق.
    """
    if not data:
        return False
    sess = session or get_web_session()
    attr = _sign_attr(kind)
    rel = getattr(user, attr, None)
    full = resolve_upload(rel)
    if full:
        try:
            with open(full, "rb") as f:
                fdata = f.read()
        except OSError:
            fdata = None
        if fdata == data:
            return False  # متطابقان — لا شيء ليعالج
        if fdata is not None:
            store_sign(user, kind, fdata, filename=os.path.basename(full), session=sess)
            return True
        # الملف موجود لكن تعذّرت قراءته → نكمل إعادة البناء من القاعدة
    if rel and restore_upload_bytes(rel, data):
        return False  # أُعيد كتابة الملف بنفس المسار — المسار لم يتغير
    # لا مسار صالح أصلاً: ملف جديد + تحديث مسار المستخدم
    subdir = "users/signatures" if kind == "signature" else "users/stamps"
    ext = os.path.splitext(rel or "")[1].lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"):
        ext = ".png"
    setattr(user, attr, write_upload_bytes(subdir, data, ext=ext))
    return True


def get_sign_bytes(user, kind, session=None, heal=True):
    """بايتات الصورة من القاعدة أولاً — وإن فُقد ملف القرص أُعيد بناؤه (v2.54).

    لو وُجدت الصورة ملفاً فقط (مستخدم لم يُرحّل بعد) استُوردت إلى القاعدة.
    يعيد None لو لم تكن الصورة متاحة إطلاقاً.
    """
    if user is None:
        return None
    sess = session or get_web_session()
    changed = False
    row = sess.query(Sign).filter(Sign.user_id == user.id, Sign.kind == kind).first()
    if row is not None and row.data:
        data = bytes(row.data)
        if heal and _heal_sign_file(user, kind, data, session=sess):
            changed = True
            data = bytes(row.data)  # عُدّلت النسخة (استيراد ملف أحدث)
    else:
        full = resolve_upload(getattr(user, _sign_attr(kind), None))
        if not full:
            return None
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            return None
        store_sign(user, kind, data, filename=os.path.basename(full), session=sess)
        changed = True
    if changed:
        try:
            sess.commit()
        except Exception:
            sess.rollback()
    return data


def backfill_signs():
    """عند الإقلاع: يزامن ملفات القرص مع جدول signs في الاتجاهين (v2.54).

    - ملف موجود بلا نسخة قاعدة ← يُستورد إلى القاعدة.
    - نسخة قاعدة وملف مفقود ← يُعاد بناء الملف والمسار (تعافٍ ذاتي).
    آمن للتكرار، ولا يمس لقطات approval_marks.
    """
    from src.core.database.connection import SessionLocal

    sess = SessionLocal()
    try:
        users = sess.query(User).filter(User.is_deleted == False).all()
        for user in users:
            for kind in ("signature", "stamp"):
                attr = _sign_attr(kind)
                rel = getattr(user, attr, None)
                row = sess.query(Sign).filter(
                    Sign.user_id == user.id, Sign.kind == kind
                ).first()
                if row is not None and row.data:
                    _heal_sign_file(user, kind, bytes(row.data), session=sess)
                elif rel:
                    full = resolve_upload(rel)
                    if not full:
                        continue
                    try:
                        with open(full, "rb") as f:
                            data = f.read()
                    except OSError:
                        continue
                    store_sign(user, kind, data,
                               filename=os.path.basename(full), session=sess)
        sess.commit()
    except Exception:
        sess.rollback()
    finally:
        sess.close()


def draw_marks_pdf(c, cx, y_line, label, max_w, max_h, gap=1.5, stamp_max_h=None):
    """يرسم صورة التوقيع (يمين) والختم (يسار) فوق سطر الاعتماد في ملف PDF (v2.53).

    يُستدعى من مولّدات PDF (reportlab): `max_w`/`max_h` بوينت، والتوقيع يأخذ نصف
    العرض والختم النصف الآخر، ويعيد المستخدم صاحب الصور لرسم اسمه بجانبه.
    v2.54: يقرأ الصور من جدول signs (بايتات) فتُطبع حتى لو فُقدت ملفات القرص.
    v2.61: `stamp_max_h` اختياري لتكبير الختم وحده (مطابقة HTML 96px ≈ 25.4مم)
    دون تكبير التوقيع — وكل من لم يمرره يبقى على سلوكه القديم.
    """
    user = marks_user_for(label)
    if user is None:
        return None
    sig = get_sign_bytes(user, "signature")
    stamp = get_sign_bytes(user, "stamp")
    if not sig and not stamp:
        return user
    try:
        from PIL import Image
    except Exception:
        return user
    try:
        from reportlab.lib.utils import ImageReader
    except Exception:
        ImageReader = None
    for blob, slot in ((sig, 1), (stamp, -1)):
        if not blob:
            continue
        try:
            with Image.open(io.BytesIO(blob)) as im:
                iw, ih = im.size
        except Exception:
            continue
        if iw <= 0 or ih <= 0:
            continue
        cap_h = stamp_max_h if (slot == -1 and stamp_max_h) else max_h
        scale = min((max_w / 2.0) / iw, cap_h / ih)
        w, h = iw * scale, ih * scale
        sx = cx + slot * (max_w / 4.0)
        # reportlab لا يقبل BytesIO مباشرة — يلفّه في ImageReader
        src = None
        if ImageReader is not None:
            try:
                src = ImageReader(io.BytesIO(blob))
            except Exception:
                src = None
        if src is None:
            src = io.BytesIO(blob)
        try:
            c.drawImage(src, sx - w / 2.0, y_line + gap, width=w, height=h,
                        preserveAspectRatio=False, mask="auto")
        except Exception:
            try:
                c.drawImage(src, sx - w / 2.0, y_line + gap, width=w, height=h,
                            preserveAspectRatio=False)
            except Exception:
                pass
    return user


# v2.107: أكواد الأقسام المعروفة في الشريط ومقابلها مفاتيح الوحدات في base.html
_SECTION_MODULE_KEYS = {
    "OPS": ("movement", "bi-bus-front"),
    "ADM": ("hr", "bi-people"),
    "MKT": ("marketing", "bi-megaphone-fill"),
    "MNT": ("maintenance", "bi-tools"),
    "FIN": ("finance", "bi-wallet2"),
    "COR": ("correspondence", "bi-envelope-paper-fill"),
    "WH": ("warehouses", "bi-box-seam-fill"),
}

# وحدات الأدوات الثابتة (ليست أقساماً)
_TOOL_MODULES = [
    {"key": "reports", "name": "التقارير", "icon": "bi-bar-chart-line-fill"},
    {"key": "departments", "name": "الأقسام", "icon": "bi-diagram-3"},
    {"key": "users", "name": "المستخدمون", "icon": "bi-person-gear"},
    {"key": "settings", "name": "الاعدادات", "icon": "bi-gear"},
    {"key": "recycle", "name": "سلة المحذوفات", "icon": "bi-trash3"},
]


def sidebar_modules(session):
    """وحدات صلاحيات الشريط تُشتق من الأقسام الفعلية في القاعدة.

    كل قسم فعّال (حالي أو يُضاف لاحقاً) يظهر صفّاً في صفحة الصلاحيات:
    الأقسام المعروفة بمقايضها المعرّفة أعلاه، وغيرها بمفتاح dept_<CODE>.
    """
    modules = [{"key": "dashboard", "name": "الرئيسية", "icon": "bi-house"}]
    depts = session.query(Department).filter(
        Department.is_deleted == False
    ).order_by(Department.sort_order).all()
    for dept in depts:
        code = (dept.code or "").strip().upper()
        mapped = _SECTION_MODULE_KEYS.get(code)
        if mapped:
            key, icon = mapped
        else:
            safe = re.sub(r"[^A-Z0-9]", "", code) or f"ID{dept.id}"
            key, icon = f"dept_{safe}", "bi-diagram-3"
        modules.append({"key": key, "name": dept.name_ar, "icon": icon})
    modules.extend(_TOOL_MODULES)
    return modules


def _apply_marks(session, user):
    """رفع/حذف توقيع وختم المستخدم من بيانات الطلب الحالية (بدون commit).

    يعيد رسالة خطأ عربية أو None. رفع صورة جديدة يسبق الحذف، وإهمال
    خيار الحذف إذا رُفع ملف جديد في نفس الطلب.
    v2.54: يكتب في الملف وفي جدول signs معاً، والحذف يحذف الاثنين.
    """
    error = None

    sig_file = request.files.get("signature_image")
    if sig_file and sig_file.filename:
        try:
            new_path, sig_data = save_image_upload(
                sig_file, "users/signatures", remove_bg=True, return_data=True
            )
        except ValueError as e:
            error = str(e)
        else:
            delete_upload(user.signature_path)
            user.signature_path = new_path
            store_sign(user, "signature", sig_data,
                       filename=os.path.basename(new_path), session=session)
    elif request.form.get("delete_signature") == "on":
        if user.signature_path:
            delete_upload(user.signature_path)
            user.signature_path = None
        delete_sign(user, "signature", session=session)

    stamp_file = request.files.get("stamp_image")
    if stamp_file and stamp_file.filename:
        try:
            new_path, stamp_data = save_image_upload(
                stamp_file, "users/stamps", remove_bg=True, return_data=True
            )
        except ValueError as e:
            error = str(e)
        else:
            delete_upload(user.stamp_path)
            user.stamp_path = new_path
            store_sign(user, "stamp", stamp_data,
                       filename=os.path.basename(new_path), session=session)
    elif request.form.get("delete_stamp") == "on":
        if user.stamp_path:
            delete_upload(user.stamp_path)
            user.stamp_path = None
        delete_sign(user, "stamp", session=session)

    return error


@users_bp.route("/")
@login_required
def users_list():
    session = get_web_session()
    users = session.query(User).filter(User.is_deleted == False).order_by(User.created_at.desc()).all()
    for u in users:
        if u.department_id:
            u._dept = session.query(Department).filter(Department.id == u.department_id).first()
        else:
            u._dept = None
    return render_template("users/list.html", users=users)


@users_bp.route("/add", methods=["GET", "POST"])
@login_required
def users_add():
    session = get_web_session()
    roles = session.query(Role).filter(Role.is_active == True).all()
    departments = session.query(Department).filter(Department.is_deleted == False).all()

    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        full_name_ar = request.form.get("full_name_ar", "").strip()
        role_id = request.form.get("role_id", "").strip()

        if not username or not password or not full_name_ar:
            flash("اسم المستخدم وكلمة المرور والاسم مطلوبة", "danger")
            return render_template("users/form.html", roles=roles, departments=departments, user=None, sidebar_modules=sidebar_modules(session))

        sig_path = None
        stamp_path = None
        sig_data = None
        stamp_data = None
        try:
            sig_file = request.files.get("signature_image")
            if sig_file and sig_file.filename:
                sig_path, sig_data = save_image_upload(
                    sig_file, "users/signatures", remove_bg=True, return_data=True
                )
            stamp_file = request.files.get("stamp_image")
            if stamp_file and stamp_file.filename:
                stamp_path, stamp_data = save_image_upload(
                    stamp_file, "users/stamps", remove_bg=True, return_data=True
                )
        except ValueError as e:
            delete_upload(sig_path)
            delete_upload(stamp_path)
            flash(str(e), "danger")
            return render_template("users/form.html", roles=roles, departments=departments, user=None, sidebar_modules=sidebar_modules(session))

        auth_service = AuthService(session)
        try:
            user = auth_service.create_user(
                username=username,
                password=password,
                full_name_ar=full_name_ar,
                role_id=role_id or None,
                full_name_en=request.form.get("full_name_en", "").strip() or None,
                email=request.form.get("email", "").strip() or None,
                phone=request.form.get("phone", "").strip() or None,
                department_id=request.form.get("department_id", "").strip() or None,
                created_by=current_user.id,
            )
            session.flush()

            user.job_title = request.form.get("job_title", "").strip() or None
            if sig_path:
                user.signature_path = sig_path
            if stamp_path:
                user.stamp_path = stamp_path
            if sig_data:
                store_sign(user, "signature", sig_data,
                           filename=os.path.basename(sig_path), session=session)
            if stamp_data:
                store_sign(user, "stamp", stamp_data,
                           filename=os.path.basename(stamp_path), session=session)

            for mod in sidebar_modules(session):
                perm = UserSidebarPermission(
                    user_id=user.id,
                    module_name=mod["key"],
                    can_view=request.form.get(f"sidebar_{mod['key']}_view") == "on",
                    can_add=request.form.get(f"sidebar_{mod['key']}_add") == "on",
                    can_edit=request.form.get(f"sidebar_{mod['key']}_edit") == "on",
                    can_delete=request.form.get(f"sidebar_{mod['key']}_delete") == "on",
                )
                session.add(perm)

            # v2.63: صلاحيات سجل تقارير الطباعة (رؤية القائمة + فتح/إعادة الطباعة)
            for _key, _field in (("printlogs", "printlog_view"), ("printlogs_open", "printlog_open")):
                session.add(UserSidebarPermission(
                    user_id=user.id,
                    module_name=_key,
                    can_view=request.form.get(_field) == "on",
                    can_add=False,
                    can_edit=False,
                    can_delete=False,
                ))

            # v2.69: صلاحية إظهار أدوات تعديل القيمة المالية في التسويق التجاري
            session.add(UserSidebarPermission(
                user_id=user.id,
                module_name="mkt_adjust",
                can_view=request.form.get("mkt_adjust_view") == "on",
                can_add=False,
                can_edit=False,
                can_delete=False,
            ))

            # v2.87: صلاحية قسمة عمولة السائق (إضافة سطر البديل بنسبة 50%)
            session.add(UserSidebarPermission(
                user_id=user.id,
                module_name="mkt_split",
                can_view=request.form.get("mkt_split_view") == "on",
                can_add=False,
                can_edit=False,
                can_delete=False,
            ))

            for dept in departments:
                if request.form.get(f"corr_{dept.id}_send") or request.form.get(f"corr_{dept.id}_receive"):
                    corr = UserCorrespondencePermission(
                        user_id=user.id,
                        target_department_id=dept.id,
                        can_send=request.form.get(f"corr_{dept.id}_send") == "on",
                        can_receive=request.form.get(f"corr_{dept.id}_receive") == "on",
                    )
                    session.add(corr)

            for dept in departments:
                dept.can_view_meetings = request.form.get(f"agenda_{dept.id}_view") == "on"

            session.commit()
            flash(f"تم إضافة المستخدم {username} بنجاح", "success")
            return redirect(url_for("users.users_list"))
        except Exception as e:
            flash(f"خطأ في إنشاء المستخدم: {str(e)}", "danger")

    return render_template("users/form.html", roles=roles, departments=departments, user=None, sidebar_modules=sidebar_modules(session))


@users_bp.route("/<id>/edit", methods=["GET", "POST"])
@login_required
def users_edit(id):
    session = get_web_session()
    user = session.query(User).filter(User.id == id, User.is_deleted == False).first()
    if not user:
        flash("المستخدم غير موجود", "danger")
        return redirect(url_for("users.users_list"))

    roles = session.query(Role).filter(Role.is_active == True).all()
    departments = session.query(Department).filter(Department.is_deleted == False).all()

    sidebar_perms = {}
    for sp in session.query(UserSidebarPermission).filter(UserSidebarPermission.user_id == id).all():
        sidebar_perms[sp.module_name] = sp

    corr_perms = {}
    for cp in session.query(UserCorrespondencePermission).filter(UserCorrespondencePermission.user_id == id).all():
        corr_perms[cp.target_department_id] = cp

    if request.method == "POST":
        full_name_ar = request.form.get("full_name_ar", "").strip()
        if not full_name_ar:
            flash("الاسم مطلوب", "danger")
            return render_template("users/form.html", roles=roles, departments=departments, user=user, sidebar_modules=sidebar_modules(session), sidebar_perms=sidebar_perms, corr_perms=corr_perms)

        user.full_name_ar = full_name_ar
        user.full_name_en = request.form.get("full_name_en", "").strip() or None
        user.email = request.form.get("email", "").strip() or None
        user.phone = request.form.get("phone", "").strip() or None
        user.role_id = request.form.get("role_id", "").strip() or None
        user.department_id = request.form.get("department_id", "").strip() or None
        user.job_title = request.form.get("job_title", "").strip() or None
        user.updated_by = current_user.id

        new_password = request.form.get("new_password", "").strip()
        if new_password:
            from src.core.security.auth_service import hash_password
            user.password_hash = hash_password(new_password)

        for mod in sidebar_modules(session):
            existing = session.query(UserSidebarPermission).filter(
                UserSidebarPermission.user_id == id,
                UserSidebarPermission.module_name == mod["key"]
            ).first()
            if existing:
                existing.can_view = request.form.get(f"sidebar_{mod['key']}_view") == "on"
                existing.can_add = request.form.get(f"sidebar_{mod['key']}_add") == "on"
                existing.can_edit = request.form.get(f"sidebar_{mod['key']}_edit") == "on"
                existing.can_delete = request.form.get(f"sidebar_{mod['key']}_delete") == "on"
            else:
                perm = UserSidebarPermission(
                    user_id=id,
                    module_name=mod["key"],
                    can_view=request.form.get(f"sidebar_{mod['key']}_view") == "on",
                    can_add=request.form.get(f"sidebar_{mod['key']}_add") == "on",
                    can_edit=request.form.get(f"sidebar_{mod['key']}_edit") == "on",
                    can_delete=request.form.get(f"sidebar_{mod['key']}_delete") == "on",
                )
                session.add(perm)

        # v2.63: صلاحيات سجل تقارير الطباعة (upsert)
        for _key, _field in (("printlogs", "printlog_view"), ("printlogs_open", "printlog_open")):
            _val = request.form.get(_field) == "on"
            _existing = session.query(UserSidebarPermission).filter(
                UserSidebarPermission.user_id == id,
                UserSidebarPermission.module_name == _key
            ).first()
            if _existing:
                _existing.can_view = _val
                _existing.can_add = _existing.can_edit = _existing.can_delete = False
            else:
                session.add(UserSidebarPermission(
                    user_id=id,
                    module_name=_key,
                    can_view=_val,
                    can_add=False,
                    can_edit=False,
                    can_delete=False,
                ))

        # v2.69: صلاحية إظهار أدوات تعديل القيمة المالية في التسويق التجاري (upsert)
        _mkt_val = request.form.get("mkt_adjust_view") == "on"
        _mkt_existing = session.query(UserSidebarPermission).filter(
            UserSidebarPermission.user_id == id,
            UserSidebarPermission.module_name == "mkt_adjust"
        ).first()
        if _mkt_existing:
            _mkt_existing.can_view = _mkt_val
            _mkt_existing.can_add = _mkt_existing.can_edit = _mkt_existing.can_delete = False
        else:
            session.add(UserSidebarPermission(
                user_id=id,
                module_name="mkt_adjust",
                can_view=_mkt_val,
                can_add=False,
                can_edit=False,
                can_delete=False,
            ))

        # v2.87: صلاحية قسمة عمولة السائق — إضافة سطر البديل بنسبة 50% (upsert)
        _split_val = request.form.get("mkt_split_view") == "on"
        _split_existing = session.query(UserSidebarPermission).filter(
            UserSidebarPermission.user_id == id,
            UserSidebarPermission.module_name == "mkt_split"
        ).first()
        if _split_existing:
            _split_existing.can_view = _split_val
            _split_existing.can_add = _split_existing.can_edit = _split_existing.can_delete = False
        else:
            session.add(UserSidebarPermission(
                user_id=id,
                module_name="mkt_split",
                can_view=_split_val,
                can_add=False,
                can_edit=False,
                can_delete=False,
            ))

        for dept in departments:
            existing_corr = session.query(UserCorrespondencePermission).filter(
                UserCorrespondencePermission.user_id == id,
                UserCorrespondencePermission.target_department_id == dept.id
            ).first()
            has_perm = request.form.get(f"corr_{dept.id}_send") == "on" or request.form.get(f"corr_{dept.id}_receive") == "on"
            if has_perm:
                if existing_corr:
                    existing_corr.can_send = request.form.get(f"corr_{dept.id}_send") == "on"
                    existing_corr.can_receive = request.form.get(f"corr_{dept.id}_receive") == "on"
                else:
                    corr = UserCorrespondencePermission(
                        user_id=id,
                        target_department_id=dept.id,
                        can_send=request.form.get(f"corr_{dept.id}_send") == "on",
                        can_receive=request.form.get(f"corr_{dept.id}_receive") == "on",
                    )
                    session.add(corr)
            elif existing_corr:
                session.delete(existing_corr)

        for dept in departments:
            dept.can_view_meetings = request.form.get(f"agenda_{dept.id}_view") == "on"

        marks_error = _apply_marks(session, user)
        session.commit()
        if marks_error:
            flash(marks_error, "danger")
        flash(f"تم تعديل بيانات المستخدم {user.username} بنجاح", "success")
        return redirect(url_for("users.users_list"))

    return render_template("users/form.html", roles=roles, departments=departments, user=user, sidebar_modules=sidebar_modules(session), sidebar_perms=sidebar_perms, corr_perms=corr_perms)


@users_bp.route("/<id>/delete", methods=["POST"])
@login_required
def users_delete(id):
    session = get_web_session()
    user = session.query(User).filter(User.id == id, User.is_deleted == False).first()
    if user:
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(session, "user", user.id, item_number=user.username, item_title=user.full_name_ar)
        user.is_deleted = True
        from datetime import datetime
        user.deleted_at = datetime.utcnow()
        user.deleted_by = current_user.id
        session.commit()
        flash(f"تم حذف المستخدم {user.username} بنجاح", "success")
    else:
        flash("لم يتم العثور على المستخدم", "danger")
    return redirect(url_for("users.users_list"))


@users_bp.route("/<id>/reset-password", methods=["POST"])
@login_required
def users_reset_password(id):
    session = get_web_session()
    user = session.query(User).filter(User.id == id, User.is_deleted == False).first()
    if not user:
        flash("المستخدم غير موجود", "danger")
        return redirect(url_for("users.users_list"))

    new_password = request.form.get("new_password", "").strip()
    if not new_password:
        flash("كلمة المرور الجديدة مطلوبة", "danger")
        return redirect(url_for("users.users_list"))

    auth_service = AuthService(session)
    if auth_service.change_password(id, new_password):
        session.commit()
        flash(f"تم إعادة تعيين كلمة مرور المستخدم {user.username} بنجاح", "success")
    else:
        flash("فشل في إعادة تعيين كلمة المرور", "danger")

    return redirect(url_for("users.users_list"))


@users_bp.route("/profile")
@login_required
def profile():
    return render_template("users/profile.html")


@users_bp.route("/profile/marks", methods=["POST"])
@login_required
def profile_marks():
    session = get_web_session()
    user = session.query(User).filter(User.id == current_user.id, User.is_deleted == False).first()
    if not user:
        flash("المستخدم غير موجود", "danger")
        return redirect(url_for("users.profile"))

    error = _apply_marks(session, user)
    session.commit()
    if _is_xhr():
        return jsonify(ok=error is None, message=error or "تم تحديث التوقيع والختم بنجاح", **_marks_urls(user))
    if error:
        flash(error, "danger")
    else:
        flash("تم تحديث التوقيع والختم بنجاح", "success")
    return redirect(url_for("users.profile"))


@users_bp.route("/<id>/marks", methods=["POST"])
@login_required
def user_marks(id):
    """رفع/حذف توقيع وختم مستخدم آخر (نموذج التعديل) — يدعم XHR."""
    session = get_web_session()
    user = session.query(User).filter(User.id == id, User.is_deleted == False).first()
    if not user:
        if _is_xhr():
            return jsonify(ok=False, message="المستخدم غير موجود"), 404
        flash("المستخدم غير موجود", "danger")
        return redirect(url_for("users.users_list"))

    error = _apply_marks(session, user)
    session.commit()
    message = error or f"تم تحديث التوقيع والختم للمستخدم {user.username}"
    if _is_xhr():
        return jsonify(ok=error is None, message=message, **_marks_urls(user))
    flash(message, "danger" if error else "success")
    return redirect(url_for("users.users_edit", id=id))


@users_bp.route("/marks/preview", methods=["POST"])
@login_required
def marks_preview():
    """زر الذكاء الاصطناعي: يستخرج التوقيع/الختم فقط — خلفية شفافة وقصّ على المحتوى.

    reason: 'stripped' (استُخرج المحتوى) | 'already' (شفافة أصلاً) | 'kept' (تعذّر الاستخراج).
    """
    import base64
    import mimetypes

    f = request.files.get("file")
    if not f or not f.filename:
        return jsonify(ok=False, message="لم يتم اختيار ملف"), 400
    try:
        data, ext = validate_image_data(f)
    except ValueError as e:
        return jsonify(ok=False, message=str(e)), 400

    stripped = strip_image_background(data)
    if stripped is not None:
        out, reason = stripped, "stripped"
    elif _image_has_transparency(data):
        out, reason = data, "already"
    else:
        out, reason = data, "kept"

    mime = "image/png" if reason == "stripped" else (mimetypes.guess_type(f.filename)[0] or "image/png")
    return jsonify(
        ok=True,
        image=f"data:{mime};base64,{base64.b64encode(out).decode()}",
        stripped=stripped is not None,
        reason=reason,
    )


@users_bp.route("/<id>/media/<kind>")
@login_required
def user_media(id, kind):
    session = get_web_session()
    user = session.query(User).filter(User.id == id).first()
    if not user:
        abort(404)
    if kind not in ("signature", "stamp"):
        abort(404)
    # v2.54: من جدول signs أولاً — يعيد بناء ملف القرص المفقود أثناء الخدمة
    data = get_sign_bytes(user, kind, session=session)
    if data:
        return send_file(io.BytesIO(data), mimetype=sniff_image_mime(data),
                         download_name=f"{kind}_{user.id}")
    full = resolve_upload(getattr(user, _sign_attr(kind), None))
    if not full:
        abort(404)
    return send_file(full)


@users_bp.route("/marks/<mark_id>/<kind>")
@login_required
def mark_media(mark_id, kind):
    session = get_web_session()
    mark = session.query(ApprovalMark).filter(ApprovalMark.id == mark_id).first()
    if not mark:
        abort(404)
    if kind == "signature":
        rel = mark.signature_path
    elif kind == "stamp":
        rel = mark.stamp_path
    else:
        abort(404)
    full = resolve_upload(rel)
    if not full:
        abort(404)
    return send_file(full)


@users_bp.route("/api/quick-add-role", methods=["POST"])
@login_required
def roles_quick_add():
    from flask import jsonify
    session = get_web_session()
    data = request.get_json()
    name_ar = (data.get("name_ar") or "").strip()
    if not name_ar:
        return jsonify({"success": False, "message": "اسم الدور مطلوب"}), 400

    existing = session.query(Role).filter(Role.name_ar == name_ar).first()
    if existing:
        return jsonify({"success": False, "message": "اسم الدور موجود مسبقاً"})

    name_en = name_ar
    role = Role(
        name=name_en,
        name_ar=name_ar,
    )
    session.add(role)
    session.commit()

    return jsonify({"success": True, "id": role.id, "name_ar": role.name_ar})

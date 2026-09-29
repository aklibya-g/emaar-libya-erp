"""أدوات رفع صور التوقيع والختم والنسخ الثابتة لحظة الاعتماد."""

import io
import os
import shutil
import uuid

UPLOADS_ROOT = os.path.join("data", "uploads")
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_MB = 5


def save_image_upload(file_storage, subdir, max_mb=MAX_IMAGE_MB):
    """يتحقق من ملف مرفوع (صورة فقط) ويحفظه داخل data/uploads/<subdir>/.

    يعيد المسار النسبي بفواصل مائلة مقدّمة. يرفع ValueError برسالة عربية
    عند الرفض (امتداد، حجم، أو ملف تالف).
    """
    filename = getattr(file_storage, "filename", "") or ""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("صيغة الملف غير مسموحة — يُسمح فقط بصور png/jpg/jpeg/webp/gif")

    file_storage.stream.seek(0)
    data = file_storage.stream.read(max_mb * 1024 * 1024 + 1)
    if len(data) > max_mb * 1024 * 1024:
        raise ValueError(f"حجم الملف يتجاوز {max_mb} ميجابايت")

    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.verify()
    except Exception:
        raise ValueError("الملف ليس صورة صالحة")

    rel_dir = os.path.join(UPLOADS_ROOT, subdir)
    os.makedirs(rel_dir, exist_ok=True)
    rel_path = os.path.join(rel_dir, f"{uuid.uuid4().hex}{ext}").replace("\\", "/")
    with open(rel_path, "wb") as f:
        f.write(data)
    return rel_path


def resolve_upload(rel_path):
    """يحوّل مساراً نسبياً إلى مسار مطلق محصور داخل data/uploads/ (أو None)."""
    if not rel_path:
        return None
    norm = os.path.normpath(rel_path)
    root = os.path.normpath(UPLOADS_ROOT)
    if os.path.isabs(norm) or not (norm == root or norm.startswith(root + os.sep)):
        return None
    full = os.path.abspath(norm)
    return full if os.path.isfile(full) else None


def delete_upload(rel_path):
    """يحذف ملفاً داخل data/uploads/ فقط — يتجاهل أي مسار خارج الشجرة."""
    full = resolve_upload(rel_path)
    if full:
        try:
            os.remove(full)
        except OSError:
            pass


def capture_marks(session, user):
    """يلتقط نسخة ثابتة من توقيع وختم المستخدم ويعيد ApprovalMark.

    ينسخ ملفات الصور إلى data/uploads/marks/ بأسماء مستقلة، فتبقى
    اللقطة كما هي حتى لو حُذف أو استُبدل توقيع المستخدم لاحقاً.
    """
    from src.core.models.base_models import ApprovalMark

    mark = ApprovalMark(user_id=user.id)
    session.add(mark)
    session.flush()

    targets = (
        ("signature_path", "signatures"),
        ("stamp_path", "stamps"),
    )
    for attr, kind in targets:
        rel = getattr(user, attr, None)
        full = resolve_upload(rel)
        if full:
            ext = os.path.splitext(full)[1].lower()
            snap_dir = os.path.join(UPLOADS_ROOT, "marks")
            os.makedirs(snap_dir, exist_ok=True)
            snap_rel = os.path.join(snap_dir, f"{kind}_{mark.id}{ext}").replace("\\", "/")
            shutil.copy2(full, os.path.join(os.getcwd(), snap_rel))
            setattr(mark, attr, snap_rel)
    return mark

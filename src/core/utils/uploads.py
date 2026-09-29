"""أدوات رفع صور التوقيع والختم والنسخ الثابتة لحظة الاعتماد."""

import io
import os
import shutil
import uuid

UPLOADS_ROOT = os.path.join("data", "uploads")
ALLOWED_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_MB = 5
_BG_SENTINEL = (255, 0, 255)
_BG_THRESH = 50
_BG_LIGHT = 236
_MAX_MARK_DIM = 2000
_KEEP_MIN_RATIO = 0.995


def strip_image_background(data: bytes):
    """يزيل خلفية الصورة ليعيد PNG شفافاً — فلاود-فيل من الأركان الأربع.

    - يعمل مع أي لون خلفية (الأبيض، الأسود، خلفية صورة تصوير).
    - إذا كانت الخلفية فاتحة تُزال أيضاً البيضاء المتبقية داخل التصميم
      (فتحات الختم والحروف المقلوبة) ليبقى الحبر فقط كما في الختم الحي.
    - يُرجع bytes جديدة (PNG) أو None إذا لم تُعالج (الملف الأصلي يبقى كما هو):
      صورة شفافة أصلاً، زالت فيها >99.5% من البكسلات (صورة شبه فارغة)، أو أي خطأ.
    """
    try:
        from PIL import Image, ImageDraw

        img = Image.open(io.BytesIO(data))
        if img.info.get("transparency") is not None:
            return None
        if "A" in img.getbands():
            alpha_min = img.convert("RGBA").getchannel("A").getextrema()[0]
            if alpha_min < 10:
                return None
        if max(img.size) > _MAX_MARK_DIM:
            img.thumbnail((_MAX_MARK_DIM, _MAX_MARK_DIM))

        rgb = img.convert("RGB")
        w, h = rgb.size
        corners = ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))
        seeds = [rgb.getpixel(xy) for xy in corners]
        for xy in corners:
            ImageDraw.floodfill(rgb, xy, _BG_SENTINEL, thresh=_BG_THRESH)
        bg_light = any(sum(s) / 3.0 > 200 for s in seeds)

        out = []
        removed = 0
        total = w * h
        for (r, g, b) in rgb.getdata():
            if (r, g, b) == _BG_SENTINEL or (bg_light and r >= _BG_LIGHT and g >= _BG_LIGHT and b >= _BG_LIGHT):
                out.append((r, g, b, 0))
                removed += 1
            else:
                out.append((r, g, b, 255))
        if removed == 0 or removed > total * _KEEP_MIN_RATIO:
            return None

        res = Image.new("RGBA", (w, h))
        res.putdata(out)
        buf = io.BytesIO()
        res.save(buf, "PNG")
        return buf.getvalue()
    except Exception:
        return None


def validate_image_data(file_storage, max_mb=MAX_IMAGE_MB):
    """يتحقق من ملف مرفوع (امتداد صورة + حجم + فحص Pillow).

    يعيد (بيانات_خامة, امتداد_صغير) أو يرفع ValueError برسالة عربية.
    """
    filename = getattr(file_storage, "filename", "") or ""
    ext = os.path.splitext(filename)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        raise ValueError("صيغة الملف غير مسموحة — يُسمح فقط بصور png/jpg/jpeg/webp/gif")

    file_storage.stream.seek(0)
    data = file_storage.stream.read(max_mb * 1024 * 1024 + 1)
    if not data:
        raise ValueError("الملف فارغ")
    if len(data) > max_mb * 1024 * 1024:
        raise ValueError(f"حجم الملف يتجاوز {max_mb} ميجابايت")

    try:
        from PIL import Image

        img = Image.open(io.BytesIO(data))
        img.verify()
    except Exception:
        raise ValueError("الملف ليس صورة صالحة")
    return data, ext


def save_image_upload(file_storage, subdir, max_mb=MAX_IMAGE_MB, remove_bg=False):
    """يتحقق من ملف مرفوع (صورة فقط) ويحفظه داخل data/uploads/<subdir>/.

    يعيد المسار النسبي بفواصل مائلة مقدّمة. يرفع ValueError برسالة عربية
    عند الرفض (امتداد، حجم، أو ملف تالف).
    مع remove_bg=True تُزال خلفية الصورة وتُحفظ PNG شفافة (وتصبح الامتداد .png).
    """
    data, ext = validate_image_data(file_storage, max_mb=max_mb)

    if remove_bg:
        stripped = strip_image_background(data)
        if stripped is not None:
            data = stripped
            ext = ".png"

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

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
_BG_LIGHT_LUM = 160
_ALPHA_T0 = 30
_ALPHA_SPAN = 70
_MIN_MARK_PX = 40
_MAX_MARK_DIM = 2000


def strip_image_background(data: bytes):
    """يزيل خلفية الصورة ويستخرج التوقيع/الختم فقط — يعيد PNG شفافاً مقصوصاً أو None.

    (v2.52 — استخراج المحتوى بدل الإزالة السطحية)
    - خلفية فاتحة (ورق، لقطة شاشة، مسح ضوئي): فيلاود-فيل متعدد البذور من الحدود
      ثم ألفا ناعم حسب البعد عن ألوان الخلفية — يزيل الظلال والبياض داخل حلقات
      التوقيع ويحافظ على حواف الحبر (شفافية متدرجة بدل الحواف المقطوعة).
    - خلفية داكنة: يُزال المتصل بالحدود فقط (دون المساس بمحتوى الورقة).
    - صورة شفافة أصلاً: لا يُمسّ محتواها.
    - يُقصّ الناتج إلى حدود التوقيع/الختم نفسه مع هامش صغير — فتستخرج «التوقيع
      فقط» أو «الختم فقط» بلا أي أثر للصفحة حوله.
    - يُرجع None إذا لم يُزل شيء (لون مصمت واحد) أو إذا لم يبقَ محتوى ظاهر
      (أقل من _MIN_MARK_PX بكسل) — أي أن حارس «99.5%» القديم أُلغي، فالتوقيع
      الرفيع على صفحة كاملة (خلفية >99.9%) صار يُستخرج كما ينبغي.
    """
    try:
        from PIL import Image, ImageDraw

        img = Image.open(io.BytesIO(data))
        real_alpha = img.info.get("transparency") is not None
        if "A" in img.getbands() and img.convert("RGBA").getchannel("A").getextrema()[0] < 10:
            real_alpha = True
        if max(img.size) > _MAX_MARK_DIM:
            img.thumbnail((_MAX_MARK_DIM, _MAX_MARK_DIM))
        rgba = img.convert("RGBA")
        w, h = rgba.size
        if w < 4 or h < 4:
            return None

        if real_alpha:
            alpha = rgba.getchannel("A")
        else:
            rgb = rgba.convert("RGB")
            step = max(1, min(w, h) // 16)
            border_pts = []
            for x in range(0, w, step):
                border_pts += [(x, 0), (x, h - 1)]
            for y in range(0, h, step):
                border_pts += [(0, y), (w - 1, y)]

            groups = []
            for xy in border_pts:
                c = rgb.getpixel(xy)
                for g in groups:
                    if abs(c[0] - g[0][0]) + abs(c[1] - g[0][1]) + abs(c[2] - g[0][2]) <= 24:
                        g[1].append(xy)
                        break
                else:
                    groups.append([c, [xy]])
            min_count = max(1, int(len(border_pts) * 0.10))
            kept = [g for g in groups if len(g[1]) >= min_count] or [max(groups, key=lambda g: len(g[1]))]
            kept = kept[:8]
            seeds = [g[0] for g in kept]
            avg_lum = sum(sum(c) / 3.0 for c in seeds) / len(seeds)
            bg_light = avg_lum >= _BG_LIGHT_LUM

            work = rgb.copy()
            for g in kept:
                for xy in g[1]:
                    if work.getpixel(xy) != _BG_SENTINEL:
                        ImageDraw.floodfill(work, xy, _BG_SENTINEL, thresh=_BG_THRESH)

            mask = list(work.getdata())
            out_alpha = bytearray(w * h)
            for i, (m, c) in enumerate(zip(mask, rgb.getdata())):
                if m == _BG_SENTINEL:
                    out_alpha[i] = 0
                elif not bg_light:
                    out_alpha[i] = 255
                else:
                    d = min(max(abs(c[0] - s[0]), abs(c[1] - s[1]), abs(c[2] - s[2])) for s in seeds)
                    out_alpha[i] = 0 if d <= _ALPHA_T0 else min(255, (d - _ALPHA_T0) * 255 // _ALPHA_SPAN)
            alpha = Image.frombytes("L", (w, h), bytes(out_alpha))

        a_data = list(alpha.getdata())
        if all(a >= 8 for a in a_data):
            return None  # لم يُزل أي شيء (لون مصمت)
        if sum(1 for a in a_data if a >= 8) < _MIN_MARK_PX:
            return None  # لا يوجد توقيع/ختم ظاهر

        bbox = alpha.point(lambda v: 255 if v >= 24 else 0).getbbox()
        if not bbox:
            return None
        pad = max(3, round(max(bbox[2] - bbox[0], bbox[3] - bbox[1]) * 0.04))
        box = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
               min(w, bbox[2] + pad), min(h, bbox[3] + pad))

        res = rgba.copy()
        res.putalpha(alpha)
        res = res.crop(box)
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


def sniff_image_mime(data: bytes) -> str:
    """يحدد نوع صورة من بايتاتها (v2.54 — لخدمة BLOB من جدول signs)."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"BM":
        return "image/bmp"
    return "application/octet-stream"


def write_upload_bytes(subdir, data, ext=".png"):
    """يكتب بايتات صورة داخل data/uploads/<subdir>/ ويعيد المسار النسبي (v2.54)."""
    rel_dir = os.path.join(UPLOADS_ROOT, subdir)
    os.makedirs(rel_dir, exist_ok=True)
    rel_path = os.path.join(rel_dir, f"{uuid.uuid4().hex}{ext}").replace("\\", "/")
    with open(rel_path, "wb") as f:
        f.write(data)
    return rel_path


def restore_upload_bytes(rel_path, data) -> bool:
    """يعيد كتابة ملفاً داخل الشجرة بالمسار النسبي نفسه (تعافٍ — v2.54).

    يعيد True إن كُتب الملف، أو False لو كان المسار خارج data/uploads.
    """
    if not rel_path:
        return False
    norm = os.path.normpath(rel_path)
    root = os.path.normpath(UPLOADS_ROOT)
    if os.path.isabs(norm) or not (norm == root or norm.startswith(root + os.sep)):
        return False
    if os.path.splitext(norm)[1] not in ALLOWED_IMAGE_EXTS:
        return False
    os.makedirs(os.path.dirname(norm), exist_ok=True)
    with open(norm, "wb") as f:
        f.write(data)
    return True


def save_image_upload(file_storage, subdir, max_mb=MAX_IMAGE_MB, remove_bg=False, return_data=False):
    """يتحقق من ملف مرفوع (صورة فقط) ويحفظه داخل data/uploads/<subdir>/.

    يعيد المسار النسبي بفواصل مائلة مقدّمة. يرفع ValueError برسالة عربية
    عند الرفض (امتداد، حجم، أو ملف تالف).
    مع remove_bg=True تُزال خلفية الصورة وتُحفظ PNG شفافاً (وتصبح الامتداد .png).
    مع return_data=True يعيد (المسار, البايتات) لتخزينها في جدول signs (v2.54).
    """
    data, ext = validate_image_data(file_storage, max_mb=max_mb)

    if remove_bg:
        stripped = strip_image_background(data)
        if stripped is not None:
            data = stripped
            ext = ".png"

    rel_path = write_upload_bytes(subdir, data, ext=ext)
    return (rel_path, data) if return_data else rel_path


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

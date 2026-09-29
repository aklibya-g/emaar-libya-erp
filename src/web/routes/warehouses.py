"""قسم المخازن — لوحة تحكم + مخازن + أصناف + موردون + معاملات.

كل تعديل على كميات الأصناف يمر حصراً عبر src/modules/warehouses/service.py.
مسارات الكتابة متاحة لمدير النظام أو مستخدمي وسمة «المستودعات» فقط.
"""
from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from src.core.database.connection import get_web_session
from src.core.models.base_models import (
    Department,
    Employee,
    Item,
    ItemCategory,
    ItemUnit,
    StockTransaction,
    Supplier,
    UserSidebarPermission,
    Warehouse,
)
from src.core.repositories.base_repository import BaseRepository
from src.modules.warehouses.service import StockError, post_transaction

warehouses_bp = Blueprint("warehouses", __name__, url_prefix="/warehouses")


# ------------------------------------------------------------------
# الصلاحيات
# ------------------------------------------------------------------
def _can_warehouse() -> bool:
    if not current_user.is_authenticated:
        return False
    try:
        from src.web.app import user_is_admin
        if user_is_admin(current_user):
            return True
    except Exception:
        pass
    session = get_web_session()
    perm = session.query(UserSidebarPermission).filter(
        UserSidebarPermission.user_id == current_user.id,
        UserSidebarPermission.module_name == "warehouses",
        UserSidebarPermission.can_view == True,  # noqa: E712
    ).first()
    return bool(perm)


def _require_warehouse():
    """يُرجع استجابة redirect عند المنع، أو None عند السماح."""
    if _can_warehouse():
        return None
    flash("هذه العملية متاحة لمدير النظام أو مستخدمي المستودعات فقط", "danger")
    return redirect(url_for("warehouses.warehouses_dashboard"))


def _f(val) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return 0.0


# ------------------------------------------------------------------
# لوحة التحكم
# ------------------------------------------------------------------
@warehouses_bp.route("/")
@login_required
def warehouses_dashboard():
    session = get_web_session()
    items = session.query(Item).filter(Item.is_deleted == False).all()  # noqa: E712
    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    total_value = sum((i.current_quantity or 0) * (i.unit_price or 0) for i in items)
    low_items = [
        i
        for i in items
        if (i.min_quantity or 0) > 0 and (i.current_quantity or 0) <= i.min_quantity
    ]
    damaged_total = sum(i.damaged_quantity or 0 for i in items)
    today = date.today()
    today_tx = (
        session.query(func.count(StockTransaction.id))
        .filter(StockTransaction.date == today)
        .scalar()
        or 0
    )
    recent_tx = (
        session.query(StockTransaction)
        .order_by(StockTransaction.created_at.desc())
        .limit(10)
        .all()
    )
    return render_template(
        "warehouses/dashboard.html",
        items=items,
        warehouses=warehouses,
        total_value=total_value,
        low_items=low_items,
        damaged_total=damaged_total,
        today_tx=today_tx,
        recent_tx=recent_tx,
        active_tab="dashboard",
    )


# ------------------------------------------------------------------
# المخازن
# ------------------------------------------------------------------
@warehouses_bp.route("/list")
@login_required
def warehouses_list():
    session = get_web_session()
    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    employees = (
        session.query(Employee)
        .filter(Employee.is_deleted == False, Employee.is_active == True)  # noqa: E712
        .all()
    )
    departments = (
        session.query(Department)
        .filter(Department.is_deleted == False, Department.is_active == True)  # noqa: E712
        .all()
    )
    existing_codes = {w.code for w in warehouses}
    n = 1
    while f"WH-{n:03d}" in existing_codes:
        n += 1
    return render_template(
        "warehouses/list.html",
        warehouses=warehouses,
        employees=employees,
        departments=departments,
        next_code=f"WH-{n:03d}",
        can_write=_can_warehouse(),
        active_tab="list",
    )


@warehouses_bp.route("/add", methods=["POST"])
@login_required
def warehouses_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    name_ar = request.form.get("name_ar", "").strip()
    code = request.form.get("code", "").strip()
    if not name_ar or not code:
        flash("اسم المخزن وكوده مطلوبان", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    if session.query(Warehouse).filter(Warehouse.code == code).first():
        flash(f"كود المخزن {code} مستخدم من قبل", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    BaseRepository(session, Warehouse).create(
        code=code,
        name_ar=name_ar,
        name_en=request.form.get("name_en", "").strip() or None,
        location=request.form.get("location", "").strip() or None,
        manager_id=request.form.get("manager_id", "").strip() or None,
        department_id=request.form.get("department_id", "").strip() or None,
        description=request.form.get("description", "").strip() or None,
        status=request.form.get("status", "active"),
        created_by=current_user.id,
    )
    session.commit()
    flash(f"تمت إضافة المخزن {name_ar} بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_list"))


@warehouses_bp.route("/<id>/edit", methods=["POST"])
@login_required
def warehouses_edit(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    wh = session.query(Warehouse).filter(Warehouse.id == id).first()
    if not wh:
        flash("المخزن غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    code = request.form.get("code", "").strip() or wh.code
    conflict = (
        session.query(Warehouse).filter(Warehouse.code == code, Warehouse.id != id).first()
    )
    if conflict:
        flash(f"كود المخزن {code} مستخدم من قبل", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    BaseRepository(session, Warehouse).update(
        id,
        code=code,
        name_ar=request.form.get("name_ar", "").strip() or wh.name_ar,
        name_en=request.form.get("name_en", "").strip() or None,
        location=request.form.get("location", "").strip() or None,
        manager_id=request.form.get("manager_id", "").strip() or None,
        department_id=request.form.get("department_id", "").strip() or None,
        description=request.form.get("description", "").strip() or None,
        status=request.form.get("status", "active"),
        updated_by=current_user.id,
    )
    session.commit()
    flash("تم تعديل المخزن بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_list"))


@warehouses_bp.route("/<id>/delete", methods=["POST"])
@login_required
def warehouses_delete(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    wh = session.query(Warehouse).filter(Warehouse.id == id).first()
    if not wh:
        flash("المخزن غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    items_count = (
        session.query(func.count(Item.id))
        .filter(Item.warehouse_id == id, Item.is_deleted == False)  # noqa: E712
        .scalar()
        or 0
    )
    if items_count:
        flash(f"لا يمكن حذف المخزن — يوجد {items_count} صنف مرتبط به", "danger")
        return redirect(url_for("warehouses.warehouses_list"))
    BaseRepository(session, Warehouse).delete(id, soft=True)
    session.commit()
    flash("تم حذف المخزن بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_list"))


# ------------------------------------------------------------------
# الأصناف
# ------------------------------------------------------------------
@warehouses_bp.route("/items")
@login_required
def warehouses_items():
    search = request.args.get("search", "").strip()
    warehouse_id = request.args.get("warehouse_id", "").strip()
    low_only = request.args.get("low", "").strip() == "1"
    session = get_web_session()
    q = session.query(Item).filter(Item.is_deleted == False)  # noqa: E712
    if search:
        q = q.filter(
            or_(Item.name_ar.ilike(f"%{search}%"), Item.code.ilike(f"%{search}%"))
        )
    if warehouse_id:
        q = q.filter(Item.warehouse_id == warehouse_id)
    items = q.order_by(Item.created_at.desc()).all()
    if low_only:
        items = [
            i
            for i in items
            if (i.min_quantity or 0) > 0
            and (i.current_quantity or 0) <= i.min_quantity
        ]
    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    return render_template(
        "warehouses/items.html",
        items=items,
        warehouses=warehouses,
        search=search,
        warehouse_id=warehouse_id,
        low_only=low_only,
        active_tab="items",
    )


@warehouses_bp.route("/items/add", methods=["GET", "POST"])
@login_required
def warehouses_item_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    categories = (
        session.query(ItemCategory).filter(ItemCategory.is_active == True).all()  # noqa: E712
    )
    units = session.query(ItemUnit).filter(ItemUnit.is_active == True).all()  # noqa: E712
    suppliers = (
        session.query(Supplier).filter(Supplier.is_deleted == False).all()  # noqa: E712
    )

    if request.method == "POST":
        code = request.form.get("code", "").strip()
        name_ar = request.form.get("name_ar", "").strip()
        if not code or not name_ar:
            flash("كود الصنف والاسم بالعربي مطلوبان", "danger")
            return render_template(
                "warehouses/item_form.html",
                warehouses=warehouses,
                categories=categories,
                units=units,
                suppliers=suppliers,
                item=None,
            )
        if session.query(Item).filter(Item.code == code).first():
            flash(f"كود الصنف {code} مستخدم من قبل", "danger")
            return render_template(
                "warehouses/item_form.html",
                warehouses=warehouses,
                categories=categories,
                units=units,
                suppliers=suppliers,
                item=None,
            )
        opening_qty = _f(request.form.get("current_quantity"))
        warehouse_id = request.form.get("warehouse_id", "").strip() or None
        if opening_qty > 0 and not warehouse_id:
            flash("لا يمكن تسجيل رصيد افتتاحي بدون مخزن — اختر المخزن أولاً", "danger")
            return render_template(
                "warehouses/item_form.html",
                warehouses=warehouses,
                categories=categories,
                units=units,
                suppliers=suppliers,
                item=None,
            )
        item = BaseRepository(session, Item).create(
            code=code,
            name_ar=name_ar,
            name_en=request.form.get("name_en", "").strip() or None,
            category_id=request.form.get("category_id", "").strip() or None,
            unit_id=request.form.get("unit_id", "").strip() or None,
            warehouse_id=warehouse_id,
            supplier_id=request.form.get("supplier_id", "").strip() or None,
            min_quantity=_f(request.form.get("min_quantity")),
            max_quantity=_f(request.form.get("max_quantity")),
            current_quantity=0,
            unit_price=_f(request.form.get("unit_price")) or None,
            storage_location=request.form.get("storage_location", "").strip() or None,
            shelf_number=request.form.get("shelf_number", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            status=request.form.get("status", "active"),
            created_by=current_user.id,
        )
        if opening_qty > 0:
            post_transaction(
                session,
                item=item,
                transaction_type="IN",
                quantity=opening_qty,
                unit_price=item.unit_price,
                reference_type="OPENING",
                notes="رصيد افتتاحي عند إنشاء الصنف",
                employee_id=current_user.employee_id,
            )
        session.commit()
        flash(f"تم إضافة الصنف {name_ar} بنجاح", "success")
        return redirect(url_for("warehouses.warehouses_items"))

    return render_template(
        "warehouses/item_form.html",
        warehouses=warehouses,
        categories=categories,
        units=units,
        suppliers=suppliers,
        item=None,
    )


@warehouses_bp.route("/items/<id>/edit", methods=["GET", "POST"])
@login_required
def warehouses_item_edit(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    item = session.query(Item).filter(Item.id == id, Item.is_deleted == False).first()  # noqa: E712
    if not item:
        flash("الصنف غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_items"))

    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    categories = (
        session.query(ItemCategory).filter(ItemCategory.is_active == True).all()  # noqa: E712
    )
    units = session.query(ItemUnit).filter(ItemUnit.is_active == True).all()  # noqa: E712
    suppliers = (
        session.query(Supplier).filter(Supplier.is_deleted == False).all()  # noqa: E712
    )

    if request.method == "POST":
        name_ar = request.form.get("name_ar", "").strip()
        code = request.form.get("code", "").strip() or item.code
        if not name_ar:
            flash("الاسم بالعربي مطلوب", "danger")
            return render_template(
                "warehouses/item_form.html",
                warehouses=warehouses,
                categories=categories,
                units=units,
                suppliers=suppliers,
                item=item,
            )
        conflict = (
            session.query(Item).filter(Item.code == code, Item.id != id).first()
        )
        if conflict:
            flash(f"كود الصنف {code} مستخدم من قبل", "danger")
            return render_template(
                "warehouses/item_form.html",
                warehouses=warehouses,
                categories=categories,
                units=units,
                suppliers=suppliers,
                item=item,
            )
        # ملاحظة: الكمية الحالية لا تُعدَّل من النموذج — الحركات وحدها مصدرها
        BaseRepository(session, Item).update(
            id,
            code=code,
            name_ar=name_ar,
            name_en=request.form.get("name_en", "").strip() or None,
            category_id=request.form.get("category_id", "").strip() or None,
            unit_id=request.form.get("unit_id", "").strip() or None,
            warehouse_id=request.form.get("warehouse_id", "").strip() or None,
            supplier_id=request.form.get("supplier_id", "").strip() or None,
            min_quantity=_f(request.form.get("min_quantity")),
            max_quantity=_f(request.form.get("max_quantity")),
            unit_price=_f(request.form.get("unit_price")) or None,
            storage_location=request.form.get("storage_location", "").strip() or None,
            shelf_number=request.form.get("shelf_number", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            status=request.form.get("status", "active"),
            updated_by=current_user.id,
        )
        session.commit()
        flash(f"تم تعديل الصنف {name_ar} بنجاح", "success")
        return redirect(url_for("warehouses.warehouses_items"))

    return render_template(
        "warehouses/item_form.html",
        warehouses=warehouses,
        categories=categories,
        units=units,
        suppliers=suppliers,
        item=item,
    )


@warehouses_bp.route("/items/<id>/delete", methods=["POST"])
@login_required
def warehouses_item_delete(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    tx_count = (
        session.query(func.count(StockTransaction.id))
        .filter(StockTransaction.item_id == id)
        .scalar()
        or 0
    )
    if tx_count:
        flash(
            f"لا يمكن حذف الصنف — يوجد {tx_count} حركة مخزون مسجلة عليه. "
            "استخدم الحالة «غير نشط» بدلاً من الحذف",
            "danger",
        )
        return redirect(url_for("warehouses.warehouses_items"))
    if BaseRepository(session, Item).delete(id, soft=True):
        session.commit()
        flash("تم حذف الصنف بنجاح", "success")
    else:
        flash("لم يتم العثور على الصنف", "danger")
    return redirect(url_for("warehouses.warehouses_items"))


# ------------------------------------------------------------------
# الموردون
# ------------------------------------------------------------------
@warehouses_bp.route("/suppliers")
@login_required
def warehouses_suppliers():
    session = get_web_session()
    suppliers = (
        session.query(Supplier).filter(Supplier.is_deleted == False).order_by(Supplier.created_at.desc()).all()  # noqa: E712
    )
    return render_template(
        "warehouses/suppliers.html", suppliers=suppliers, active_tab="suppliers"
    )


@warehouses_bp.route("/suppliers/add", methods=["POST"])
@login_required
def warehouses_supplier_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    name_ar = request.form.get("name_ar", "").strip()
    if not name_ar:
        flash("اسم المورد مطلوب", "danger")
        return redirect(url_for("warehouses.warehouses_suppliers"))
    BaseRepository(session, Supplier).create(
        name_ar=name_ar,
        name_en=request.form.get("name_en", "").strip() or None,
        contact_person=request.form.get("contact_person", "").strip() or None,
        phone=request.form.get("phone", "").strip() or None,
        email=request.form.get("email", "").strip() or None,
        address=request.form.get("address", "").strip() or None,
        notes=request.form.get("notes", "").strip() or None,
        created_by=current_user.id,
    )
    session.commit()
    flash(f"تمت إضافة المورد {name_ar} بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_suppliers"))


@warehouses_bp.route("/suppliers/<id>/edit", methods=["POST"])
@login_required
def warehouses_supplier_edit(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    sup = session.query(Supplier).filter(Supplier.id == id, Supplier.is_deleted == False).first()  # noqa: E712
    if not sup:
        flash("المورد غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_suppliers"))
    BaseRepository(session, Supplier).update(
        id,
        name_ar=request.form.get("name_ar", "").strip() or sup.name_ar,
        name_en=request.form.get("name_en", "").strip() or None,
        contact_person=request.form.get("contact_person", "").strip() or None,
        phone=request.form.get("phone", "").strip() or None,
        email=request.form.get("email", "").strip() or None,
        address=request.form.get("address", "").strip() or None,
        notes=request.form.get("notes", "").strip() or None,
        updated_by=current_user.id,
    )
    session.commit()
    flash("تم تعديل المورد بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_suppliers"))


@warehouses_bp.route("/suppliers/<id>/delete", methods=["POST"])
@login_required
def warehouses_supplier_delete(id):
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    sup = session.query(Supplier).filter(Supplier.id == id, Supplier.is_deleted == False).first()  # noqa: E712
    if not sup:
        flash("المورد غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_suppliers"))
    items_count = (
        session.query(func.count(Item.id))
        .filter(Item.supplier_id == id, Item.is_deleted == False)  # noqa: E712
        .scalar()
        or 0
    )
    if items_count:
        flash(f"لا يمكن حذف المورد — يوجد {items_count} صنف مرتبط به", "danger")
        return redirect(url_for("warehouses.warehouses_suppliers"))
    BaseRepository(session, Supplier).delete(id, soft=True)
    session.commit()
    flash("تم حذف المورد بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_suppliers"))


# ------------------------------------------------------------------
# التصنيفات والوحدات (إضافة سريعة)
# ------------------------------------------------------------------
def _back_or(default_endpoint: str):
    ref = request.referrer or ""
    if ref and request.host in ref:
        return redirect(ref)
    return redirect(url_for(default_endpoint))


@warehouses_bp.route("/categories/add", methods=["POST"])
@login_required
def warehouses_category_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    name_ar = request.form.get("name_ar", "").strip()
    if not name_ar:
        flash("اسم التصنيف مطلوب", "danger")
        return _back_or("warehouses.warehouses_item_add")
    code = request.form.get("code", "").strip()
    if not code:
        code = f"CAT-{session.query(func.count(ItemCategory.id)).scalar() + 1:03d}"
    if session.query(ItemCategory).filter(ItemCategory.code == code).first():
        flash(f"كود التصنيف {code} مستخدم من قبل", "danger")
        return _back_or("warehouses.warehouses_item_add")
    BaseRepository(session, ItemCategory).create(
        name_ar=name_ar, code=code, created_by=current_user.id
    )
    session.commit()
    flash(f"تمت إضافة التصنيف {name_ar}", "success")
    return _back_or("warehouses.warehouses_item_add")


@warehouses_bp.route("/units/add", methods=["POST"])
@login_required
def warehouses_unit_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    name_ar = request.form.get("name_ar", "").strip()
    if not name_ar:
        flash("اسم الوحدة مطلوب", "danger")
        return _back_or("warehouses.warehouses_item_add")
    BaseRepository(session, ItemUnit).create(name_ar=name_ar, created_by=current_user.id)
    session.commit()
    flash(f"تمت إضافة وحدة القياس {name_ar}", "success")
    return _back_or("warehouses.warehouses_item_add")


# ------------------------------------------------------------------
# المعاملات
# ------------------------------------------------------------------
@warehouses_bp.route("/transactions")
@login_required
def warehouses_transactions():
    session = get_web_session()
    f_type = request.args.get("type", "").strip()
    f_item = request.args.get("item_id", "").strip()
    f_warehouse = request.args.get("warehouse_id", "").strip()
    f_from = request.args.get("date_from", "").strip()
    f_to = request.args.get("date_to", "").strip()

    q = session.query(StockTransaction)
    if f_type:
        q = q.filter(StockTransaction.transaction_type == f_type.upper())
    if f_item:
        q = q.filter(StockTransaction.item_id == f_item)
    if f_warehouse:
        q = q.filter(StockTransaction.warehouse_id == f_warehouse)
    if f_from:
        q = q.filter(StockTransaction.date >= f_from)
    if f_to:
        q = q.filter(StockTransaction.date <= f_to)
    transactions = q.order_by(StockTransaction.created_at.desc()).limit(500).all()

    items = session.query(Item).filter(Item.is_deleted == False).all()  # noqa: E712
    warehouses = (
        session.query(Warehouse).filter(Warehouse.is_deleted == False).all()  # noqa: E712
    )
    return render_template(
        "warehouses/transactions.html",
        transactions=transactions,
        items=items,
        warehouses=warehouses,
        f_type=f_type,
        f_item=f_item,
        f_warehouse=f_warehouse,
        f_from=f_from,
        f_to=f_to,
        active_tab="transactions",
    )


@warehouses_bp.route("/transactions/add", methods=["POST"])
@login_required
def warehouses_transaction_add():
    if (r := _require_warehouse()):
        return r
    session = get_web_session()
    item_id = request.form.get("item_id", "").strip()
    transaction_type = request.form.get("transaction_type", "").strip().upper()
    quantity = request.form.get("quantity", "0").strip()

    if not item_id or not transaction_type or not quantity:
        flash("يرجى ملء جميع الحقول المطلوبة", "danger")
        return redirect(url_for("warehouses.warehouses_transactions"))
    if transaction_type not in ("IN", "OUT", "ADJUST"):
        flash("نوع المعاملة اليدوية يقتصر على: وارد / صادر / تسوية", "danger")
        return redirect(url_for("warehouses.warehouses_transactions"))
    item = session.query(Item).filter(Item.id == item_id, Item.is_deleted == False).first()  # noqa: E712
    if not item:
        flash("الصنف غير موجود", "danger")
        return redirect(url_for("warehouses.warehouses_transactions"))

    tx_date = request.form.get("date", "").strip()
    try:
        parsed_date = date.fromisoformat(tx_date) if tx_date else date.today()
    except ValueError:
        parsed_date = date.today()

    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        flash("كمية غير صالحة", "danger")
        return redirect(url_for("warehouses.warehouses_transactions"))

    try:
        post_transaction(
            session,
            item=item,
            transaction_type=transaction_type,
            quantity=qty,
            tx_date=parsed_date,
            unit_price=_f(request.form.get("unit_price")) or None,
            source=request.form.get("source", "").strip() or None,
            destination=request.form.get("destination", "").strip() or None,
            reference_number=request.form.get("reference_number", "").strip() or None,
            notes=request.form.get("notes", "").strip() or None,
            warehouse_id=item.warehouse_id,
            employee_id=current_user.employee_id,
            commit=True,
        )
    except StockError as e:
        session.rollback()
        flash(str(e), "danger")
        return redirect(url_for("warehouses.warehouses_transactions"))
    flash("تم تسجيل المعاملة بنجاح", "success")
    return redirect(url_for("warehouses.warehouses_transactions"))

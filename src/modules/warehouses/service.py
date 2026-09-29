"""خدمة المخزون الموحدة — كل تعديل على كميات الأصناف يمرّ عبرها.

الأنواع (أحرف كبيرة دائماً):
    IN      وارد (رصيد افتتاحي / إدخال يدوي / فاتورة مشتريات لاحقاً)
    OUT     صادر (صرف / استهلاك)
    RETURN  إرجاع سليم للمخزن
    DAMAGE  تحويل كمية من المتوفر إلى التالف (current -= qty, damaged += qty)
    ADJUST  تسوية جرد (موجب يزيد المتوفر، سالب ينقصه مع فحص التوفّر)

كل حركة تُنشئ سطر StockTransaction مرقّماً STK-YYYYMMDD-NNNNN تحمل
reference_type/reference_id للرجوع إلى المستند المصدر.
"""
from __future__ import annotations

from datetime import date as _date
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from src.core.models.base_models import Item, StockTransaction

VALID_TYPES = {"IN", "OUT", "RETURN", "DAMAGE", "ADJUST"}


class StockError(Exception):
    """خطأ في حركة مخزون — الرسالة عربية جاهزة للعرض."""


def next_number(session: Session, when: Optional[_date] = None) -> str:
    """ترقيم آمن: عدّاد حركات اليوم نفسه (لا Model.query ولا عدّاد عام)."""
    when = when or _date.today()
    seq = (
        session.query(func.count(StockTransaction.id))
        .filter(StockTransaction.date == when)
        .scalar()
        or 0
    )
    return f"STK-{when.strftime('%Y%m%d')}-{seq + 1:05d}"


def post_transaction(
    session: Session,
    *,
    item: Item,
    transaction_type: str,
    quantity: float,
    tx_date: Optional[_date] = None,
    unit_price: Optional[float] = None,
    source: Optional[str] = None,
    destination: Optional[str] = None,
    reference_type: Optional[str] = None,
    reference_id: Optional[str] = None,
    reference_number: Optional[str] = None,
    notes: Optional[str] = None,
    warehouse_id: Optional[str] = None,
    employee_id: Optional[str] = None,
    commit: bool = False,
) -> StockTransaction:
    """ينفّذ حركة مخزون واحدة: يعدّل الكميات ويسجّل المعاملة. يرفع StockError بالعربية."""
    ttype = (transaction_type or "").strip().upper()
    if ttype not in VALID_TYPES:
        raise StockError(f"نوع حركة غير صحيح: {transaction_type}")

    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        raise StockError("كمية غير صالحة")

    if ttype == "ADJUST":
        if qty == 0:
            raise StockError("كمية التسوية لا يمكن أن تكون صفر")
    elif qty <= 0:
        raise StockError("الكمية يجب أن تكون أكبر من صفر")

    available = float(item.current_quantity or 0)

    if ttype == "IN" or ttype == "RETURN":
        item.current_quantity = available + qty
    elif ttype == "OUT":
        if available < qty:
            raise StockError(f"الكمية المتوفرة {available:g} أقل من المطلوبة {qty:g}")
        item.current_quantity = available - qty
    elif ttype == "DAMAGE":
        if available < qty:
            raise StockError(
                f"لا يمكن تحويل {qty:g} إلى تالف — المتوفر السليم {available:g}"
            )
        item.current_quantity = available - qty
        item.damaged_quantity = float(item.damaged_quantity or 0) + qty
    elif ttype == "ADJUST":
        if qty < 0 and available < -qty:
            raise StockError(
                f"التسوية السالبة {qty:g} أكبر من المتوفر {available:g}"
            )
        item.current_quantity = available + qty

    wh_id = warehouse_id or item.warehouse_id
    if not wh_id:
        raise StockError("الصنف غير مرتبط بأي مخزن — عدّل الصنف وحدد المخزن أولاً")

    tx = StockTransaction(
        transaction_number=next_number(session, tx_date),
        transaction_type=ttype,
        date=tx_date or _date.today(),
        warehouse_id=wh_id,
        item_id=item.id,
        quantity=qty,
        unit_price=unit_price,
        total_price=(unit_price * qty) if unit_price is not None else None,
        source=source,
        destination=destination,
        reference_number=reference_number,
        reference_type=reference_type,
        reference_id=reference_id,
        notes=notes,
        employee_id=employee_id,
    )
    session.add(tx)
    # autoflush مُعطّل في SessionLocal — دون flush لن ترى next_number الحركات
    # المعلّقة وسيحصل تكرار في الترقيم، ولن يستطيع النادي قراءة tx قبل commit
    session.flush()
    if commit:
        session.commit()
    return tx

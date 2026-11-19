import json
from flask import Blueprint, render_template, request, redirect, url_for, flash, jsonify, send_file
from flask_login import current_user, login_required
from datetime import datetime, date, time
from sqlalchemy import func, extract, and_, or_, cast, Integer
from sqlalchemy.orm import joinedload
from src.core.database.connection import get_web_session
from src.core.models.marketing_models import (
    MarketingClient, MarketingContract, WorkOrder, WorkOrderBus, WorkOrderAnnex,
    Trip, SchoolDriverEntitlement, MonthlyTripSheet, BusRentalContract,
    BusRentalContractTerm,
)
from src.core.models.base_models import Driver, UserSidebarPermission, User, Role, Notification
from src.core.models.vehicle_models import Vehicle
# v2.71: توليد أرقام المطالبات يُعاد استخدامه من finance (ترتيب رقمي حقيقي —
# كان order_by(id.desc()) هنا يلتقط UUID عشوائياً فيولّد رقماً مكرراً → 500)
# v2.74: بوابة السداد في اعتماد القسم المالي + مزامنة المطالبة مع كل عرض
from src.web.routes.finance import _next_number, _sync_claim_amounts, _reconcile_claim_notifications


marketing_bp = Blueprint("marketing", __name__, url_prefix="/marketing")


# ============================================================
# BUSINESS LOGIC HELPERS
# ============================================================

def generate_next_order_number(session):
    """توليد رقم أمر التشغيل التالي مع منع التكرار"""
    from sqlalchemy import func
    max_num = session.query(func.max(WorkOrder.order_number)).scalar()
    if max_num and max_num.isdigit():
        num = int(max_num) + 1
    else:
        num = 1201
    order_number = str(num)
    while session.query(WorkOrder).filter(WorkOrder.order_number == order_number).first():
        num += 1
        order_number = str(num)
    return order_number


def parse_trip_time(form, prefix):
    """قراءة زمن الرحلة من النموذج (12 ساعة ص/م) وإرجاع time أو None."""
    h = form.get(f"{prefix}_time_hour")
    m = form.get(f"{prefix}_time_minute")
    p = form.get(f"{prefix}_time_ampm")
    if not h or not m:
        return None
    try:
        hh = int(h)
        mm = int(m)
    except (TypeError, ValueError):
        return None
    if not 1 <= hh <= 12 or not 0 <= mm <= 59:
        return None
    if p == "م" and hh != 12:
        hh += 12
    elif p == "ص" and hh == 12:
        hh = 0
    return time(hh % 24, mm)


def parse_departure_time(form):
    """قراءة زمن الخروج — متوافق مع النماذج القديمة."""
    return parse_trip_time(form, "departure")


def parse_return_time(form):
    """قراءة زمن العودة من النموذج (12 ساعة ص/م)."""
    return parse_trip_time(form, "return")


# v2.93: تحويلات آمنة — القيم غير الرقمية كانت تسقط الحفظ بـ ValueError → 500
def _to_int(val, default=0):
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return default


def _to_float(val, default=0.0):
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return default


def _to_float_opt(val):
    try:
        return float(str(val).strip())
    except (TypeError, ValueError):
        return None


def check_driver_availability(session, driver_name, start_date, end_date, exclude_order_id=None):
    """
    التحقق من حالة السائق (Active/Free) لحظة اختيار اسمه
    يتحقق من عدم وجود تعارض مع اوامر التشغيل النشطة
    """
    if not driver_name or not start_date or not end_date:
        return True, ""
    query = session.query(WorkOrder).join(WorkOrderBus).filter(
        WorkOrderBus.driver_name == driver_name,
        WorkOrder.status.in_(["active", "draft"]),
        or_(
            and_(WorkOrder.departure_date <= end_date, WorkOrder.return_date >= start_date),
            and_(WorkOrder.departure_date.is_(None), WorkOrder.return_date.is_(None))
        )
    )
    if exclude_order_id:
        query = query.filter(WorkOrder.id != exclude_order_id)
    conflicting_order = query.first()
    if conflicting_order:
        return False, f"السائق {driver_name} موجود حالياً في أمر التشغيل رقم {conflicting_order.order_number}"
    return True, ""


def check_bus_availability(session, bus_number, start_date, end_date, exclude_order_id=None):
    """التحقق من عدم تعارض الحافلة مع اوامر التشغيل النشطة"""
    if not bus_number or not start_date or not end_date:
        return True, ""
    query = session.query(WorkOrder).join(WorkOrderBus).filter(
        WorkOrderBus.bus_number == bus_number,
        WorkOrder.status.in_(["active", "draft"]),
        or_(
            and_(WorkOrder.departure_date <= end_date, WorkOrder.return_date >= start_date),
            and_(WorkOrder.departure_date.is_(None), WorkOrder.return_date.is_(None))
        )
    )
    if exclude_order_id:
        query = query.filter(WorkOrder.id != exclude_order_id)
    conflicting_order = query.first()
    if conflicting_order:
        return False, f"الحافلة {bus_number} موجودة حالياً في أمر التشغيل رقم {conflicting_order.order_number}"
    return True, ""


# ============================================================
# DASHBOARD
# ============================================================

@marketing_bp.route("/")
@login_required
def dashboard():
    with get_web_session() as session:
        today = date.today()
        current_month = today.month
        current_year = today.year

        total_orders = session.query(WorkOrder).filter(WorkOrder.is_deleted == False).count()
        active_orders = session.query(WorkOrder).filter(WorkOrder.status == "active", WorkOrder.is_deleted == False).count()
        draft_orders = session.query(WorkOrder).filter(WorkOrder.status == "draft", WorkOrder.is_deleted == False).count()
        total_contracts = session.query(MarketingContract).count()
        total_clients = session.query(MarketingClient).count()
        bus_contract_approved = session.query(BusRentalContract).filter(BusRentalContract.status.in_(["approved", "printed", "active"])).count()
        bus_contract_pending = session.query(BusRentalContract).filter(BusRentalContract.status == "pending_executive").count()
        bus_contract_rejected = session.query(BusRentalContract).filter(BusRentalContract.status == "rejected").count()

        month_trips = session.query(Trip).filter(
            extract('month', Trip.trip_date) == current_month,
            extract('year', Trip.trip_date) == current_year
        ).count()
        month_value = session.query(func.sum(Trip.value)).filter(
            extract('month', Trip.trip_date) == current_month,
            extract('year', Trip.trip_date) == current_year
        ).scalar() or 0

        month_entitlements = session.query(func.sum(SchoolDriverEntitlement.net_entitlement)).filter(
            SchoolDriverEntitlement.month == current_month,
            SchoolDriverEntitlement.year == current_year
        ).scalar() or 0

        alerts = []

        pending_orders_query = session.query(WorkOrder).filter(
            WorkOrder.status == "draft",
            WorkOrder.is_deleted == False
        ).order_by(WorkOrder.created_at.desc()).limit(10).all()

        now = datetime.utcnow()
        pending_orders = []
        for order in pending_orders_query:
            days_since = (now - order.created_at).days if order.created_at else 0
            delayed_dept = None
            if not order.marketing_approved:
                delayed_dept = "التسويق"
            elif not order.movement_approved:
                delayed_dept = "الحركة"
            elif not order.finance_approved:
                delayed_dept = "المالي"
            elif not order.executive_approved:
                delayed_dept = "المدير التنفيذي"
            pending_orders.append({
                "order": order,
                "days_since": days_since,
                "delayed_dept": delayed_dept,
                "client_name": order.client.name_ar if order.client else "-",
            })
            approvals_needed = []
            if not order.marketing_approved:
                approvals_needed.append("التسويق")
            if not order.finance_approved:
                approvals_needed.append("المالي")
            if not order.movement_approved:
                approvals_needed.append("الحركة")
            if not order.executive_approved:
                approvals_needed.append("المدير التنفيذي")
            if approvals_needed:
                alerts.append({
                    "type": "warning",
                    "message": f"أمر التشغيل رقم {order.order_number} — بانتظار: {', '.join(approvals_needed)}",
                    "order_id": order.id,
                    "order_number": order.order_number,
                })

        upcoming_returns = session.query(WorkOrder).filter(
            WorkOrder.status == "active",
            WorkOrder.is_deleted == False,
            WorkOrder.return_date.isnot(None),
            WorkOrder.return_date <= today
        ).all()
        for order in upcoming_returns:
            alerts.append({
                "type": "danger",
                "message": f"أمر التشغيل رقم {order.order_number} — تاريخ عودة الحافلة {order.return_date.strftime('%Y-%m-%d')}",
                "order_id": order.id,
                "order_number": order.order_number,
            })

        recent_orders = session.query(WorkOrder).options(joinedload(WorkOrder.client)).filter(WorkOrder.is_deleted == False).order_by(WorkOrder.created_at.desc()).limit(10).all()
        recent_trips = session.query(Trip).order_by(Trip.trip_date.desc()).limit(10).all()

        school_driver_trips = session.query(func.sum(SchoolDriverEntitlement.trip_count)).filter(
            SchoolDriverEntitlement.month == current_month,
            SchoolDriverEntitlement.year == current_year
        ).scalar() or 0
        school_driver_value = session.query(func.sum(SchoolDriverEntitlement.net_entitlement)).filter(
            SchoolDriverEntitlement.month == current_month,
            SchoolDriverEntitlement.year == current_year
        ).scalar() or 0

        from src.core.models.marketing_models import RouteTripPrice
        route_prices_count = session.query(RouteTripPrice).count()

        return render_template(
            "marketing/dashboard.html",
            page_title="لوحة تحكم التسويق التجاري",
            total_orders=total_orders,
            active_orders=active_orders,
            draft_orders=draft_orders,
            total_contracts=total_contracts,
            total_clients=total_clients,
            month_trips=month_trips,
            month_value=month_value,
            month_entitlements=month_entitlements,
            recent_orders=recent_orders,
            recent_trips=recent_trips,
            alerts=alerts,
            school_driver_trips=school_driver_trips,
            school_driver_value=school_driver_value,
            pending_orders=pending_orders,
            route_prices_count=route_prices_count,
            bus_contract_approved=bus_contract_approved,
            bus_contract_pending=bus_contract_pending,
            bus_contract_rejected=bus_contract_rejected,
        )


# ============================================================
# CLIENTS
# ============================================================

def _client_duplicate_matches(session, name_ar, phone, address, exclude_id=None):
    """إرجاع العملاء المتشابهين بالاسم أو الهاتف أو العنوان قبل الحفظ."""
    values = [
        (MarketingClient.name_ar, (name_ar or "").strip()),
        (MarketingClient.phone, (phone or "").strip()),
        (MarketingClient.address, (address or "").strip()),
    ]
    conditions = [
        func.lower(func.trim(column)) == value.casefold()
        for column, value in values if value
    ]
    if not conditions:
        return []
    query = session.query(MarketingClient).filter(
        MarketingClient.is_active == True,
        or_(*conditions),
    )
    if exclude_id:
        query = query.filter(MarketingClient.id != exclude_id)
    return query.order_by(cast(MarketingClient.client_number, Integer)).all()

@marketing_bp.route("/clients")
@login_required
def clients_list():
    with get_web_session() as session:
        search = (request.args.get("search") or "").strip()
        query = session.query(MarketingClient).filter(MarketingClient.is_active == True)
        if search:
            term = f"%{search}%"
            query = query.filter(or_(
                MarketingClient.client_number.ilike(term),
                MarketingClient.name_ar.ilike(term),
                MarketingClient.name_en.ilike(term),
                MarketingClient.phone.ilike(term),
                MarketingClient.address.ilike(term),
                MarketingClient.contact_person.ilike(term),
                MarketingClient.scope.ilike(term),
            ))
        clients = query.order_by(cast(MarketingClient.client_number, Integer).desc()).all()
        return render_template(
            "marketing/clients_list.html",
            page_title="قسم العملاء",
            clients=clients,
            search=search,
        )


@marketing_bp.route("/clients/add", methods=["GET", "POST"])
@login_required
def client_add():
    if request.method == "POST":
        name_ar = (request.form.get("name_ar") or "").strip()
        if not name_ar:
            # v2.93: تحقق خادمي — كان يُنشئ عميلاً فارغاً ويحذفه المستخدم لاحقاً
            flash("اسم العميل مطلوب", "danger")
            return render_template("marketing/client_form.html", page_title="إضافة عميل", client=None)
        with get_web_session() as session:
            duplicates = _client_duplicate_matches(
                session, name_ar, request.form.get("phone"), request.form.get("address")
            )
            if duplicates and request.form.get("force_duplicate") != "1":
                return render_template(
                    "marketing/client_form.html", page_title="إضافة عميل", client=None,
                    form_data=request.form, duplicate_clients=duplicates,
                )
            existing_numbers = session.query(MarketingClient.client_number).all()
            numeric_numbers = []
            for (existing_number,) in existing_numbers:
                raw_number = str(existing_number or "").strip()
                if raw_number.startswith("C"):
                    raw_number = raw_number[1:]
                if raw_number.isdigit():
                    numeric_numbers.append(int(raw_number))
            client_number = str(max(numeric_numbers, default=0) + 1)
            client = MarketingClient(
                client_number=client_number,
                name_ar=name_ar,
                name_en=request.form.get("name_en"),
                phone=request.form.get("phone"),
                address=request.form.get("address"),
                scope=request.form.get("scope"),
                contact_person=request.form.get("contact_person"),
                notes=request.form.get("notes"),
            )
            session.add(client)
            session.commit()
            flash("تم إضافة العميل بنجاح", "success")
            return redirect(url_for("marketing.clients_list"))
    return render_template("marketing/client_form.html", page_title="إضافة عميل", client=None)


@marketing_bp.route("/clients/<client_id>/edit", methods=["GET", "POST"])
@login_required
def client_edit(client_id):
    with get_web_session() as session:
        client = session.query(MarketingClient).get(client_id)
        if not client:
            flash("العميل غير موجود", "danger")
            return redirect(url_for("marketing.clients_list"))
        if request.method == "POST":
            name_ar = (request.form.get("name_ar") or "").strip()
            duplicates = _client_duplicate_matches(
                session, name_ar, request.form.get("phone"), request.form.get("address"),
                exclude_id=client_id,
            )
            if duplicates and request.form.get("force_duplicate") != "1":
                return render_template(
                    "marketing/client_form.html", page_title="تعديل العميل", client=client,
                    form_data=request.form, duplicate_clients=duplicates,
                )
            client.name_ar = name_ar or client.name_ar
            client.name_en = request.form.get("name_en")
            client.phone = request.form.get("phone")
            client.address = request.form.get("address")
            client.scope = request.form.get("scope")
            client.contact_person = request.form.get("contact_person")
            client.notes = request.form.get("notes")
            session.commit()
            flash("تم تعديل العميل بنجاح", "success")
            return redirect(url_for("marketing.clients_list"))
        return render_template("marketing/client_form.html", page_title="تعديل العميل", client=client)


@marketing_bp.route("/clients/<client_id>/delete", methods=["POST"])
@login_required
def client_delete(client_id):
    with get_web_session() as session:
        client = session.query(MarketingClient).get(client_id)
        if not client:
            flash("العميل غير موجود", "danger")
        else:
            # حذف آمن: نبقي ارتباطات العقود وأوامر التشغيل ونخفي العميل من القوائم.
            client.is_active = False
            session.commit()
            flash(f"تم حذف العميل {client.name_ar}", "success")
    return redirect(url_for("marketing.clients_list"))


# ============================================================
# CONTRACTS
# ============================================================

@marketing_bp.route("/contracts")
@login_required
def contracts_list():
    with get_web_session() as session:
        search = (request.args.get("search") or "").strip()
        status = (request.args.get("status") or "").strip()
        client_id = (request.args.get("client_id") or "").strip()
        query = session.query(MarketingContract).join(MarketingClient)
        if search:
            term = f"%{search}%"
            query = query.filter(or_(
                MarketingContract.contract_number.ilike(term),
                MarketingContract.title.ilike(term),
                MarketingContract.entity_address.ilike(term),
                MarketingClient.name_ar.ilike(term),
            ))
        if status:
            query = query.filter(MarketingContract.status == status)
        if client_id:
            query = query.filter(MarketingContract.client_id == client_id)
        contracts = query.order_by(MarketingContract.created_at.desc()).all()
        clients = session.query(MarketingClient).filter(
            MarketingClient.is_active == True
        ).order_by(cast(MarketingClient.client_number, Integer)).all()
        total_value = sum(float(contract.total_value or 0) for contract in contracts)
        return render_template(
            "marketing/contracts_list.html",
            page_title="عقود العملاء",
            contracts=contracts,
            clients=clients,
            search=search,
            selected_status=status,
            selected_client=client_id,
            total_count=len(contracts),
            total_value=total_value,
        )


@marketing_bp.route("/contracts/add", methods=["GET", "POST"])
@login_required
def contract_add():
    if request.method == "POST":
        # v2.93: تحقق خادمي متكامل — كان strptime(None) يُسقط الصفحة بـ 500
        title = (request.form.get("title") or "").strip()
        client_id = request.form.get("client_id")
        start_raw = request.form.get("start_date")
        end_raw = request.form.get("end_date")
        errors = []
        if not title:
            errors.append("عنوان العقد مطلوب")
        if not client_id:
            errors.append("العميل مطلوب")
        start_d = end_d = None
        if not start_raw:
            errors.append("تاريخ بداية العقد مطلوب")
        else:
            try:
                start_d = datetime.strptime(start_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ البداية غير صالح")
        if end_raw:
            try:
                end_d = datetime.strptime(end_raw, "%Y-%m-%d").date()
            except (ValueError, TypeError):
                errors.append("تاريخ النهاية غير صالح")
        if start_d and end_d and end_d < start_d:
            errors.append("تاريخ النهاية قبل تاريخ البداية")
        try:
            total_value = float(request.form.get("total_value") or 0)
        except (ValueError, TypeError):
            errors.append("قيمة العقد يجب أن تكون رقماً")
            total_value = 0.0
        if errors:
            flash("، ".join(errors), "danger")
        else:
            with get_web_session() as session:
                from sqlalchemy import func
                max_num = session.query(func.max(MarketingContract.contract_number)).scalar()
                if max_num and max_num.startswith("CON"):
                    try:
                        num = int(max_num[3:]) + 1
                    except ValueError:
                        num = 1
                else:
                    num = 1
                contract_number = f"CON{num:04d}"
                contract = MarketingContract(
                    contract_number=contract_number,
                    title=title,
                    activity_type=request.form.get("activity_type", "").strip() or None,
                    client_id=client_id,
                    start_date=start_d,
                    end_date=end_d,
                    total_value=total_value,
                    bus_count=_to_int(request.form.get("bus_count"), 0) or None,
                    responsible_name=request.form.get("responsible_name") or None,
                    entity_address=request.form.get("entity_address", "").strip() or None,
                    description=request.form.get("description"),
                    notes=request.form.get("notes"),
                    amendment_bus_count=_to_int(request.form.get("amendment_bus_count"), 0) or None,
                    amendment_value=_to_float_opt(request.form.get("amendment_value")),
                    amendment_description=request.form.get("amendment_description") or None,
                )
                session.add(contract)
                session.commit()
                flash("تم إضافة العقد بنجاح", "success")
                return redirect(url_for("marketing.contracts_list"))
    with get_web_session() as session:
        clients = session.query(MarketingClient).filter(MarketingClient.is_active == True).all()
        return render_template(
            "marketing/contract_form.html",
            page_title="إضافة عقد",
            contract=None,
            clients=clients,
        )


@marketing_bp.route("/contracts/<contract_id>/edit", methods=["GET", "POST"])
@login_required
def contract_edit(contract_id):
    with get_web_session() as session:
        contract = session.query(MarketingContract).get(contract_id)
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.contracts_list"))
        if request.method == "POST":
            # v2.93: تحقق التواريخ — كان strptime(None) يُسقط التعديل بـ 500
            errors = []
            start_raw = request.form.get("start_date")
            end_raw = request.form.get("end_date")
            start_d = end_d = None
            if not start_raw:
                errors.append("تاريخ بداية العقد مطلوب")
            else:
                try:
                    start_d = datetime.strptime(start_raw, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    errors.append("تاريخ البداية غير صالح")
            if end_raw:
                try:
                    end_d = datetime.strptime(end_raw, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    errors.append("تاريخ النهاية غير صالح")
            if start_d and end_d and end_d < start_d:
                errors.append("تاريخ النهاية قبل تاريخ البداية")
            if errors:
                flash("، ".join(errors), "danger")
                clients = session.query(MarketingClient).filter(MarketingClient.is_active == True).all()
                return render_template(
                    "marketing/contract_form.html",
                    page_title="تعديل العقد",
                    contract=contract,
                    clients=clients,
                )
            contract.title = request.form.get("title", contract.title)
            contract.activity_type = request.form.get("activity_type", "").strip() or None
            contract.client_id = request.form.get("client_id", contract.client_id)
            contract.start_date = start_d
            contract.end_date = end_d
            contract.total_value = _to_float_opt(request.form.get("total_value")) or contract.total_value or 0.0
            contract.bus_count = _to_int(request.form.get("bus_count"), 0) or None
            contract.responsible_name = request.form.get("responsible_name") or None
            contract.entity_address = request.form.get("entity_address", "").strip() or None
            contract.description = request.form.get("description")
            contract.notes = request.form.get("notes")
            contract.amendment_bus_count = _to_int(request.form.get("amendment_bus_count"), 0) or None
            contract.amendment_value = _to_float_opt(request.form.get("amendment_value"))
            contract.amendment_description = request.form.get("amendment_description") or None
            contract.status = request.form.get("status", contract.status)
            session.commit()
            flash("تم تعديل العقد بنجاح", "success")
            return redirect(url_for("marketing.contracts_list"))
        clients = session.query(MarketingClient).filter(MarketingClient.is_active == True).all()
        return render_template(
            "marketing/contract_form.html",
            page_title="تعديل العقد",
            contract=contract,
            clients=clients,
        )


@marketing_bp.route("/contracts/print-list")
@login_required
def contracts_print_list():
    # v2.97: كشف إداري منظم بجميع العقود الصادرة للطباعة (عرض A4)
    with get_web_session() as session:
        contracts = session.query(MarketingContract).order_by(
            MarketingContract.contract_number.asc()
        ).all()
        total = len(contracts)
        active = sum(1 for c in contracts if c.status == "active")
        closed = sum(1 for c in contracts if c.status in ("completed", "cancelled"))
        amended = 0
        total_buses = 0
        total_value = 0.0
        for c in contracts:
            c.duration_days = (c.end_date - c.start_date).days + 1 if (c.start_date and c.end_date) else 0
            c.eff_buses = c.amendment_bus_count if c.amendment_bus_count is not None else (c.bus_count or 0)
            c.eff_value = c.amendment_value if c.amendment_value is not None else (c.total_value or 0)
            c.has_amendment = bool(
                c.amendment_description
                or c.amendment_bus_count is not None
                or c.amendment_value is not None
            )
            if c.has_amendment:
                amended += 1
            total_buses += c.eff_buses
            total_value += c.eff_value
        return render_template(
            "marketing/contracts_print_list.html",
            contracts=contracts,
            total=total,
            active=active,
            closed=closed,
            amended=amended,
            total_buses=total_buses,
            total_value=total_value,
            today=date.today().strftime('%Y-%m-%d'),
            current_year=date.today().year,
        )


@marketing_bp.route("/contracts/<contract_id>")
@login_required
def contract_detail(contract_id):
    with get_web_session() as session:
        contract = session.query(MarketingContract).get(contract_id)
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.contracts_list"))
        work_orders = session.query(WorkOrder).filter(
            WorkOrder.contract_id == contract.id
        ).order_by(WorkOrder.created_at.desc()).all()
        return render_template(
            "marketing/contract_detail.html",
            page_title=f"عرض العقد {contract.contract_number}",
            contract=contract,
            work_orders=work_orders,
        )


@marketing_bp.route("/contracts/<contract_id>/print")
@login_required
def contract_print(contract_id):
    with get_web_session() as session:
        contract = session.query(MarketingContract).get(contract_id)
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.contracts_list"))
        return render_template(
            "marketing/contract_print.html",
            contract=contract,
            today=date.today().strftime('%Y-%m-%d'),
        )


# ============================================================

# ============================================================

DEFAULT_BUS_RENTAL_TERMS = [
    ("موضوع العقد", "يلتزم الطرف الأول بتوفير حافلة مناسبة لنقل الركاب وفق العدد والسعة وخط السير المحدد في هذا العقد."),
    ("أداء العمل", "يلتزم الطرف الأول بأداء العمل بدقة وأمانة، والالتزام بالمواعيد المحددة واحترام الركاب وتوفير سائقين مؤهلين."),
    ("الإخطار بالأعطال", "يلتزم الطرف الأول بإبلاغ الطرف الثاني كتابيًا بأي تغيير أو عطل، وفي حال تعطل الحافلة يتم توفير وسيلة بديلة فورًا."),
    ("الدفع", "يلتزم الطرف الثاني بدفع القيمة المالية الشهرية في بداية كل شهر نقدًا أو بموجب صك مصدق وفق الاتفاق بين الطرفين."),
    ("القيمة الشهرية", "اتفق الطرفان على أن تكون القيمة المالية الشهرية لعدد الحافلات المبين في بيانات العقد مبلغًا قدره (            ) دينار."),
    ("خط السير", "يلتزم الطرف الثاني بالاتفاق مع الطرف الأول أو من ينوب عنه على وضع خط سير محدد لكل حافلة، ولا يجوز تغييره إلا بعد إخطار الطرف الأول."),
    ("التعليمات", "يلتزم الطرف الأول بكافة التعليمات الصادرة عن الطرف الثاني والخاصة بحركة نقل الطلبة والمتفق عليها مسبقًا لكل حافلة."),
    ("المعاملات", "على الطرف الأول تسمية مندوب عن الشركة لدى الطرف الثاني يختص بإتمام وتلقي كافة المعاملات الإدارية والمالية بين الطرفين."),
    ("القانون", "يخضع هذا العقد في كل ما يتعلق بتطبيقه وتفسيره لأحكام القانون النافذ."),
    ("النسخ والتوقيع", "صدر هذا العقد من نسختين، لكل طرف نسخة للعمل بموجبها."),
]


def _is_marketing_user(user):
    from src.web.app import user_is_admin
    if user_is_admin(user):
        return True
    department = getattr(user, "department", None)
    code = (getattr(department, "code", "") or "").upper()
    name = f"{getattr(department, 'name_ar', '') or ''} {getattr(department, 'name_en', '') or ''}"
    return code == "MKT" or "التسويق" in name or "marketing" in name.lower()


def _is_system_admin_user(user):
    """مدير النظام هو صاحب دور System Administrator / مدير النظام."""
    if getattr(user, "username", None) == "admin":
        return True
    role = getattr(user, "role", None)
    role_ar = (getattr(role, "name_ar", "") or "").strip()
    role_en = (getattr(role, "name", "") or "").strip().lower()
    return role_ar == "مدير النظام" or role_en in ("system administrator", "super admin")


def _bus_terms_snapshot(session):
    if session.query(BusRentalContractTerm).count() == 0:
        for index, (title, body) in enumerate(DEFAULT_BUS_RENTAL_TERMS, 1):
            session.add(BusRentalContractTerm(title=title, body=body, sort_order=index, is_active=True))
        session.flush()
    terms = session.query(BusRentalContractTerm).filter(BusRentalContractTerm.is_active == True).order_by(BusRentalContractTerm.sort_order.asc(), BusRentalContractTerm.created_at.asc()).all()
    return json.dumps([{"number": i, "title": t.title, "body": t.body} for i, t in enumerate(terms, 1)], ensure_ascii=False)


def _sync_bus_expiry_notifications(session):
    today = date.today()
    contracts = session.query(BusRentalContract).filter(BusRentalContract.end_date.isnot(None), BusRentalContract.status.notin_(["cancelled", "expired"])).all()
    marketing_users = [u for u in session.query(User).filter(User.is_deleted == False, User.is_active == True).all() if _is_marketing_user(u)]
    changed = False
    for contract in contracts:
        days = (contract.end_date - today).days
        if days < 0:
            contract.status = "expired"
            changed = True
            continue
        bucket = 7 if days <= 7 else 30 if days <= 30 else None
        if bucket:
            kind = f"bus_rental_expiry_{bucket}"
            exists = session.query(Notification).filter(Notification.reference_id == contract.id, Notification.notification_type == kind).first()
            if not exists:
                _notify_bus_contract(session, marketing_users, f"تنبيه انتهاء عقد إيجار الحافلات: {contract.contract_number}", f"ينتهي العقد خلال {days} يومًا بتاريخ {contract.end_date.strftime('%Y-%m-%d')}.", kind, contract.id)
                changed = True
    return changed


def _notify_bus_contract(session, users, title, message, notification_type, contract_id):
    for user in users:
        session.add(Notification(user_id=user.id, title=title, message=message, notification_type=notification_type, reference_id=contract_id, reference_type="BusRentalContract"))


def _bus_contract_number(session):
    numbers = session.query(BusRentalContract.contract_number).all()
    used = []
    for (value,) in numbers:
        try:
            used.append(int(str(value).split("-")[-1]))
        except (ValueError, AttributeError):
            pass
    return f"BUS-RENT-{(max(used) + 1 if used else 1):04d}"


@marketing_bp.route("/bus-rental-contracts")
@login_required
def bus_rental_contracts_list():
    can_view = _is_marketing_user(current_user) or _is_system_admin_user(current_user)
    if not can_view:
        flash("وحدة عقود إيجار الحافلات مخصصة لقسم التسويق التجاري", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        legacy_finance = session.query(BusRentalContract).filter(BusRentalContract.status == "pending_finance").all()
        if legacy_finance:
            admins = [u for u in session.query(User).filter(User.is_deleted == False, User.is_active == True).all() if _is_system_admin_user(u)]
            for contract in legacy_finance:
                contract.status = "pending_executive"
                _notify_bus_contract(session, admins, f"عقد إيجار حافلات بانتظار اعتماد مدير النظام: {contract.contract_number}", f"الجهة: {contract.client.name_ar if contract.client else '-'} — تم تحويل العقد مباشرة إلى مدير النظام.", "bus_rental_contract_executive", contract.id)
            session.commit()
        if _sync_bus_expiry_notifications(session):
            session.commit()
        search = (request.args.get("search") or "").strip()
        status = (request.args.get("status") or "").strip()
        query = session.query(BusRentalContract).join(MarketingClient)
        if search:
            term = f"%{search}%"
            query = query.filter(or_(BusRentalContract.contract_number.ilike(term), MarketingClient.name_ar.ilike(term), BusRentalContract.representative_name.ilike(term)))
        if status:
            query = query.filter(BusRentalContract.status == status)
        contracts = query.order_by(BusRentalContract.created_at.desc()).all()
        return render_template("marketing/bus_rental_contracts_list.html", contracts=contracts, search=search, selected_status=status, can_manage=_is_marketing_user(current_user), can_approve_executive=_is_system_admin_user(current_user), can_view=can_view)


@marketing_bp.route("/bus-rental-contracts/approval-tracking")
@login_required
def bus_rental_contract_approval_tracking():
    if not (_is_marketing_user(current_user) or _is_system_admin_user(current_user)):
        flash("تتبع اعتمادات عقود إيجار الحافلات متاح للتسويق ومدير النظام فقط", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        contracts = session.query(BusRentalContract).order_by(BusRentalContract.created_at.desc()).all()
        counts = {
            "approved": session.query(BusRentalContract).filter(BusRentalContract.status.in_(["approved", "printed", "active"])).count(),
            "pending": session.query(BusRentalContract).filter(BusRentalContract.status == "pending_executive").count(),
            "rejected": session.query(BusRentalContract).filter(BusRentalContract.status == "rejected").count(),
        }
        return render_template("marketing/bus_rental_contract_approval_tracking.html", contracts=contracts, counts=counts, can_approve=_is_system_admin_user(current_user))


@marketing_bp.route("/bus-rental-contracts/view/<contract_id>")
@login_required
def bus_rental_contract_view(contract_id):
    if not (_is_marketing_user(current_user) or _is_system_admin_user(current_user)):
        flash("ليس لديك صلاحية عرض عقود إيجار الحافلات", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        terms = json.loads(contract.terms_snapshot or "[]")
        return render_template("marketing/bus_rental_contract_view.html", contract=contract, terms=terms, can_manage=_is_marketing_user(current_user), can_approve=_is_system_admin_user(current_user))


@marketing_bp.route("/bus-rental-contracts/client/<client_id>/defaults")
@login_required
def bus_rental_contract_client_defaults(client_id):
    if not _is_marketing_user(current_user):
        return jsonify({"error": "forbidden"}), 403
    with get_web_session() as session:
        client = session.query(MarketingClient).filter(MarketingClient.id == client_id).first()
        if not client:
            return jsonify({"error": "not_found"}), 404
        source = session.query(MarketingContract).filter(MarketingContract.client_id == client_id).order_by(MarketingContract.created_at.desc()).first()
        return jsonify({
            "source_contract_number": source.contract_number if source else None,
            "entity_address": (source.entity_address if source and source.entity_address else client.address) or "",
            "representative_name": (source.responsible_name if source else None) or client.contact_person or "",
            "start_date": source.start_date.isoformat() if source and source.start_date else "",
            "end_date": source.end_date.isoformat() if source and source.end_date else "",
            "bus_count": source.bus_count if source and source.bus_count else 1,
            "monthly_value": source.total_value if source and source.total_value else "",
            "description": source.description if source else "",
            "notes": source.notes if source else "",
        })


@marketing_bp.route("/bus-rental-contracts/add", methods=["GET", "POST"])
@login_required
def bus_rental_contract_add():
    if not _is_marketing_user(current_user):
        flash("إنشاء عقود إيجار الحافلات متاح لقسم التسويق التجاري فقط", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        clients = session.query(MarketingClient).filter(MarketingClient.is_active == True).order_by(MarketingClient.name_ar).all()
        if request.method == "POST":
            try:
                contract_date = datetime.strptime(request.form.get("contract_date", ""), "%Y-%m-%d").date()
                start_date = datetime.strptime(request.form.get("start_date", ""), "%Y-%m-%d").date()
                end_raw = request.form.get("end_date", "").strip()
                end_date = datetime.strptime(end_raw, "%Y-%m-%d").date() if end_raw else None
            except (ValueError, TypeError):
                flash("تاريخ العقد والبداية مطلوبان وبصيغة صحيحة", "danger")
                return render_template("marketing/bus_rental_contract_form.html", contract=None, clients=clients, today=date.today())
            if end_date and end_date < start_date:
                flash("تاريخ الانتهاء لا يمكن أن يسبق تاريخ البداية", "danger")
                return render_template("marketing/bus_rental_contract_form.html", contract=None, clients=clients, today=date.today())
            client_id = request.form.get("client_id", "").strip()
            if not client_id:
                flash("الجهة المتعاقدة مطلوبة", "danger")
                return render_template("marketing/bus_rental_contract_form.html", contract=None, clients=clients, today=date.today())
            contract = BusRentalContract(contract_number=_bus_contract_number(session), client_id=client_id, contract_date=contract_date, start_date=start_date, end_date=end_date, representative_name=request.form.get("representative_name", "").strip() or None, entity_address=request.form.get("entity_address", "").strip() or None, bus_count=int(request.form.get("bus_count") or 1), bus_capacity=int(request.form.get("bus_capacity") or 0) or None, route_description=request.form.get("route_description", "").strip() or None, pickup_location=request.form.get("pickup_location", "").strip() or None, destination=request.form.get("destination", "").strip() or None, monthly_value=float(request.form.get("monthly_value") or 0), payment_terms=request.form.get("payment_terms", "").strip() or None, description=request.form.get("description", "").strip() or None, notes=request.form.get("notes", "").strip() or None, terms_snapshot=_bus_terms_snapshot(session), created_by=current_user.id)
            session.add(contract)
            session.commit()
            flash("تم حفظ عقد الإيجار كمسودة", "success")
            return redirect(url_for("marketing.bus_rental_contract_edit", contract_id=contract.id))
        return render_template("marketing/bus_rental_contract_form.html", contract=None, clients=clients, today=date.today())


@marketing_bp.route("/bus-rental-contracts/<contract_id>/delete", methods=["POST"])
@login_required
def bus_rental_contract_delete(contract_id):
    if not (_is_marketing_user(current_user) or _is_system_admin_user(current_user)):
        flash("حذف عقود إيجار الحافلات متاح للتسويق التجاري ومدير النظام فقط", "danger")
        return redirect(url_for("marketing.bus_rental_contracts_list"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract:
            flash("العقد غير موجود", "warning")
        elif contract.status not in ("draft", "rejected"):
            flash("لا يمكن حذف العقد بعد دخوله دورة الاعتماد حفاظًا على السجل", "warning")
        else:
            session.delete(contract)
            session.commit()
            flash("تم حذف مسودة العقد", "success")
        return redirect(url_for("marketing.bus_rental_contracts_list"))


@marketing_bp.route("/bus-rental-contracts/<contract_id>/edit", methods=["GET", "POST"])
@login_required
def bus_rental_contract_edit(contract_id):
    if not _is_marketing_user(current_user):
        flash("تعديل عقود إيجار الحافلات متاح لقسم التسويق التجاري فقط", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        if contract.status not in ("draft", "rejected"):
            flash("لا يمكن تعديل العقد بعد دخوله دورة الاعتماد", "warning")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        clients = session.query(MarketingClient).filter(MarketingClient.is_active == True).order_by(MarketingClient.name_ar).all()
        if request.method == "POST":
            contract.client_id = request.form.get("client_id", contract.client_id)
            contract.contract_date = datetime.strptime(request.form.get("contract_date"), "%Y-%m-%d").date()
            contract.start_date = datetime.strptime(request.form.get("start_date"), "%Y-%m-%d").date()
            end_raw = request.form.get("end_date", "").strip()
            contract.end_date = datetime.strptime(end_raw, "%Y-%m-%d").date() if end_raw else None
            contract.representative_name = request.form.get("representative_name", "").strip() or None
            contract.entity_address = request.form.get("entity_address", "").strip() or None
            contract.bus_count = int(request.form.get("bus_count") or 1)
            contract.bus_capacity = int(request.form.get("bus_capacity") or 0) or None
            contract.route_description = request.form.get("route_description", "").strip() or None
            contract.pickup_location = request.form.get("pickup_location", "").strip() or None
            contract.destination = request.form.get("destination", "").strip() or None
            contract.monthly_value = float(request.form.get("monthly_value") or 0)
            contract.payment_terms = request.form.get("payment_terms", "").strip() or None
            contract.description = request.form.get("description", "").strip() or None
            contract.notes = request.form.get("notes", "").strip() or None
            contract.status = "draft"
            contract.rejection_reason = None
            contract.terms_snapshot = _bus_terms_snapshot(session)
            session.commit()
            flash("تم حفظ تعديلات العقد كمسودة", "success")
            return redirect(url_for("marketing.bus_rental_contract_edit", contract_id=contract.id))
        return render_template("marketing/bus_rental_contract_form.html", contract=contract, clients=clients, today=date.today())


# ============================================================
# BUS RENTAL APPROVALS & TERMS
# ============================================================

@marketing_bp.route("/bus-rental-contracts/<contract_id>/submit", methods=["POST"])
@login_required
def bus_rental_contract_submit(contract_id):
    if not _is_marketing_user(current_user):
        flash("إرسال العقد متاح لقسم التسويق التجاري فقط", "danger")
        return redirect(url_for("marketing.bus_rental_contracts_list"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract or contract.status not in ("draft", "rejected"):
            flash("العقد غير موجود أو غير قابل للإرسال", "warning")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        contract.status = "pending_executive"
        contract.marketing_reviewed_by = current_user.id
        contract.marketing_reviewed_at = datetime.utcnow()
        users = [u for u in session.query(User).filter(User.is_deleted == False, User.is_active == True).all() if _is_system_admin_user(u)]
        _notify_bus_contract(session, users, f"عقد إيجار حافلات بانتظار اعتماد مدير النظام: {contract.contract_number}", f"الجهة: {contract.client.name_ar if contract.client else '-'} — القيمة الشهرية: {contract.monthly_value:,.2f} د.ل", "bus_rental_contract_executive", contract.id)
        session.commit()
        flash("تم إرسال العقد مباشرة إلى مدير النظام للاعتماد", "success")
        return redirect(url_for("marketing.bus_rental_contracts_list"))


@marketing_bp.route("/bus-rental-contracts/<contract_id>/executive-approve", methods=["POST"])
@login_required
def bus_rental_contract_executive_approve(contract_id):
    if not _is_system_admin_user(current_user):
        flash("الاعتماد النهائي متاح للمدير التنفيذي فقط", "danger")
        return redirect(url_for("marketing.bus_rental_contracts_list"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if contract and contract.status == "pending_executive":
            contract.status = "approved"
            contract.executive_approved_by = current_user.id
            contract.executive_approved_at = datetime.utcnow()
            users = [u for u in session.query(User).filter(User.is_deleted == False, User.is_active == True).all() if _is_marketing_user(u)]
            _notify_bus_contract(session, users, f"تم اعتماد عقد إيجار الحافلات: {contract.contract_number}", f"تم اعتماد العقد للجهة {contract.client.name_ar if contract.client else '-'} ويمكن طباعته.", "bus_rental_contract_approved", contract.id)
            session.commit()
            flash("تم اعتماد العقد ويمكن الآن طباعته", "success")
        else:
            flash("العقد ليس بانتظار الاعتماد التنفيذي", "warning")
        return redirect(url_for("marketing.bus_rental_contract_view", contract_id=contract_id))


@marketing_bp.route("/bus-rental-contracts/<contract_id>/executive-reject", methods=["POST"])
@login_required
def bus_rental_contract_executive_reject(contract_id):
    if not _is_system_admin_user(current_user):
        flash("رفض العقد متاح لمدير النظام فقط", "danger")
        return redirect(url_for("marketing.bus_rental_contracts_list"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if contract and contract.status == "pending_executive":
            contract.status = "rejected"
            contract.rejection_reason = (request.form.get("rejection_reason") or "لم يتم اعتماد العقد").strip()
            users = [u for u in session.query(User).filter(User.is_deleted == False, User.is_active == True).all() if _is_marketing_user(u)]
            _notify_bus_contract(session, users, f"تم رفض عقد إيجار الحافلات: {contract.contract_number}", f"سبب الرفض: {contract.rejection_reason}", "bus_rental_contract_rejected", contract.id)
            session.commit()
            flash("تم رفض العقد وإعادته للتسويق للمراجعة", "warning")
        else:
            flash("العقد ليس بانتظار اعتماد مدير النظام", "warning")
        return redirect(url_for("marketing.bus_rental_contract_view", contract_id=contract_id))
@marketing_bp.route("/bus-rental-contracts/<contract_id>/print")
@login_required
def bus_rental_contract_print(contract_id):
    if not (_is_marketing_user(current_user) or _is_system_admin_user(current_user)):
        flash("طباعة العقود متاحة لقسم التسويق التجاري فقط", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract:
            flash("العقد غير موجود", "danger")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        if contract.status not in ("approved", "printed", "active"):
            flash("لا يمكن طباعة العقد قبل اعتماد مدير النظام", "warning")
            return redirect(url_for("marketing.bus_rental_contract_view", contract_id=contract.id))
        if contract.status in ("approved", "printed"):
            contract.status = "printed"
            contract.printed_at = contract.printed_at or datetime.utcnow()
            session.commit()
        terms = json.loads(contract.terms_snapshot or "[]")
        executive_approver = None
        if contract.executive_approved_by:
            recorded_approver = session.query(User).filter(User.id == contract.executive_approved_by).first()
            if recorded_approver and _is_system_admin_user(recorded_approver):
                executive_approver = recorded_approver
        if not executive_approver:
            executive_approver = (
                session.query(User)
                .join(Role, User.role_id == Role.id)
                .filter(
                    User.is_active == True,
                    User.is_deleted == False,
                    Role.name.ilike("system administrator"),
                )
                .order_by(User.username.asc())
                .first()
            )
        return render_template(
            "marketing/bus_rental_contract_print.html",
            contract=contract,
            terms=terms,
            executive_approver=executive_approver,
        )


@marketing_bp.route("/bus-rental-contract-terms", methods=["GET", "POST"])
@login_required
def bus_rental_contract_terms():
    if not _is_marketing_user(current_user):
        flash("إدارة البنود مخصصة لقسم التسويق التجاري", "danger")
        return redirect(url_for("marketing.dashboard"))
    with get_web_session() as session:
        if request.method == "GET" and session.query(BusRentalContractTerm).count() == 0:
            for index, (title, body) in enumerate(DEFAULT_BUS_RENTAL_TERMS, 1):
                session.add(BusRentalContractTerm(title=title, body=body, sort_order=index, is_active=True, created_by=current_user.id))
            session.commit()
        if request.method == "POST":
            term_id = request.form.get("term_id", "").strip()
            title = request.form.get("title", "").strip()
            body = request.form.get("body", "").strip()
            if title and body:
                term = session.query(BusRentalContractTerm).filter(BusRentalContractTerm.id == term_id).first() if term_id else None
                if not term:
                    term = BusRentalContractTerm(created_by=current_user.id)
                    session.add(term)
                term.title = title
                term.body = body
                term.sort_order = int(request.form.get("sort_order") or 1)
                term.is_active = bool(request.form.get("is_active"))
                session.commit()
                flash("تم حفظ بند العقد", "success")
            else:
                flash("عنوان البند ونصه مطلوبان", "danger")
        terms = session.query(BusRentalContractTerm).order_by(BusRentalContractTerm.sort_order.asc()).all()
        edit_id = request.args.get("edit", "")
        edit_term = session.query(BusRentalContractTerm).filter(BusRentalContractTerm.id == edit_id).first() if edit_id else None
        return render_template("marketing/bus_rental_contract_terms.html", terms=terms, edit_term=edit_term)


@marketing_bp.route("/bus-rental-contracts/<contract_id>/signed-upload", methods=["POST"])
@login_required
def bus_rental_contract_signed_upload(contract_id):
    from werkzeug.utils import secure_filename
    import os
    if not _is_marketing_user(current_user):
        flash("رفع النسخة الموقعة متاح لقسم التسويق التجاري فقط", "danger")
        return redirect(url_for("marketing.bus_rental_contracts_list"))
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        uploaded = request.files.get("signed_file")
        if not contract or not uploaded or not uploaded.filename:
            flash("اختر ملف العقد الموقع أولًا", "danger")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        if contract.status not in ("approved", "printed", "signed", "active"):
            flash("لا يمكن رفع النسخة الموقعة قبل الاعتماد التنفيذي", "warning")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        filename = secure_filename(uploaded.filename)
        if not filename.lower().endswith((".pdf", ".png", ".jpg", ".jpeg")):
            flash("يسمح برفع PDF أو صور JPG وPNG فقط", "danger")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        folder = os.path.join("data", "uploads", "bus_rental_contracts")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{contract.contract_number}_{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_{filename}")
        uploaded.save(path)
        contract.signed_attachment_path = path.replace("\\", "/")
        contract.signed_uploaded_by = current_user.id
        contract.signed_uploaded_at = datetime.utcnow()
        contract.status = "active"
        session.commit()
        flash("تم حفظ النسخة الإلكترونية الموقعة وأصبح العقد ساريًا", "success")
        return redirect(url_for("marketing.bus_rental_contracts_list"))


@marketing_bp.route("/bus-rental-contracts/<contract_id>/signed-file")
@login_required
def bus_rental_contract_signed_file(contract_id):
    import os
    with get_web_session() as session:
        contract = session.query(BusRentalContract).filter(BusRentalContract.id == contract_id).first()
        if not contract or not contract.signed_attachment_path or not os.path.exists(contract.signed_attachment_path):
            flash("النسخة الموقعة غير موجودة", "warning")
            return redirect(url_for("marketing.bus_rental_contracts_list"))
        return send_file(contract.signed_attachment_path, as_attachment=False)


# ============================================================
# WORK ORDERS
# ============================================================

@marketing_bp.route("/work-orders")
@login_required
def work_orders_list():
    with get_web_session() as session:
        status = request.args.get("status", None)
        query = session.query(WorkOrder).options(joinedload(WorkOrder.client)).filter(WorkOrder.is_deleted == False)
        if status:
            if status == "approved":
                query = query.filter(WorkOrder.status.in_(["approved", "active"]))
            else:
                query = query.filter(WorkOrder.status == status)
        orders = query.order_by(WorkOrder.created_at.desc()).all()
        total = session.query(WorkOrder).filter(WorkOrder.is_deleted == False).count()
        draft_count = session.query(WorkOrder).filter(WorkOrder.is_deleted == False, WorkOrder.status == "draft").count()
        marketing_approved_count = session.query(WorkOrder).filter(WorkOrder.is_deleted == False, WorkOrder.status == "marketing_approved").count()
        movement_approved_count = session.query(WorkOrder).filter(WorkOrder.is_deleted == False, WorkOrder.status == "movement_approved").count()
        finance_approved_count = session.query(WorkOrder).filter(WorkOrder.is_deleted == False, WorkOrder.status == "finance_approved").count()
        approved_count = session.query(WorkOrder).filter(WorkOrder.is_deleted == False, WorkOrder.status.in_(["approved", "active"])).count()
        return render_template(
            "marketing/work_orders_list.html",
            page_title="اوامر التشغيل",
            orders=orders,
            current_status=status,
            total_orders=total,
            draft_count=draft_count,
            marketing_approved_count=marketing_approved_count,
            movement_approved_count=movement_approved_count,
            finance_approved_count=finance_approved_count,
            approved_count=approved_count,
        )


@marketing_bp.route("/api/check-duplicate", methods=["POST"])
@login_required
def check_duplicate_order():
    data = request.get_json()
    client_id = data.get("client_id")
    departure_date = data.get("departure_date")
    return_date = data.get("return_date")
    destination = data.get("destination")
    bus_count = data.get("bus_count")
    duration = data.get("duration")
    exclude_id = data.get("exclude_id")
    if not client_id or not departure_date:
        return jsonify({"duplicates": []})
    with get_web_session() as session:
        q = session.query(WorkOrder).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.client_id == client_id
        )
        if exclude_id:
            q = q.filter(WorkOrder.id != exclude_id)
        orders = q.all()
        duplicates = []
        for o in orders:
            score = 0
            if o.departure_date and departure_date:
                try:
                    dep_date = datetime.strptime(departure_date, "%Y-%m-%d").date()
                    from datetime import timedelta
                    date_diff = abs((o.departure_date - dep_date).days)
                    if date_diff == 0:
                        score += 3
                    elif date_diff <= 3:
                        score += 2
                    elif date_diff <= 7:
                        score += 1
                except ValueError:
                    pass
            if o.destination and destination:
                if o.destination.strip() == destination.strip():
                    score += 2
                elif destination.strip() in o.destination.strip() or o.destination.strip() in destination.strip():
                    score += 1
            if o.buses and bus_count:
                if len(o.buses) == int(bus_count):
                    score += 2
            if o.duration_days and duration:
                if o.duration_days == int(duration):
                    score += 2
            if o.return_date and return_date:
                try:
                    ret_date = datetime.strptime(return_date, "%Y-%m-%d").date()
                    if o.return_date == ret_date:
                        score += 2
                except ValueError:
                    pass
            if score >= 4:
                duplicates.append({
                    "id": o.id,
                    "order_number": o.order_number,
                    "departure_date": o.departure_date.strftime('%Y-%m-%d') if o.departure_date else "-",
                    "return_date": o.return_date.strftime('%Y-%m-%d') if o.return_date else "-",
                    "destination": o.destination or "-",
                    "total_value": o.total_value,
                    "status": o.status,
                    "buses": len(o.buses) if o.buses else 0,
                    "duration": o.duration_days or 0,
                })
        return jsonify({"duplicates": duplicates})


@marketing_bp.route("/api/trip-locations", methods=["GET"])
@login_required
def trip_locations():
    with get_web_session() as session:
        from_values = session.query(WorkOrder.trip_from).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_from.isnot(None),
            WorkOrder.trip_from != ""
        ).distinct().all()
        to_values = session.query(WorkOrder.trip_to).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_to.isnot(None),
            WorkOrder.trip_to != ""
        ).distinct().all()
        return jsonify({
            "from": sorted([v[0] for v in from_values]),
            "to": sorted([v[0] for v in to_values])
        })


def _can_adjust(session):
    """v2.69: صلاحية إظهار أدوات تعديل القيمة المالية (زيادة/تخفيض) في نموذج أمر التشغيل.

    تُدار من صفحة المستخدمين (بطاقة «صلاحيات التسويق التجاري») — الافتراضي مخفية
    للجميع، ولا يُقبل أي تعديل على أعمدة adjustment_* في النموذج دونها.
    """
    if not current_user.is_authenticated:
        return False
    sp = session.query(UserSidebarPermission).filter(
        UserSidebarPermission.user_id == current_user.id,
        UserSidebarPermission.module_name == "mkt_adjust",
    ).first()
    return bool(sp and sp.can_view)


def _can_split(session):
    """v2.87/v2.90: صلاحية قسمة عمولة السائق (زر «قسمة» في المستحقات/أمر التشغيل).

    التحكم من صفحة المستخدمين (بطاقة «صلاحيات التسويق التجاري»):
    - صلاحية صريحة (mkt_split): تتفعّل أو تُوقف من هناك — التفوق لها دائماً.
    - بدون صلاحية صريحة: قاعدة الدور — صاحب دور «مدير النظام» أو
      «مدير التسويق التجاري» يرى الزر تلقائياً (v2.90)، ويمكن إيقافه لاحقاً
      من صفحة المستخدمين بإنزال الصلاحية صراحةً.
    - باقي المستخدمين: مخفية (الافتراضي العام).
    """
    if not current_user.is_authenticated:
        return False
    sp = session.query(UserSidebarPermission).filter(
        UserSidebarPermission.user_id == current_user.id,
        UserSidebarPermission.module_name == "mkt_split",
    ).first()
    if sp:
        return bool(sp.can_view)
    role_name = session.query(Role.name_ar).join(
        User, User.role_id == Role.id
    ).filter(User.id == current_user.id).scalar()
    return role_name in ("مدير النظام", "مدير التسويق التجاري")


def _apply_split_reductions(entitlements):
    """v2.89: إنزال نصيب السائق الأصلي عند اختيار «إنزال نصيب الغائب».

    split_pct يُحفظ على الأصلي فقط عند تفعيل الإنزال، ويعني النسبة المنقولة
    للبديل. المبلغ المنقول (نفس معادلة إنشاء سطر البديل) يُطرح من نصيب
    الأصلي على مستوى العرض فقط — بعد الإثراء (قراءة الحافلات) — فلا يُدوَّن
    في قاعدة البيانات ولا يُكرَّر. سطر البديل يبقى على نصيبه المحفوظ.
    """
    for e in entitlements:
        if getattr(e, "is_replacement", False):
            continue
        pct = getattr(e, "split_pct", None)
        if not pct:
            continue
        full_share = e.driver_share or 0
        moved = round(full_share * float(pct) / 100.0, 2)
        e.driver_share = round(full_share - moved, 2)
        e.net_entitlement = max(round((e.net_entitlement or 0) - moved, 2), 0.0)
        e.total_share = e.driver_share + (e.overnight_stay or 0)


def _split_context(session, entitlements, can_split):
    """v2.87: بيانات عرض القسمة لصفحة المستحقات/أمر التشغيل.

    ترجع: أسماء السائقين الأصليين لكل سطر بديل (orig_names)، وخيارات قائمة
    السائقين البديلين (split_options)، وتعليم كل سطر بعلامة splittable
    إن كان قابلاً للقسمة الآن. v2.89: تطبَّق أيضاً إنزال نصيب الأصلي
    وتضع نسبة البديل المعروضة (split_label_pct) على كل سطر.
    """
    _apply_split_reductions(entitlements)

    orig_ids = [
        e.replacement_of_id for e in entitlements
        if getattr(e, "is_replacement", False) and e.replacement_of_id
    ]
    orig_names = {}
    if orig_ids:
        for o in session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.id.in_(orig_ids)
        ).all():
            orig_names[o.id] = o.driver_name

    split_done = set()
    label_pct = {}
    if entitlements:
        for rid, rpct in session.query(
            SchoolDriverEntitlement.replacement_of_id,
            SchoolDriverEntitlement.split_pct,
        ).filter(
            SchoolDriverEntitlement.replacement_of_id.in_([e.id for e in entitlements])
        ).all():
            if rid:
                split_done.add(rid)
                label_pct[rid] = rpct

    for e in entitlements:
        e.split_done = e.id in split_done
        e.split_label_pct = label_pct.get(e.id)
        e.splittable = bool(
            can_split
            and not getattr(e, "is_replacement", False)
            and e.status != "cancelled"
            and e.id not in split_done
            and (e.driver_share or 0) > 0
        )

    opts = {}
    for d in session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.full_name_ar).all():
        opts[d.full_name_ar] = d.id or ""
    for e in entitlements:
        if e.driver_name:
            opts.setdefault(e.driver_name, "")
    split_options = [{"id": opts[n], "name": n} for n in sorted(opts)]
    return orig_names, split_options


def _pricing_mode(form) -> str:
    """وضع التسعير من النموذج: manual (افتراضي) / route / bus_rental.
    توافق مع النماذج القديمة التي ترسل is_auto_pricing فقط."""
    mode = form.get("pricing_mode") or ""
    if mode in ("manual", "route", "bus_rental"):
        return mode
    if form.get("is_auto_pricing") == "1":
        return "bus_rental"
    return "manual"


@marketing_bp.route("/work-orders/add", methods=["GET", "POST"])
@login_required
def work_order_add():
    if request.method == "POST":
        with get_web_session() as session:
            order_number = generate_next_order_number(session)
            # v2.69: قراءة الحقول المالية غير معتمَدة إلا بصلاحية mkt_adjust
            can_adjust = _can_adjust(session)
            # v2.93: تحقق خادمي — client_id فارغ كان IntegrityError 500،
            # وتاريخ غير صالح كان strptime 500
            errors = []
            client_id = request.form.get("client_id")
            if not client_id:
                errors.append("العميل مطلوب")
            start_date = request.form.get("departure_date")
            end_date = request.form.get("return_date")
            start_d = end_d = None
            if start_date:
                try:
                    start_d = datetime.strptime(start_date, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    errors.append("تاريخ المغادرة غير صالح")
            if end_date:
                try:
                    end_d = datetime.strptime(end_date, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    errors.append("تاريخ العودة غير صالح")
            if start_d and end_d and end_d < start_d:
                errors.append("تاريخ العودة قبل تاريخ المغادرة")
            if errors:
                flash("، ".join(errors), "danger")
                return redirect(url_for("marketing.work_order_add"))
            if start_d and end_d:
                bus_count = _to_int(request.form.get("bus_count"), 0)
                for i in range(bus_count):
                    driver_name = request.form.get(f"driver_name_{i}")
                    bus_number = request.form.get(f"bus_number_{i}")
                    driver_ok, driver_msg = check_driver_availability(session, driver_name, start_d, end_d)
                    if not driver_ok:
                        flash(driver_msg, "danger")
                        return redirect(url_for("marketing.work_order_add"))
                    bus_ok, bus_msg = check_bus_availability(session, bus_number, start_d, end_d)
                    if not bus_ok:
                        flash(bus_msg, "danger")
                        return redirect(url_for("marketing.work_order_add"))
            order = WorkOrder(
                order_number=order_number,
                contract_id=request.form.get("contract_id") or None,
                client_id=client_id,
                destination=request.form.get("destination") or request.form.get("trip_to") or "",
                contact_phone=request.form.get("contact_phone"),
                trip_route=request.form.get("trip_route"),
                trip_from=request.form.get("trip_from"),
                trip_to=request.form.get("trip_to"),
                duration_days=_to_int(request.form.get("duration_days"), 1),
                bus_count_requested=_to_int(request.form.get("bus_count_requested"), 1),
                bus_rental_value=_to_float(request.form.get("bus_rental_value")),
                bus_maintenance_value=_to_float(request.form.get("bus_maintenance_value")),
                driver_transport_value=_to_float(request.form.get("driver_transport_value")),
                trip_price=_to_float(request.form.get("trip_price")),
                total_value=_to_float(request.form.get("total_value")),
                estimated_distance=_to_float_opt(request.form.get("estimated_distance")),
                adjustment_percent=_to_float_opt(request.form.get("adjustment_percent")) if can_adjust else None,
                adjustment_value=_to_float_opt(request.form.get("adjustment_value")) if can_adjust else None,
                adjustment_type=(request.form.get("adjustment_type") or None) if can_adjust else None,
                departure_date=start_d,
                departure_time=parse_departure_time(request.form),
                return_time=parse_return_time(request.form),
                return_date=end_d,
                notes=request.form.get("notes"),
                is_draft=True,
                status="draft",
                created_by_user_id=current_user.id if current_user.is_authenticated else None,
                edited_by_user_id=current_user.id if current_user.is_authenticated else None,
                edited_by_name=current_user.full_name_ar if current_user.is_authenticated else None,
                order_type=request.form.get("order_type") or "new",
                related_order_id=request.form.get("related_order_id") or None,
                amendment_reason=request.form.get("amendment_reason") or None,
                trip_type=request.form.get("trip_type") or "internal",
                pricing_mode=_pricing_mode(request.form),
                is_auto_pricing=_pricing_mode(request.form) == "bus_rental",
            )
            session.add(order)
            session.flush()
            bus_count = _to_int(request.form.get("bus_count"), 0)
            for i in range(bus_count):
                vehicle_id = request.form.get(f"vehicle_id_{i}") or None
                driver_id = request.form.get(f"driver_id_{i}") or None
                bus_number = request.form.get(f"bus_number_{i}")
                driver_name = request.form.get(f"driver_name_{i}")
                if vehicle_id:
                    v = session.query(Vehicle).get(vehicle_id)
                    if v:
                        bus_number = v.plate_number
                        if not driver_id and v.driver_id:
                            driver_id = v.driver_id
                if driver_id:
                    d = session.query(Driver).get(driver_id)
                    if d:
                        driver_name = d.full_name_ar
                bus = WorkOrderBus(
                    work_order_id=order.id,
                    vehicle_id=vehicle_id,
                    driver_id=driver_id,
                    bus_number=bus_number,
                    driver_name=driver_name,
                    bus_price=_to_float(request.form.get(f"bus_price_{i}")),
                    driver_share_pct=_to_float(request.form.get(f"driver_share_pct_{i}"), 10),
                    driver_share_value=_to_float(request.form.get(f"driver_share_value_{i}")),
                    notes=request.form.get(f"bus_notes_{i}"),
                )
                session.add(bus)
            try:
                session.commit()
                if order.is_draft:
                    flash(f"تم حفظ أمر التشغيل رقم {order_number} كمسودة", "warning")
                else:
                    flash(f"تم إضافة أمر التشغيل رقم {order_number} بنجاح", "success")
                return redirect(url_for("marketing.work_order_detail", order_id=order.id))
            except Exception as e:
                session.rollback()
                import traceback
                traceback.print_exc()
                flash(f"خطأ في حفظ البيانات: {str(e)}", "danger")
    with get_web_session() as session:
        clients = session.query(MarketingClient).filter(
            MarketingClient.is_active == True
        ).order_by(MarketingClient.created_at.desc()).all()
        contracts = session.query(MarketingContract).all()
        next_order_number = generate_next_order_number(session)
        trip_from_values = session.query(WorkOrder.trip_from).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_from.isnot(None),
            WorkOrder.trip_from != ""
        ).distinct().all()
        trip_from_locations = sorted([v[0] for v in trip_from_values])
        trip_to_values = session.query(WorkOrder.trip_to).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_to.isnot(None),
            WorkOrder.trip_to != ""
        ).distinct().all()
        trip_to_locations = sorted([v[0] for v in trip_to_values])
        related_orders = session.query(WorkOrder).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.order_type == "new",
            WorkOrder.status.in_(["draft", "marketing_approved", "movement_approved", "finance_approved", "approved", "active"]),
        ).order_by(WorkOrder.created_at.desc()).all()
        return render_template(
            "marketing/work_order_form.html",
            page_title="إضافة أمر تشغيل",
            order=None,
            clients=clients,
            contracts=contracts,
            next_order_number=next_order_number,
            trip_from_locations=trip_from_locations,
            trip_to_locations=trip_to_locations,
            related_orders=related_orders,
            can_adjust=_can_adjust(session),
        )


@marketing_bp.route("/work-orders/<order_id>")
@login_required
def work_order_detail(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("امر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        all_orders = session.query(WorkOrder).filter(
            WorkOrder.is_deleted == False
        ).all()
        # v2.74: مطالبة الأمر لعرض حالة السداد في صندوق الاعتماد المالي
        # (المزامنة تضمن أن المتبقي/الحالة محدثين، وتُطوي إشعارات التحصيل القديمة)
        from src.core.models.marketing_models import FinancialClaim
        claim = session.query(FinancialClaim).filter(
            FinancialClaim.work_order_id == order.id
        ).first()
        if claim and _sync_claim_amounts(session, claim):
            session.commit()

        # v2.87: مستحقات هذا الأمر + زر قسمة العمولة (لا يمس أمر التشغيل نفسه)
        order_entitlements = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.work_order_id == order.id
        ).order_by(SchoolDriverEntitlement.created_at).all()
        can_split = _can_split(session)
        orig_names, split_options = _split_context(session, order_entitlements, can_split)

        return render_template(
            "marketing/work_order_detail.html",
            page_title=f"أمر تشغيل رقم {order.order_number}",
            order=order,
            all_orders=all_orders,
            now_datetime=datetime.utcnow(),
            claim=claim,
            order_entitlements=order_entitlements,
            can_split=can_split,
            split_options=split_options,
            orig_names=orig_names,
        )


@marketing_bp.route("/approval-tracking")
@login_required
def approval_tracking():
    with get_web_session() as session:
        now = datetime.utcnow()
        status_filter = request.args.get("status", "pending")
        q = session.query(WorkOrder).options(joinedload(WorkOrder.client)).filter(WorkOrder.is_deleted == False)
        if status_filter == "pending":
            q = q.filter(WorkOrder.status.in_(["draft", "marketing_approved", "movement_approved", "finance_approved"]))
        elif status_filter == "approved":
            q = q.filter(WorkOrder.status == "approved")
        elif status_filter == "cancelled":
            q = q.filter(WorkOrder.status == "cancelled")
        orders = q.order_by(WorkOrder.created_at.desc()).all()
        orders_data = []
        for order in orders:
            days_since = (now - order.created_at).days if order.created_at else 0
            delayed_dept = None
            if not order.marketing_approved:
                delayed_dept = "التسويق"
            elif not order.movement_approved:
                delayed_dept = "الحركة"
            elif not order.finance_approved:
                delayed_dept = "المالي"
            elif not order.executive_approved:
                delayed_dept = "المدير التنفيذي"
            mkt_delay = days_since if not order.marketing_approved else 0
            mov_delay = days_since if not order.movement_approved and order.marketing_approved else 0
            fin_delay = days_since if not order.finance_approved and order.movement_approved else 0
            exe_delay = days_since if not order.executive_approved and order.finance_approved else 0
            orders_data.append({
                "order": order,
                "days_since": days_since,
                "delayed_dept": delayed_dept,
                "mkt_delay": mkt_delay,
                "mov_delay": mov_delay,
                "fin_delay": fin_delay,
                "exe_delay": exe_delay,
                "client_name": order.client.name_ar if order.client else "-",
            })
        return render_template(
            "marketing/approval_tracking.html",
            orders_data=orders_data,
            status_filter=status_filter,
            now=now,
        )


@marketing_bp.route("/work-orders/<order_id>/edit", methods=["GET", "POST"])
@login_required
def work_order_edit(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("أمر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if order.marketing_approved or order.movement_approved or order.finance_approved or order.executive_approved:
            flash("لا يمكن تعديل أمر التشغيل بعد الاعتماد", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        if request.method == "POST":
            was_active = order.status == "active"
            existing_bus_count = len(order.buses)
            submitted_bus_count = _to_int(request.form.get("bus_count"), 0)
            # حماية من فقدان الحافلات إذا أرسلت صفحة التعديل نموذجًا فارغًا.
            if existing_bus_count and submitted_bus_count == 0:
                flash("لم تُرسل بيانات الحافلات الحالية — لم يتم حفظ التعديل لحماية بيانات الأمر", "danger")
                return redirect(url_for("marketing.work_order_edit", order_id=order_id))
            # v2.69: دون الصلاحية تُقيَّم قيم التعديل (زيادة/تخفيض) في قاعدة البيانات كما هي
            can_adjust = _can_adjust(session)
            if not request.form.get("client_id"):
                # v2.93: منع تفريغ العميل (IntegrityError عند الالتزام)
                flash("العميل مطلوب", "danger")
                return redirect(url_for("marketing.work_order_edit", order_id=order_id))
            order.contract_id = request.form.get("contract_id") or None
            order.client_id = request.form.get("client_id")
            order.contact_phone = request.form.get("contact_phone")
            order.trip_route = request.form.get("trip_route")
            order.trip_from = request.form.get("trip_from")
            order.trip_to = request.form.get("trip_to")
            order.destination = request.form.get("destination") or request.form.get("trip_to") or ""
            order.duration_days = _to_int(request.form.get("duration_days"), 1)
            order.bus_count_requested = _to_int(request.form.get("bus_count_requested"), 1)
            order.bus_maintenance_value = _to_float(request.form.get("bus_maintenance_value"))
            order.driver_transport_value = _to_float(request.form.get("driver_transport_value"))
            order.trip_price = _to_float(request.form.get("trip_price"))
            order.total_value = _to_float(request.form.get("total_value"))
            order.estimated_distance = _to_float_opt(request.form.get("estimated_distance"))
            if can_adjust:
                order.adjustment_percent = _to_float_opt(request.form.get("adjustment_percent"))
                order.adjustment_value = _to_float_opt(request.form.get("adjustment_value"))
                order.adjustment_type = request.form.get("adjustment_type") or None
            order.notes = request.form.get("notes")
            order.edited_by_user_id = current_user.id if current_user.is_authenticated else None
            order.edited_by_name = current_user.full_name_ar if current_user.is_authenticated else None
            dep = request.form.get("departure_date")
            ret = request.form.get("return_date")
            dep_d = ret_d = None
            if dep:
                try:
                    dep_d = datetime.strptime(dep, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    flash("تاريخ المغادرة غير صالح", "danger")
                    return redirect(url_for("marketing.work_order_edit", order_id=order_id))
            order.departure_time = parse_departure_time(request.form)
            order.return_time = parse_return_time(request.form)
            if ret:
                try:
                    ret_d = datetime.strptime(ret, "%Y-%m-%d").date()
                except (ValueError, TypeError):
                    flash("تاريخ العودة غير صالح", "danger")
                    return redirect(url_for("marketing.work_order_edit", order_id=order_id))
            order.departure_date = dep_d
            order.return_date = ret_d
            order.is_draft = True
            order.status = "draft"
            order.trip_type = request.form.get("trip_type") or "internal"
            order.pricing_mode = _pricing_mode(request.form)
            order.is_auto_pricing = order.pricing_mode == "bus_rental"
            # حذف الحافلات القديمة وإعادة اضافتها
            for old_bus in order.buses:
                session.delete(old_bus)
            session.flush()
            bus_count = submitted_bus_count
            for i in range(bus_count):
                vehicle_id = request.form.get(f"vehicle_id_{i}") or None
                driver_id = request.form.get(f"driver_id_{i}") or None
                bus_number = request.form.get(f"bus_number_{i}")
                driver_name = request.form.get(f"driver_name_{i}")
                if vehicle_id:
                    v = session.query(Vehicle).get(vehicle_id)
                    if v:
                        bus_number = v.plate_number
                        if not driver_id and v.driver_id:
                            driver_id = v.driver_id
                if driver_id:
                    d = session.query(Driver).get(driver_id)
                    if d:
                        driver_name = d.full_name_ar
                bus = WorkOrderBus(
                    work_order_id=order.id,
                    vehicle_id=vehicle_id,
                    driver_id=driver_id,
                    bus_number=bus_number,
                    driver_name=driver_name,
                    bus_price=_to_float(request.form.get(f"bus_price_{i}")),
                    driver_share_pct=_to_float(request.form.get(f"driver_share_pct_{i}"), 10),
                    driver_share_value=_to_float(request.form.get(f"driver_share_value_{i}")),
                    notes=request.form.get(f"bus_notes_{i}"),
                )
                session.add(bus)
            if was_active:
                order.marketing_approved = False
                order.finance_approved = False
                order.movement_approved = False
                order.executive_approved = False
                flash("تمت إعادة الاعتمادات بسبب التعديل على أمر التشغيل", "warning")
            session.commit()
            flash(f"تم حفظ التعديلات على أمر التشغيل رقم {order.order_number}", "success")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        clients = session.query(MarketingClient).filter(
            MarketingClient.is_active == True
        ).order_by(MarketingClient.created_at.desc()).all()
        contracts = session.query(MarketingContract).all()
        trip_from_values = session.query(WorkOrder.trip_from).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_from.isnot(None),
            WorkOrder.trip_from != ""
        ).distinct().all()
        trip_from_locations = sorted([v[0] for v in trip_from_values])
        trip_to_values = session.query(WorkOrder.trip_to).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.trip_to.isnot(None),
            WorkOrder.trip_to != ""
        ).distinct().all()
        trip_to_locations = sorted([v[0] for v in trip_to_values])
        related_orders = session.query(WorkOrder).filter(
            WorkOrder.is_deleted == False,
            WorkOrder.order_type == "new",
            WorkOrder.status.in_(["draft", "marketing_approved", "movement_approved", "finance_approved", "approved", "active"]),
        ).order_by(WorkOrder.created_at.desc()).all()
        existing_buses = [
            {
                "vehicle_id": bus.vehicle_id,
                "driver_id": bus.driver_id,
                "bus_number": bus.bus_number,
                "driver_name": bus.driver_name,
                "bus_price": bus.bus_price or 0,
                "driver_share_pct": bus.driver_share_pct if bus.driver_share_pct is not None else 10,
                "driver_share_value": bus.driver_share_value or 0,
                "notes": bus.notes or "",
            }
            for bus in order.buses
        ]
        return render_template(
            "marketing/work_order_form.html",
            page_title=f"تعديل أمر التشغيل رقم {order.order_number}",
            order=order,
            clients=clients,
            contracts=contracts,
            trip_from_locations=trip_from_locations,
            trip_to_locations=trip_to_locations,
            related_orders=related_orders,
            can_adjust=_can_adjust(session),
            existing_buses=existing_buses,
        )


@marketing_bp.route("/work-orders/<order_id>/delete", methods=["POST"])
@login_required
def work_order_delete(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("امر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if order.marketing_approved or order.movement_approved or order.finance_approved or order.executive_approved:
            flash("لا يمكن حذف أمر التشغيل بعد الاعتماد", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        order_number = order.order_number
        order.is_deleted = True
        from src.web.routes.recycle_bin import add_to_recycle_bin
        add_to_recycle_bin(
            session, "work_order", order.id,
            item_number=order_number,
            item_title=f"امر تشغيل - {order.client.name_ar if order.client else '-'}",
        )
        session.commit()
        flash(f"تم حذف أمر التشغيل رقم {order_number} (يمكن استعادته من سلة المحذوفات)", "warning")
        return redirect(url_for("marketing.work_orders_list"))


@marketing_bp.route("/work-orders/<order_id>/apply-discount", methods=["POST"])
@login_required
def work_order_apply_discount(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("امر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if not current_user.is_admin and current_user.role_name != "executive":
            flash("صلاحية مرفوضة - المدير التنفيذي فقط", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        if order.status == "cancelled":
            flash("لا يمكن التخفيض على أمر ملغي", "warning")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        discount_type = request.form.get("discount_type", "value")
        discount_value = float(request.form.get("discount_value") or 0)
        if discount_type == "percent":
            discount_percent = float(request.form.get("discount_percent") or 0)
            discount_value = order.total_value * (discount_percent / 100)
        discount_reason = request.form.get("discount_reason") or ""
        if discount_value <= 0:
            flash("قيمة التخفيض يجب ان تكون اكثر من صفر", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        if discount_value > order.total_value:
            flash("قيمة التخفيض لا يمكن ان تتجاوز القيمة الأصلية", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        order.executive_discount_value = discount_value
        order.executive_discount_reason = discount_reason
        order.executive_discount_by = current_user.full_name_ar if current_user.is_authenticated else current_user.username
        order.executive_discount_at = datetime.utcnow()
        order.final_value = order.total_value - discount_value
        session.commit()
        flash(f"تم تطبيق تخفيض {discount_value:,.0f} د.ل على أمر التشغيل رقم {order.order_number}", "success")
        return redirect(url_for("marketing.work_order_detail", order_id=order.id))


@marketing_bp.route("/work-orders/<order_id>/reverse-discount", methods=["POST"])
@login_required
def work_order_reverse_discount(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("امر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if not current_user.is_admin:
            flash("صلاحية مرفوضة - المدير التنفيذي فقط", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        if not order.executive_discount_value or order.executive_discount_value <= 0:
            flash("لا يوجد تخفيض لازالته", "warning")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        old_value = order.executive_discount_value
        order.executive_discount_value = 0
        order.executive_discount_reason = None
        order.executive_discount_by = None
        order.executive_discount_at = None
        order.final_value = 0
        session.commit()
        flash(f"تم التراجع عن التخفيض {old_value:,.0f} د.ل على أمر التشغيل رقم {order.order_number}", "success")
        return redirect(url_for("marketing.work_order_detail", order_id=order.id))


@marketing_bp.route("/work-orders/<order_id>/cancel", methods=["POST"])
@login_required
def work_order_cancel(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("امر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if order.status == "cancelled":
            flash("امر التشغيل ملغي بالفعل", "warning")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        has_approval = order.marketing_approved or order.movement_approved or order.finance_approved or order.executive_approved
        if has_approval and not current_user.is_admin:
            flash("لا يمكن الالغاء - صلاحية المدير التنفيذي فقط بعد الاعتماد", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order.id))
        order.status = "cancelled"
        order.is_draft = False
        # الغاء مستحقات السائقين المرتبطة
        ents = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.work_order_id == order.id
        ).all()
        for ent in ents:
            ent.status = "cancelled"
        session.commit()
        flash(f"تم الالغاء أمر التشغيل رقم {order.order_number}", "warning")
        return redirect(url_for("marketing.work_orders_list"))


@marketing_bp.route("/work-orders/delete-all", methods=["POST"])
@login_required
def work_order_delete_all():
    with get_web_session() as session:
        from src.core.security.auth_service import AuthService
        auth_service = AuthService(session)
        password = request.form.get("password", "")
        username = current_user.username if current_user.is_authenticated else "admin"
        user = auth_service.authenticate(username, password)
        if not user:
            flash("كلمة المرور غير صحيحة", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        orders = session.query(WorkOrder).filter(WorkOrder.is_deleted == False).all()
        count = 0
        from src.web.routes.recycle_bin import add_to_recycle_bin
        for order in orders:
            order.is_deleted = True
            add_to_recycle_bin(
                session, "work_order", order.id,
                item_number=order.order_number,
                item_title=f"امر تشغيل - {order.client.name_ar if order.client else '-'}",
            )
            count += 1
        session.commit()
        flash(f"تم حذف {count} أمر تشغيل (يمكن استعادتها من سلة المحذوفات)", "warning")
        return redirect(url_for("marketing.work_orders_list"))


def _notify_awaiting_movement(session, order):
    """v2.75: إشعار إدارة الحركة (من لديهم صلاحية عرض الحركة + الأدمن) بأن أمر
    التشغيل بانتظار اعتمادهم — زيادة عدّاد الإشعارات تستدعي عزّ الجرس والصوت
    على حساباتهم عبر مراقِب base (كل 5 ثوانٍ). لا تكرار لكل (مستخدم، أمر)."""
    from src.core.models.base_models import Notification, User, UserSidebarPermission
    from src.web.app import user_is_admin
    viewer_ids = {sp.user_id for sp in session.query(UserSidebarPermission).filter(
        UserSidebarPermission.module_name == "movement",
        UserSidebarPermission.can_view == True).all()}
    created = 0
    for u in session.query(User).filter(
            User.is_active == True, User.is_deleted == False).all():
        if not (u.id in viewer_ids or user_is_admin(u)):
            continue
        exists = session.query(Notification).filter(
            Notification.user_id == u.id,
            Notification.notification_type == "work_order_awaiting_movement",
            Notification.reference_id == order.id,
        ).first()
        if exists:
            continue
        session.add(Notification(
            user_id=u.id,
            title="أمر تشغيل بانتظار اعتماد الحركة",
            message=(f"أمر تشغيل رقم {order.order_number} للعميل "
                     f"{order.client.name_ar if order.client else '-'} "
                     f"بانتظار اعتماد قسم الحركة"),
            notification_type="work_order_awaiting_movement",
            reference_id=order.id,
            reference_type="work_order",
        ))
        created += 1
    return created


@marketing_bp.route("/work-orders/<order_id>/approve", methods=["POST"])
@login_required
def work_order_approve(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("أمر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        department = request.form.get("department")
        from src.web.app import user_is_admin
        if not user_is_admin(current_user):
            dept_code = getattr(getattr(current_user, "department", None), "code", None)
            required_code = {"marketing": "MKT", "movement": "OPS", "finance": "FIN"}.get(department)
            if department == "executive" or not required_code or dept_code != required_code:
                flash("لا تملك صلاحية اعتماد هذه المرحلة", "danger")
                return redirect(url_for("marketing.work_order_detail", order_id=order_id))
        now = datetime.utcnow()
        user_name = current_user.full_name_ar if current_user.is_authenticated else "غير معروف"
        from src.core.models.base_models import ApprovalStep
        steps = session.query(ApprovalStep).filter(
            ApprovalStep.is_active == True
        ).order_by(ApprovalStep.step_order).all()
        field_map = {
            "التسويق": "marketing_approved",
            "الحركة": "movement_approved",
            "المالية": "finance_approved",
            "المدير التنفيذي": "executive_approved",
        }
        dept_key_map = {
            "التسويق": "marketing",
            "الحركة": "movement",
            "المالية": "finance",
            "المدير التنفيذي": "executive",
        }
        current_step = None
        for step in steps:
            if dept_key_map.get(step.name) == department:
                current_step = step
                break
        if not current_step:
            flash("خطوة الاعتماد غير صالحة", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order_id))
        if current_step.required_approver_id and current_step.required_approver_id != current_user.id and not user_is_admin(current_user):
            flash("هذه الخطوة مخصصة لمعتمد محدد", "danger")
            return redirect(url_for("marketing.work_order_detail", order_id=order_id))
        for prev_step in steps:
            if prev_step.step_order >= current_step.step_order:
                break
            prev_field = field_map.get(prev_step.name)
            if prev_field and not getattr(order, prev_field, False):
                flash(f"يجب اعتماد {prev_step.name} أولاً", "danger")
                return redirect(url_for("marketing.work_order_detail", order_id=order_id))
        # v2.74: القسم المالي لا يُسمح له باعتماد أمر لم تُحصَّل قيمته بعد
        # (الزر يظهر لكن الضغط عليه يعود بتنبيه «لم يتم سداد هذا الأمر بعد»)
        fin_claim = None
        if department == "finance":
            from src.core.models.marketing_models import FinancialClaim
            fin_claim = session.query(FinancialClaim).filter(
                FinancialClaim.work_order_id == order.id
            ).first()
            if fin_claim:
                _sync_claim_amounts(session, fin_claim)
                if not fin_claim.is_fully_paid:
                    session.commit()  # حفظ تحديثات المزامنة قبل إعادة التوجيه
                    remaining = float(fin_claim.remaining_amount or 0)
                    flash(
                        f"لم يتم سداد قيمة هذا الأمر بعد — المتبقي {remaining:,.0f} د.ل من "
                        f"المطالبة {fin_claim.claim_number}. يجب تحصيلها بالكامل قبل اعتماد القسم المالي.",
                        "warning",
                    )
                    return redirect(
                        url_for("marketing.work_order_detail", order_id=order_id) + "#finance-approval"
                    )
        target_field = field_map.get(current_step.name)
        if target_field:
            setattr(order, target_field, True)
            setattr(order, f"{target_field}_at", now)
            setattr(order, f"{target_field}_by", user_name)
            if current_step.name == "المدير التنفيذي":
                order.status = "approved"
            else:
                order.status = f"{department}_approved"
            order.is_draft = False

            if department == "movement" and order.movement_approved:
                from src.core.models.marketing_models import FinancialClaim
                existing_claim = session.query(FinancialClaim).filter(
                    FinancialClaim.work_order_id == order.id
                ).first()
                if not existing_claim:
                    route_parts = []
                    if order.trip_from:
                        route_parts.append(order.trip_from)
                    if order.trip_to:
                        route_parts.append(order.trip_to)
                    route_desc = " ← ".join(route_parts) if route_parts else order.destination or "-"
                    final_val = order.final_value or order.total_value or 0
                    claim = FinancialClaim(
                        claim_number=_next_number(session, "FC", FinancialClaim, "claim_number"),
                        work_order_id=order.id,
                        client_id=order.client_id,
                        contract_id=order.contract_id,
                        claim_date=date.today(),
                        order_number=order.order_number,
                        destination=order.destination,
                        trip_from=order.trip_from,
                        trip_to=order.trip_to,
                        route_description=route_desc,
                        duration_days=order.duration_days or 1,
                        departure_date=order.departure_date,
                        return_date=order.return_date,
                        bus_count=order.bus_count_requested or 0,
                        total_value=order.total_value or 0,
                        adjustment_value=order.adjustment_value or 0,
                        executive_discount_value=order.executive_discount_value or 0,
                        final_value=final_val,
                        remaining_amount=final_val,
                        status="pending",
                        created_by="النظام",
                    )
                    session.add(claim)
                    session.flush()
                    from src.core.models.base_models import Notification, User
                    admin_users = session.query(User).filter(User.is_active == True).all()
                    for au in admin_users:
                        session.add(Notification(
                            user_id=au.id,
                            title="مطالبة مالية جديدة بانتظار التحصيل",
                            message=f"تم توليد مطالبة مالية رقم {claim.claim_number} للجهة {order.client.name_ar if order.client else ''} بمبلغ {final_val:,.0f} د.ل - امر تشغيل رقم {order.order_number}",
                            notification_type="finance_claim_pending",
                            reference_id=claim.id,
                            reference_type="financial_claim",
                        ))
        all_approved = True
        for step in steps:
            f = field_map.get(step.name)
            if f and not getattr(order, f, False):
                all_approved = False
                break
        if all_approved:
            order.status = "approved"
            order.is_draft = False
            # انشاء مستحقات السائقين تلقائياً
            if order.trip_type == "external":
                for wb in order.buses:
                    if wb.driver_name and wb.driver_share_value and wb.driver_share_value > 0:
                        existing_ent = session.query(SchoolDriverEntitlement).filter(
                            SchoolDriverEntitlement.work_order_id == order.id,
                            SchoolDriverEntitlement.bus_number == wb.bus_number,
                        ).first()
                        if not existing_ent:
                            route = ""
                            if order.trip_from or order.trip_to:
                                route = f"{order.trip_from or ''} ← {order.trip_to or ''}"
                            elif order.destination:
                                route = order.destination
                            elif order.trip_route:
                                route = order.trip_route
                            ent = SchoolDriverEntitlement(
                                month=order.departure_date.month if order.departure_date else datetime.now().month,
                                year=order.departure_date.year if order.departure_date else datetime.now().year,
                                driver_name=wb.driver_name or "",
                                driver_id=wb.driver_id,
                                school_name=order.client.name_ar if order.client else "",
                                bus_number=wb.bus_number,
                                trip_count=order.duration_days or 1,
                                driver_type="school",
                                work_order_id=order.id,
                                work_order_number=order.order_number,
                                route=route,
                                trip_value=(wb.bus_price or 0) * (order.duration_days or 1),
                                driver_share=wb.driver_share_value,
                                overnight_stay=order.bus_maintenance_value or 0,
                                total_share=wb.driver_share_value + (order.bus_maintenance_value or 0),
                                net_entitlement=wb.driver_share_value + (order.bus_maintenance_value or 0),
                                entitlement_value=(wb.bus_price or 0) * (order.duration_days or 1),
                                entitlement_date=order.departure_date or datetime.now().date(),
                                status="pending",
                            )
                            session.add(ent)
        # v2.75: تنبيه إدارة الحركة (جرس + صوت + بلاطة لوحة الحركة) فور اعتماد
        # التسويق — وإلا لم يصل أي تنبيه لحساب مدير الحركة
        if department == "marketing" and order.marketing_approved:
            _notify_awaiting_movement(session, order)
        # v2.74: بعد اعتماد المالية تُطوى إشعارات «في انتظار اعتمادك» فوراً
        # (لا حاجة لانتظار فتح صفحات المالية لتطويتها)
        if fin_claim:
            _reconcile_claim_notifications(session, fin_claim)
        session.commit()
        flash(f"تم اعتماد {current_step.name} بنجاح", "success")
        return redirect(url_for("marketing.work_order_detail", order_id=order_id))


# ============================================================
# ANNEXES
# ============================================================

@marketing_bp.route("/work-orders/<order_id>/annex/add", methods=["GET", "POST"])
@login_required
def annex_add(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("أمر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        if request.method == "POST":
            annex_count = session.query(WorkOrderAnnex).filter(
                WorkOrderAnnex.work_order_id == order_id
            ).count()
            annex_number = f"{order.order_number}/{annex_count + 1}"
            annex = WorkOrderAnnex(
                work_order_id=order_id,
                annex_number=annex_number,
                title=request.form.get("title", ""),
                extended_days=_to_int(request.form.get("extended_days"), 0),
                new_bus_count=_to_int(request.form.get("new_bus_count"), 0),
                reduction_days=_to_int(request.form.get("reduction_days"), 0),
                reduction_value=_to_float(request.form.get("reduction_value")),
                replacement_bus_number=request.form.get("replacement_bus_number"),
                replacement_driver_name=request.form.get("replacement_driver_name"),
                total_value=_to_float(request.form.get("total_value")),
                notes=request.form.get("notes"),
            )
            session.add(annex)
            session.commit()
            flash(f"تم إضافة الملحق رقم {annex_number} بنجاح", "success")
            return redirect(url_for("marketing.work_order_detail", order_id=order_id))
        return render_template(
            "marketing/annex_form.html",
            page_title=f"إضافة ملحق لأمر التشغيل {order.order_number}",
            order=order,
        )


# ============================================================
# TRIPS
# ============================================================

@marketing_bp.route("/trips")
@login_required
def trips_list():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)
        client_id = request.args.get("client_id", "").strip()

        q = session.query(Trip).filter(
            extract('month', Trip.trip_date) == month,
            extract('year', Trip.trip_date) == year
        )
        if client_id:
            q = q.filter(Trip.client_id == client_id)
        trips = q.order_by(Trip.trip_date.desc()).all()
        total_value = sum(t.value for t in trips)

        trips_data = []
        for t in trips:
            emaar = t.bus_number or ''
            if t.work_order_id:
                wob = session.query(WorkOrderBus).filter(WorkOrderBus.work_order_id == t.work_order_id).first()
                if wob and wob.vehicle_id:
                    v = session.query(Vehicle).filter(Vehicle.id == wob.vehicle_id).first()
                    if v and v.emaar_number:
                        emaar = v.emaar_number
            trips_data.append({"trip": t, "emaar": emaar})

        clients = session.query(MarketingClient).order_by(MarketingClient.name_ar).all()

        return render_template(
            "marketing/trips_list.html",
            page_title="كشف الرحلات",
            trips=trips_data,
            total_value=total_value,
            current_month=month,
            current_year=year,
            clients=clients,
            selected_client=client_id,
        )


@marketing_bp.route("/trips/approve", methods=["POST"])
@login_required
def trips_approve():
    with get_web_session() as session:
        data = request.get_json()
        month = data.get("month", datetime.now().month)
        year = data.get("year", datetime.now().year)
        role = data.get("role")

        from src.core.models.hr_models import AttendanceApproval

        approval = session.query(AttendanceApproval).filter(
            AttendanceApproval.year == year,
            AttendanceApproval.month == month,
            AttendanceApproval.person_type == f"trips_{role}",
        ).first()

        if not approval:
            approval = AttendanceApproval(
                year=year, month=month, person_type=f"trips_{role}"
            )
            session.add(approval)

        now = datetime.utcnow()
        if role == "marketing":
            if approval.executive_approved:
                approval.executive_approved = False
                approval.executive_approved_by = None
                approval.executive_approved_at = None
            else:
                approval.executive_approved = True
                approval.executive_approved_by = str(current_user.id)
                approval.executive_approved_at = now
        elif role == "executive":
            if approval.hr_approved:
                approval.hr_approved = False
                approval.hr_approved_by = None
                approval.hr_approved_at = None
            else:
                approval.hr_approved = True
                approval.hr_approved_by = str(current_user.id)
                approval.hr_approved_at = now

        session.commit()
        return jsonify({"success": True, "marketing": approval.executive_approved, "executive": approval.hr_approved})


@marketing_bp.route("/trips/approval-status")
@login_required
def trips_approval_status():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)

        from src.core.models.hr_models import AttendanceApproval

        approval = session.query(AttendanceApproval).filter(
            AttendanceApproval.year == year,
            AttendanceApproval.month == month,
        ).filter(
            AttendanceApproval.person_type.like("trips_%")
        ).all()

        result = {"marketing": False, "executive": False}
        for a in approval:
            if a.person_type == "trips_marketing" and a.executive_approved:
                result["marketing"] = True
            elif a.person_type == "trips_executive" and a.hr_approved:
                result["executive"] = True

        return jsonify(result)


# ============================================================
# SCHOOL DRIVER ENTITLEMENTS
# ============================================================

@marketing_bp.route("/school-drivers")
@login_required
def school_drivers_list():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)
        search_driver = request.args.get("driver_name", "").strip()
        search_entity = request.args.get("entity_name", "").strip()
        search_type = request.args.get("driver_type", "").strip()

        all_entities = session.query(SchoolDriverEntitlement.school_name).filter(
            SchoolDriverEntitlement.month == month,
            SchoolDriverEntitlement.year == year
        ).distinct().order_by(SchoolDriverEntitlement.school_name).all()
        all_entities = [e[0] for e in all_entities if e[0]]

        all_drivers = session.query(SchoolDriverEntitlement.driver_name).filter(
            SchoolDriverEntitlement.month == month,
            SchoolDriverEntitlement.year == year
        ).distinct().order_by(SchoolDriverEntitlement.driver_name).all()
        all_drivers = [d[0] for d in all_drivers if d[0]]

        q = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.month == month,
            SchoolDriverEntitlement.year == year
        )
        if search_driver:
            q = q.filter(SchoolDriverEntitlement.driver_name == search_driver)
        if search_entity:
            q = q.filter(SchoolDriverEntitlement.school_name == search_entity)
        if search_type:
            q = q.filter(SchoolDriverEntitlement.driver_type == search_type)
        entitlements = q.order_by(SchoolDriverEntitlement.driver_name).all()

        for ent in entitlements:
            if ent.work_order_id:
                wo = session.query(WorkOrder).filter(WorkOrder.id == ent.work_order_id).first()
                if wo:
                    ent.work_order_number = wo.order_number
                    ent.route = f"{wo.trip_from or ''} ← {wo.trip_to or ''}" if wo.trip_from or wo.trip_to else wo.destination or ""
                    # v2.87: سطر البديل يعرض نصيبه المخفَّض المحفوظ (50%) ولا يُستبدل
                    # بإجمالي نصيبات حافلات الأمر كغيره من الأسطوار
                    if getattr(ent, "is_replacement", False):
                        ent.total_share = (ent.driver_share or 0) + (ent.overnight_stay or 0)
                        continue
                    wo_buses = session.query(WorkOrderBus).filter(WorkOrderBus.work_order_id == wo.id).all()
                    total_trip_value = 0
                    total_driver_share = 0
                    for wb in wo_buses:
                        bus_trip_val = (wb.bus_price or 0) * (wo.duration_days or 1)
                        total_trip_value += bus_trip_val
                        total_driver_share += wb.driver_share_value or 0
                    ent.trip_value = total_trip_value
                    ent.driver_share = total_driver_share
                    ent.total_share = ent.driver_share + ent.overnight_stay

        can_split = _can_split(session)
        orig_names, split_options = _split_context(session, entitlements, can_split)

        total_trips = sum(e.trip_count for e in entitlements)
        total_value = sum(e.total_share for e in entitlements)

        from collections import OrderedDict
        grouped = OrderedDict()
        for ent in entitlements:
            name = ent.driver_name or 'غير محدد'
            if name not in grouped:
                grouped[name] = {
                    'driver_name': name,
                    'trips': [],
                    'total_trip_value': 0,
                    'total_driver_share': 0,
                    'total_overnight': 0,
                    'total_share': 0,
                }
            grouped[name]['trips'].append(ent)
            grouped[name]['total_trip_value'] += ent.trip_value or 0
            grouped[name]['total_driver_share'] += ent.driver_share or 0
            grouped[name]['total_overnight'] += ent.overnight_stay or 0
            grouped[name]['total_share'] += ent.total_share or 0

        return render_template(
            "marketing/school_drivers.html",
            page_title="مستحقات السائقين",
            entitlements=entitlements,
            grouped=grouped,
            total_trips=total_trips,
            total_value=total_value,
            current_month=month,
            current_year=year,
            search_driver=search_driver,
            search_entity=search_entity,
            search_type=search_type,
            all_drivers=all_drivers,
            all_entities=all_entities,
            can_split=can_split,
            split_options=split_options,
            orig_names=orig_names,
        )


# ============================================================
# SPLIT DRIVER COMMISSION (قسمة عمولة السائق مع بديل) — v2.87
# ============================================================

@marketing_bp.route("/entitlements/<ent_id>/split", methods=["POST"])
@login_required
def entitlement_split(ent_id):
    """v2.87/v2.89: إضافة سطر مستحقات للسائق البديل بنسبة يدوية (1-100%).

    الخيار «إنزال نصيب الغائب» يحفظ split_pct على الأصلي فيُطرح مبلغ البديل
    من نصيبه عند العرض. بدونه يبقى الأصلي على كامل نصيبه. لا يُمس أمر
    التشغيل إطلاقاً، والعملية تُدوَّن في سجل التدقيق.
    """
    with get_web_session() as session:
        back = request.form.get("back") or ""
        if not back.startswith("/"):
            back = url_for("marketing.school_drivers_list")

        if not _can_split(session):
            flash("لا تملك صلاحية قسمة عمولة السائق", "danger")
            return redirect(back)

        orig = session.query(SchoolDriverEntitlement).get(ent_id)
        if not orig:
            flash("المستحق غير موجود", "danger")
            return redirect(back)
        if getattr(orig, "is_replacement", False):
            flash("لا يمكن تقسيم نصيب بديل — القسمة تُطبَّق على المستحق الأصلي فقط", "danger")
            return redirect(back)
        if orig.status == "cancelled":
            flash("لا يمكن تقسيم مستحق ملغٍ", "danger")
            return redirect(back)
        already = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.replacement_of_id == orig.id
        ).first()
        if already:
            flash(f"تمت قسمة هذا المستحق مسبقاً — البديل {already.driver_name} مسجَّل بنسبة {(already.split_pct or 50):.0f}%", "warning")
            return redirect(back)

        share = orig.driver_share or 0
        if share <= 0:
            flash("لا توجد نسبة مسجّلة في هذا المستحق لتقسيمها", "danger")
            return redirect(back)

        rep_name = (request.form.get("replacement_name") or "").strip()
        rep_id = (request.form.get("replacement_id") or "").strip() or None
        reason = (request.form.get("split_reason") or "").strip()
        if not rep_name:
            flash("اختر سائق البديل", "danger")
            return redirect(back)
        if rep_name == orig.driver_name:
            flash("لا يمكن أن يكون البديل هو السائق نفسه", "danger")
            return redirect(back)

        pct_raw = (request.form.get("split_pct") or "").strip()
        try:
            pct = float(pct_raw) if pct_raw else 50.0
        except ValueError:
            pct = -1.0
        if pct <= 0 or pct > 100:
            flash("أدخل نسبة قسمة صحيحة بين 1 و 100", "danger")
            return redirect(back)
        # v2.89: خيار إنزال نصيب السائق الغائب بالمقدار المنقول للبديل
        reduce_orig = (request.form.get("reduce_original") or "").strip().lower() in ("1", "on", "true", "yes")

        new_share = round(share * pct / 100.0, 2)
        rep = SchoolDriverEntitlement(
            month=orig.month,
            year=orig.year,
            driver_name=rep_name,
            driver_id=rep_id,
            school_name=orig.school_name,
            bus_number=orig.bus_number,
            trip_count=orig.trip_count,
            driver_type=orig.driver_type,
            entitlement_value=orig.entitlement_value,
            company_share=orig.company_share,
            net_entitlement=new_share,
            entitlement_date=orig.entitlement_date,
            status="pending",
            notes=reason or f"بديل عن {orig.driver_name} — {pct:.0f}% من نصيبه",
            work_order_id=orig.work_order_id,
            work_order_number=orig.work_order_number,
            route=orig.route,
            trip_value=orig.trip_value,
            driver_share=new_share,
            overnight_stay=0.0,
            total_share=new_share,
            is_replacement=True,
            replacement_of_id=orig.id,
            split_pct=pct,
        )
        session.add(rep)
        if reduce_orig:
            # v2.89: علامة + نسبة الإنزال على الأصلي — تُطبَّق على قيم العرض
            # (بعد قراءة الحافلات) في _apply_split_reductions ولا تُدوَّن هنا
            orig.split_pct = pct

        from src.core.models.base_models import AuditLog
        session.add(AuditLog(
            user_id=current_user.id,
            username=current_user.username,
            action="split",
            module="marketing",
            entity_type="school_driver_entitlement",
            entity_id=orig.id,
            entity_label=f"{orig.work_order_number or '-'}: {orig.driver_name} ← {rep_name}",
            old_values=f"driver_share={share}",
            new_values=f"replacement={rep_name} share={new_share} pct={pct:.0f}% "
                       f"reduce_original={reduce_orig}" + (f" reason={reason}" if reason else ""),
        ))
        session.commit()

        if reduce_orig:
            flash(
                f"تمت قسمة نصيب {orig.driver_name} — أُضيف {rep_name} بنسبة {pct:.0f}% "
                f"({new_share:,.0f} د.ل) وانخفض نصيب {orig.driver_name} إلى "
                f"{round(share - new_share, 2):,.0f} د.ل ({100 - pct:.0f}%)",
                "success",
            )
        else:
            flash(
                f"تمت قسمة نصيب {orig.driver_name} — أُضيف {rep_name} بنسبة {pct:.0f}% "
                f"({new_share:,.0f} د.ل) ويبقى {orig.driver_name} على كامل نصيبه {share:,.0f} د.ل",
                "success",
            )
        return redirect(back)


# ============================================================
# SCHOOL DRIVERS PRINT PREVIEW
# ============================================================

@marketing_bp.route("/school-drivers/print")
@login_required
def school_drivers_print():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)
        entitlements = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.month == month,
            SchoolDriverEntitlement.year == year
        ).order_by(SchoolDriverEntitlement.driver_name).all()

        for ent in entitlements:
            if ent.work_order_id:
                wo = session.query(WorkOrder).filter(WorkOrder.id == ent.work_order_id).first()
                if wo:
                    ent.work_order_number = wo.order_number
                    ent.route = f"{wo.trip_from or ''} ← {wo.trip_to or ''}" if wo.trip_from or wo.trip_to else wo.destination or ""
                    # v2.87: سطر البديل يعرض نصيبه المخفَّض المحفوظ ولا يُستبدل بإجمالي الحافلات
                    if getattr(ent, "is_replacement", False):
                        ent.total_share = (ent.driver_share or 0) + (ent.overnight_stay or 0)
                        continue
                    wo_buses = session.query(WorkOrderBus).filter(WorkOrderBus.work_order_id == wo.id).all()
                    total_trip_value = 0
                    total_driver_share = 0
                    for wb in wo_buses:
                        bus_trip_val = (wb.bus_price or 0) * (wo.duration_days or 1)
                        total_trip_value += bus_trip_val
                        total_driver_share += wb.driver_share_value or 0
                    ent.trip_value = total_trip_value
                    ent.driver_share = total_driver_share
                    ent.total_share = ent.driver_share + ent.overnight_stay

        # v2.87: أسماء السائقين الأصليين لشارة «بديل عن …» في الطباعة
        orig_names, _ = _split_context(session, entitlements, False)

        total_trips = sum(e.trip_count for e in entitlements)
        total_value = sum(e.total_share for e in entitlements)
        months_ar = ["يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو",
                     "يوليو", "اغسطس", "سبتمبر", "اكتوبر", "نوفمبر", "ديسمبر"]

        from collections import OrderedDict
        grouped = OrderedDict()
        for ent in entitlements:
            name = ent.driver_name or 'غير محدد'
            if name not in grouped:
                grouped[name] = {
                    'driver_name': name,
                    'trips': [],
                    'total_trip_value': 0,
                    'total_driver_share': 0,
                    'total_overnight': 0,
                    'total_share': 0,
                }
            grouped[name]['trips'].append(ent)
            grouped[name]['total_trip_value'] += ent.trip_value or 0
            grouped[name]['total_driver_share'] += ent.driver_share or 0
            grouped[name]['total_overnight'] += ent.overnight_stay or 0
            grouped[name]['total_share'] += ent.total_share or 0

        from src.core.models.hr_models import AttendanceApproval
        marketing_approval = session.query(AttendanceApproval).filter(
            AttendanceApproval.year == year,
            AttendanceApproval.month == month,
            AttendanceApproval.person_type == "school_drivers_marketing",
        ).first()
        executive_approval = session.query(AttendanceApproval).filter(
            AttendanceApproval.year == year,
            AttendanceApproval.month == month,
            AttendanceApproval.person_type == "school_drivers_executive",
        ).first()

        marketing_approved = marketing_approval.hr_approved if marketing_approval else False
        executive_approved = executive_approval.executive_approved if executive_approval else False
        marketing_by = marketing_approval.hr_approved_by if marketing_approval and marketing_approval.hr_approved else None
        executive_by = executive_approval.executive_approved_by if executive_approval and executive_approval.executive_approved else None

        return render_template(
            "marketing/school_drivers_print.html",
            entitlements=entitlements,
            grouped=grouped,
            total_trips=total_trips,
            total_value=total_value,
            current_month=month,
            current_year=year,
            months_ar=months_ar,
            today=date.today().strftime('%Y-%m-%d'),
            marketing_approved=marketing_approved,
            executive_approved=executive_approved,
            marketing_by=marketing_by,
            executive_by=executive_by,
            orig_names=orig_names,
        )


# ============================================================
# SCHOOL DRIVERS PDF REPORT
# ============================================================

@marketing_bp.route("/school-drivers/pdf")
@login_required
def school_drivers_pdf():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)
        entitlements = session.query(SchoolDriverEntitlement).filter(
            SchoolDriverEntitlement.month == month,
            SchoolDriverEntitlement.year == year
        ).order_by(SchoolDriverEntitlement.driver_name).all()
        # v2.89: إنزال نصيب الأصلي (إن تم قسمته) قبل جمع الاجماليات والرسم
        _apply_split_reductions(entitlements)
        total_trips = sum(e.trip_count for e in entitlements)
        total_value = sum(e.net_entitlement for e in entitlements)

        months_ar = ["يناير", "فبراير", "مارس", "ابريل", "مايو", "يونيو",
                     "يوليو", "اغسطس", "سبتمبر", "اكتوبر", "نوفمبر", "ديسمبر"]

        import arabic_reshaper
        from bidi.algorithm import get_display

        def ar(text):
            t = text or ""
            if len(t) <= 2:
                return t
            reshaped = arabic_reshaper.reshape(t)
            return get_display(reshaped)

        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas as pdf_canvas
        from reportlab.lib import colors
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        import io

        pdfmetrics.registerFont(TTFont("Ar", r"C:\Windows\Fonts\trado.ttf"))
        pdfmetrics.registerFont(TTFont("ArBd", r"C:\Windows\Fonts\tahomabd.ttf"))

        buf = io.BytesIO()
        page_w, page_h = landscape(A4)
        c = pdf_canvas.Canvas(buf, pagesize=landscape(A4))

        navy = colors.HexColor("#0f172a")
        navy_l = colors.HexColor("#1e293b")
        blue = colors.HexColor("#2563eb")
        green = colors.HexColor("#16a34a")
        red = colors.HexColor("#dc2626")
        amber = colors.HexColor("#d97706")
        slate = colors.HexColor("#64748b")
        bg_alt = colors.HexColor("#f1f5f9")
        line_c = colors.HexColor("#e2e8f0")
        white = colors.white

        margin = 12 * mm
        row_h = 7 * mm
        hdr_h = 8 * mm

        y = page_h - 10 * mm

        # Top bar
        c.setFillColor(navy)
        c.rect(0, y - 2*mm, page_w, 18*mm, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("ArBd", 18)
        c.drawCentredString(page_w/2, y + 5*mm, ar("شركة اعمار ليبيا لنقل الركاب"))
        c.setFont("Ar", 9)
        c.drawCentredString(page_w/2, y - 1*mm, ar("شركة اعمار ليبيا القابضة"))
        c.setFillColor(blue)
        c.rect(0, y - 2*mm, page_w, 1*mm, fill=1, stroke=0)
        y -= 22 * mm

        # Title
        title = f"كشف المستحقات الشهرية للسائقين — {months_ar[month-1]} {year}"
        c.setFillColor(navy)
        c.roundRect(margin, y - 4*mm, page_w - margin*2, 10*mm, 3, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("ArBd", 12)
        c.drawCentredString(page_w/2, y - 0.5*mm, ar(title))
        y -= 14 * mm

        # Table headers
        col_defs = [
            ("التسلسل", 12*mm),
            ("اسم الجهة", 40*mm),
            ("الباص", 18*mm),
            ("اسم السائق", 35*mm),
            ("عدد الرحلات", 18*mm),
            ("نوع السائق", 18*mm),
            ("الاستحقاق", 22*mm),
            ("نسبة الشركة 10%", 22*mm),
            ("صافي المستحق", 22*mm),
            ("تاريخ الاستحقاق", 22*mm),
            ("الحالة", 18*mm),
        ]

        x = margin
        c.setFillColor(navy)
        c.roundRect(x, y - hdr_h, page_w - margin*2, hdr_h, 2, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("ArBd", 7)
        for label, w in col_defs:
            c.drawCentredString(x + w/2, y - hdr_h + 2.5*mm, ar(label))
            x += w
        y -= hdr_h

        # Data rows
        for idx, ent in enumerate(entitlements):
            if y < 50 * mm:
                c.showPage()
                y = page_h - 15 * mm

            bg = bg_alt if idx % 2 == 0 else white
            c.setFillColor(bg)
            c.rect(margin, y - row_h, page_w - margin*2, row_h, fill=1, stroke=0)

            c.setStrokeColor(line_c)
            c.setLineWidth(0.3)
            c.line(margin, y - row_h, page_w - margin, y - row_h)

            x = margin
            c.setFillColor(colors.HexColor("#1e293b"))
            c.setFont("Ar", 6.5)

            type_labels = {"school": "مدارس", "trip": "رحلات", "reserve": "احتياطي"}
            status_labels = {"paid": "مدفوع", "pending": "بانتظار الدفع"}

            row_data = [
                str(idx + 1),
                ent.school_name or "-",
                ent.bus_number or "-",
                # v2.87: تمييز سطر البديل في تقرير PDF
                (ent.driver_name or "-") + (" (بديل)" if getattr(ent, "is_replacement", False) else ""),
                str(ent.trip_count),
                type_labels.get(ent.driver_type, ent.driver_type),
                f"{ent.entitlement_value:,.0f} د.ل",
                f"{ent.company_share:,.0f} د.ل",
                f"{ent.net_entitlement:,.0f} د.ل",
                ent.entitlement_date.strftime('%Y-%m-%d') if ent.entitlement_date else "-",
                status_labels.get(ent.status, ent.status),
            ]

            for i, (_, w) in enumerate(col_defs):
                val = ar(row_data[i]) if i not in [0, 4] else row_data[i]
                c.drawCentredString(x + w/2, y - row_h + 2*mm, val)
                x += w

            y -= row_h

        # Footer line
        y -= 3 * mm
        c.setStrokeColor(blue)
        c.setLineWidth(1.5)
        c.line(margin, y, page_w - margin, y)
        y -= 8 * mm

        # Summary
        c.setFillColor(navy)
        c.setFont("ArBd", 9)
        c.drawString(margin, y, ar(f"اجمالي المستحقات: {total_value:,.0f} د.ل"))
        c.drawString(margin + 100*mm, y, ar(f"اجمالي الرحلات: {total_trips} رحلة"))
        c.drawString(page_w/2, y, ar(f"عدد السائقين: {len(entitlements)}"))
        y -= 15 * mm

        # Approval stamps — v2.53: صورة توقيع وختم صاحب الصفة داخل كل صندوق
        stamp_w = 70 * mm
        stamp_h = 35 * mm
        stamp_gap = 15 * mm

        # صندوق الاعتماد لا يُرسم خارج الصفحة: صفحة جديدة إن لم يتسع
        if y - stamp_h < 12 * mm:
            c.showPage()
            y = page_h - 20 * mm

        from src.web.routes.users import draw_marks_pdf

        right_x = page_w - margin - stamp_w
        mid_x = right_x - stamp_w - stamp_gap
        left_x = mid_x - stamp_w - stamp_gap

        approval_boxes = [
            (right_x, blue, "قسم التسويق التجاري"),
            (mid_x, green, "المدير التنفيذي"),
            (left_x, amber, "المحاسب"),
        ]
        for bx, clr, role in approval_boxes:
            c.setStrokeColor(clr)
            c.setLineWidth(1.2)
            c.roundRect(bx, y - stamp_h, stamp_w, stamp_h, 4, stroke=1, fill=0)
            c.setFillColor(clr)
            c.setFont("ArBd", 8)
            c.drawCentredString(bx + stamp_w / 2, y - 6 * mm, ar(role))
            c.setFont("Ar", 6.5)
            c.setFillColor(slate)
            owner = draw_marks_pdf(c, bx + stamp_w / 2, y - 24 * mm, role,
                                   max_w=54 * mm, max_h=12 * mm, gap=1.5 * mm)
            if owner is not None:
                c.drawCentredString(bx + stamp_w / 2, y - 9.5 * mm, ar(owner.full_name_ar))
            else:
                c.drawCentredString(bx + stamp_w / 2, y - 9.5 * mm, ar("الاسم: ........................"))
            c.drawCentredString(bx + stamp_w / 2, y - 27 * mm, ar("التوقيع: ........................"))
            c.drawCentredString(bx + stamp_w / 2, y - 31.5 * mm, ar("التاريخ: ........................"))

        c.save()
        buf.seek(0)

        from flask import send_file
        filename = f"school_drivers_{year}_{month}.pdf"
        return send_file(buf, as_attachment=True, download_name=filename, mimetype="application/pdf")


# ============================================================
# DRIVER TRIPS
# ============================================================

@marketing_bp.route("/driver-trips")
@login_required
def driver_trips():
    with get_web_session() as session:
        month = request.args.get("month", datetime.now().month, type=int)
        year = request.args.get("year", datetime.now().year, type=int)
        orders = session.query(WorkOrder).options(
            joinedload(WorkOrder.client), joinedload(WorkOrder.buses)
        ).filter(
            WorkOrder.status.in_(["active", "completed"]),
            extract('month', WorkOrder.departure_date) == month,
            extract('year', WorkOrder.departure_date) == year
        ).order_by(WorkOrder.departure_date.desc()).all()
        trip_data = []
        serial = 0
        for order in orders:
            buses = order.buses if order.buses else []
            if buses:
                for bus in buses:
                    serial += 1
                    discount = ""
                    if order.adjustment_type == "reduce":
                        if order.adjustment_percent:
                            discount = f"{order.adjustment_percent}%"
                        elif order.adjustment_value:
                            discount = f"{order.adjustment_value:,.0f} د.ل"
                    elif order.adjustment_type == "increase":
                        if order.adjustment_percent:
                            discount = f"+{order.adjustment_percent}%"
                        elif order.adjustment_value:
                            discount = f"+{order.adjustment_value:,.0f} د.ل"
                    trip_data.append({
                        "serial": serial,
                        "driver_name": bus.driver_name or "-",
                        "rat": bus.bus_number or "-",
                        "order_number": order.order_number,
                        "created_at": order.created_at.strftime('%Y-%m-%d') if order.created_at else "-",
                        "client": order.client.name_ar if order.client else "-",
                        "trip_from": order.trip_from or "-",
                        "trip_to": order.trip_to or "-",
                        "total_value": order.total_value,
                        "discount": discount,
                        "bus_maintenance": order.bus_maintenance_value,
                        "order_id": order.id,
                    })
            else:
                serial += 1
                discount = ""
                if order.adjustment_type == "reduce":
                    if order.adjustment_percent:
                        discount = f"{order.adjustment_percent}%"
                    elif order.adjustment_value:
                        discount = f"{order.adjustment_value:,.0f} د.ل"
                elif order.adjustment_type == "increase":
                    if order.adjustment_percent:
                        discount = f"+{order.adjustment_percent}%"
                    elif order.adjustment_value:
                        discount = f"+{order.adjustment_value:,.0f} د.ل"
                trip_data.append({
                    "serial": serial,
                    "driver_name": "-",
                    "rat": "-",
                    "order_number": order.order_number,
                    "created_at": order.created_at.strftime('%Y-%m-%d') if order.created_at else "-",
                    "client": order.client.name_ar if order.client else "-",
                    "trip_from": order.trip_from or "-",
                    "trip_to": order.trip_to or "-",
                    "total_value": order.total_value,
                    "discount": discount,
                    "bus_maintenance": order.bus_maintenance_value,
                    "order_id": order.id,
                })
        total_value = sum(t["total_value"] for t in trip_data)
        total_maintenance = sum(t["bus_maintenance"] for t in trip_data)
        return render_template(
            "marketing/driver_trips.html",
            page_title="كشف السائقين",
            trip_data=trip_data,
            total_value=total_value,
            total_maintenance=total_maintenance,
            current_month=month,
            current_year=year,
            today=date.today().strftime('%Y-%m-%d'),
        )


# ============================================================
# API: CHECK DRIVER
# ============================================================

@marketing_bp.route("/api/check-driver", methods=["POST"])
@login_required
def check_driver():
    """API endpoint للتحقق من حالة السائق"""
    data = request.get_json()
    driver_name = data.get("driver_name")
    start_date = data.get("start_date")
    end_date = data.get("end_date")
    exclude_order_id = data.get("exclude_order_id")
    if start_date:
        start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
    if end_date:
        end_date = datetime.strptime(end_date, "%Y-%m-%d").date()
    with get_web_session() as session:
        available, message = check_driver_availability(session, driver_name, start_date, end_date, exclude_order_id)
        return jsonify({
            "available": available,
            "message": message
        })


# ============================================================
# DEVELOPMENT ROADMAP
# ============================================================

@marketing_bp.route("/roadmap")
@login_required
def roadmap():
    return render_template("marketing/roadmap.html", page_title="خطة التطوير المستقبلية")


# ============================================================
# API: CHECK BUS
# ============================================================

@marketing_bp.route("/api/check-bus", methods=["POST"])
@login_required
def check_bus():
    """API endpoint للتحقق من حالة الحافلة"""
    data = request.get_json()
    bus_number = data.get("bus_number")
    start_date = data.get("start_date")
    end_date = data.get("end_date")
    exclude_order_id = data.get("exclude_order_id")
    if start_date:
        start_date = datetime.strptime(start_date, "%Y-%m-%d").date()
    if end_date:
        end_date = datetime.strptime(end_date, "%Y-%m-%d").date()
    with get_web_session() as session:
        available, message = check_bus_availability(session, bus_number, start_date, end_date, exclude_order_id)
        return jsonify({
            "available": available,
            "message": message
        })


# ============================================================
# TRIP TRACKING
# ============================================================

@marketing_bp.route("/trip-tracking")
@login_required
def trip_tracking():
    with get_web_session() as session:
        today = date.today()
        drivers = session.query(Driver).filter(Driver.is_deleted == False).order_by(Driver.full_name_ar).all()
        vehicle_map = {v.driver_id: v for v in session.query(Vehicle).filter(Vehicle.is_deleted == False, Vehicle.driver_id.isnot(None)).all()}
        drivers_data = []
        for driver in drivers:
            vehicle = vehicle_map.get(driver.id)
            completed_orders = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status == "active",
                WorkOrder.return_date != None,
                WorkOrder.return_date < today
            ).order_by(WorkOrder.return_date.desc()).all()
            active_orders = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status == "active",
                WorkOrder.departure_date != None,
                WorkOrder.return_date != None,
                WorkOrder.departure_date <= today,
                WorkOrder.return_date >= today
            ).all()
            upcoming_orders = session.query(WorkOrder).join(WorkOrderBus).filter(
                WorkOrderBus.driver_id == driver.id,
                WorkOrder.status.in_(["active", "draft"]),
                WorkOrder.departure_date != None,
                WorkOrder.departure_date > today
            ).order_by(WorkOrder.departure_date).all()
            if vehicle or completed_orders or active_orders or upcoming_orders:
                drivers_data.append({
                    "driver": driver,
                    "vehicle": vehicle,
                    "completed": completed_orders,
                    "active": active_orders,
                    "upcoming": upcoming_orders,
                })
        return render_template("marketing/trip_tracking.html", drivers_data=drivers_data, today=today)


# ============================================================
# WORK ORDER PRINT
# ============================================================

@marketing_bp.route("/work-orders/<order_id>/print")
@login_required
def work_order_print(order_id):
    with get_web_session() as session:
        order = session.query(WorkOrder).get(order_id)
        if not order:
            flash("أمر التشغيل غير موجود", "danger")
            return redirect(url_for("marketing.work_orders_list"))
        all_orders = session.query(WorkOrder).filter(WorkOrder.is_deleted == False).all()
        return render_template(
            "marketing/work_order_print.html",
            order=order,
            all_orders=all_orders,
            today=date.today().strftime('%Y-%m-%d'),
        )


# ============================================================
# API: QUICK ADD DRIVER
# ============================================================

@marketing_bp.route("/api/quick-add-driver", methods=["POST"])
@login_required
def marketing_quick_add_driver():
    from flask import request as req
    data = req.get_json()
    name_ar = (data.get("name_ar") or "").strip()
    if not name_ar:
        return jsonify({"success": False, "message": "اسم السائق مطلوب"}), 400
    with get_web_session() as session:
        last = session.query(Driver.driver_number).order_by(Driver.created_at.desc()).first()
        if last and last[0]:
            import re
            m = re.match(r'^[A-Za-z]*(\d+)$', last[0])
            if m:
                num = int(m.group(1)) + 1
                driver_number = f"D{num:03d}"
            else:
                driver_number = "D001"
        else:
            driver_number = "D001"
        driver = Driver(
            driver_number=driver_number,
            full_name_ar=name_ar,
            phone=data.get("phone", "").strip() or None,
            license_type=data.get("license_type", "").strip() or None,
            status="active",
            created_by=current_user.id if current_user.is_authenticated else None,
        )
        session.add(driver)
        session.commit()
        return jsonify({
            "success": True,
            "id": driver.id,
            "name": driver.full_name_ar,
            "phone": driver.phone or "",
            "license": driver.license_type or "",
        })


# ============================================================
# VEHICLE DISTANCES - المسافات المقطوعة للسيارات
# ============================================================

@marketing_bp.route("/vehicle-distances")
@login_required
def vehicle_distances():
    with get_web_session() as session:
        from src.core.models.vehicle_models import Vehicle
        from sqlalchemy import func, extract

        search = request.args.get("search", "").strip()
        filter_month = request.args.get("month", "")
        filter_year = request.args.get("year", "")

        wo_filter = WorkOrder.is_deleted == False
        if filter_month:
            wo_filter = wo_filter & (extract('month', WorkOrder.departure_date) == int(filter_month))
        if filter_year:
            wo_filter = wo_filter & (extract('year', WorkOrder.departure_date) == int(filter_year))

        vehicles_q = session.query(
            Vehicle.id,
            Vehicle.plate_number,
            Vehicle.emaar_number,
            Vehicle.brand,
            Vehicle.model,
            Vehicle.current_km,
            Vehicle.status,
            func.coalesce(func.sum(WorkOrder.estimated_distance), 0).label("total_estimated_km"),
            func.count(WorkOrder.id).label("order_count"),
        ).outerjoin(
            WorkOrderBus, WorkOrderBus.vehicle_id == Vehicle.id
        ).outerjoin(
            WorkOrder, (WorkOrder.id == WorkOrderBus.work_order_id) & wo_filter
        ).filter(
            Vehicle.status != "deleted"
        )

        if search:
            vehicles_q = vehicles_q.filter(
                (Vehicle.plate_number.contains(search)) |
                (Vehicle.emaar_number.contains(search)) |
                (Vehicle.brand.contains(search)) |
                (Vehicle.model.contains(search))
            )

        vehicles = vehicles_q.group_by(Vehicle.id).order_by(Vehicle.plate_number).all()

        import calendar
        months = [("1", "يناير"), ("2", "فبراير"), ("3", "مارس"), ("4", "أبريل"),
                  ("5", "مايو"), ("6", "يونيو"), ("7", "يوليو"), ("8", "أغسطس"),
                  ("9", "سبتمبر"), ("10", "أكتوبر"), ("11", "نوفمبر"), ("12", "ديسمبر")]
        current_year = datetime.now().year
        years = [str(y) for y in range(current_year - 5, current_year + 1)]

        return render_template(
            "marketing/vehicle_distances.html",
            page_title="المسافات المقطوعة للسيارات",
            vehicles=vehicles,
            search=search,
            filter_month=filter_month,
            filter_year=filter_year,
            months=months,
            years=years,
            today=date.today().strftime('%Y-%m-%d'),
        )


# ============================================================
# BUS RENTAL PRICES - اسعار ايجار الحافلات
# ============================================================

@marketing_bp.route("/bus-rental-prices")
@login_required
def bus_rental_prices():
    with get_web_session() as session:
        from src.core.models.marketing_models import BusRentalPrice
        from src.core.models.base_models import VehicleType
        prices = session.query(BusRentalPrice).all()
        vehicle_types = session.query(VehicleType).filter(VehicleType.is_active == True).all()
        seats_map = {}
        for vt in vehicle_types:
            if vt.seats_count:
                seats_map[vt.id] = vt.seats_count
        return render_template(
            "marketing/bus_rental_prices.html",
            page_title="اسعار ايجار الحافلات",
            prices=prices,
            vehicle_types=vehicle_types,
            seats_map=seats_map,
        )


@marketing_bp.route("/bus-rental-prices/add", methods=["POST"])
@login_required
def bus_rental_price_add():
    with get_web_session() as session:
        from src.core.models.marketing_models import BusRentalPrice
        vehicle_type_id = request.form.get("vehicle_type_id")
        seats_count = request.form.get("seats_count") or None
        daily_price = float(request.form.get("daily_price") or 0)
        notes = request.form.get("notes") or None
        if not vehicle_type_id or daily_price <= 0:
            flash("يجب اختيار نوع السيارة وادخال سعر صحيح", "danger")
            return redirect(url_for("marketing.bus_rental_prices"))
        existing = session.query(BusRentalPrice).filter(
            BusRentalPrice.vehicle_type_id == vehicle_type_id,
            BusRentalPrice.seats_count == (int(seats_count) if seats_count else None)
        ).first()
        if existing:
            existing.daily_price = daily_price
            existing.notes = notes
            existing.seats_count = int(seats_count) if seats_count else None
            flash("تم تحديث السعر بنجاح", "success")
        else:
            price = BusRentalPrice(
                vehicle_type_id=vehicle_type_id,
                seats_count=int(seats_count) if seats_count else None,
                daily_price=daily_price,
                notes=notes,
                created_by=current_user.id if current_user.is_authenticated else None,
            )
            session.add(price)
            flash("تم اضافة السعر بنجاح", "success")
        session.commit()
        return redirect(url_for("marketing.bus_rental_prices"))


@marketing_bp.route("/bus-rental-prices/<price_id>/delete", methods=["POST"])
@login_required
def bus_rental_price_delete(price_id):
    with get_web_session() as session:
        from src.core.models.marketing_models import BusRentalPrice
        price = session.query(BusRentalPrice).get(price_id)
        if price:
            session.delete(price)
            session.commit()
            flash("تم حذف السعر بنجاح", "success")
        return redirect(url_for("marketing.bus_rental_prices"))


@marketing_bp.route("/bus-rental-prices/<price_id>/edit", methods=["POST"])
@login_required
def bus_rental_price_edit(price_id):
    with get_web_session() as session:
        from src.core.models.marketing_models import BusRentalPrice
        price = session.query(BusRentalPrice).get(price_id)
        if not price:
            flash("السعر غير موجود", "danger")
            return redirect(url_for("marketing.bus_rental_prices"))
        seats_count = request.form.get("seats_count") or None
        daily_price = float(request.form.get("daily_price") or 0)
        notes = request.form.get("notes") or None
        if daily_price <= 0:
            flash("يجب ادخال سعر صحيح", "danger")
            return redirect(url_for("marketing.bus_rental_prices"))
        price.seats_count = int(seats_count) if seats_count else None
        price.daily_price = daily_price
        price.notes = notes
        session.commit()
        flash("تم تحديث السعر بنجاح", "success")
        return redirect(url_for("marketing.bus_rental_prices"))


@marketing_bp.route("/api/bus-rental-price/<vehicle_type_id>")
@login_required
def api_bus_rental_price(vehicle_type_id):
    with get_web_session() as session:
        from src.core.models.marketing_models import BusRentalPrice
        price = session.query(BusRentalPrice).filter(
            BusRentalPrice.vehicle_type_id == vehicle_type_id
        ).first()
        if price:
            return jsonify({"success": True, "daily_price": price.daily_price, "seats_count": price.seats_count})
        return jsonify({"success": False, "daily_price": 0, "seats_count": 0})


@marketing_bp.route("/api/vehicle-type-seats/<vehicle_type_id>")
@login_required
def api_vehicle_type_seats(vehicle_type_id):
    with get_web_session() as session:
        from src.core.models.base_models import VehicleType
        vt = session.query(VehicleType).get(vehicle_type_id)
        if vt and vt.seats_count:
            return jsonify({"success": True, "seats_count": vt.seats_count})
        return jsonify({"success": True, "seats_count": 0})


@marketing_bp.route("/api/client-phone/<client_id>")
@login_required
def api_client_phone(client_id):
    with get_web_session() as session:
        client = session.query(MarketingClient).filter_by(id=client_id).first()
        if client:
            return jsonify({"success": True, "phone": client.phone or ""})
        return jsonify({"success": True, "phone": ""})


# ============================================================
# ROUTE TRIP PRICES - تسعير الرحلات بالمسار
# سعر ثابت حسب (من <- الى) ونوع الرحلة - لا يعتمد على عدد ايام الرحلة
# ============================================================

ROUTE_TRIP_ROUTE_LABELS = {
    "oneway": "ذهاب فقط",
    "roundtrip": "ذهاب و عودة",
    "return": "عودة فقط",
}


def _route_pricing_locations(session):
    """نقاط الانطلاق والوجهات من اوامر التشغيل + جدول تسعير المسارات (للاقتراحات)."""
    from src.core.models.marketing_models import RouteTripPrice
    locs = set()
    for col in (WorkOrder.trip_from, WorkOrder.trip_to):
        for v in session.query(col).filter(
            WorkOrder.is_deleted == False, col.isnot(None), col != ""
        ).distinct().all():
            if v[0] and v[0].strip():
                locs.add(v[0].strip())
    for col in (RouteTripPrice.route_from, RouteTripPrice.route_to):
        for v in session.query(col).distinct().all():
            if v[0] and v[0].strip():
                locs.add(v[0].strip())
    return sorted(locs)


def _read_route_pricing_form():
    """قراءة وتوحيد حقول نموذج تسعير المسار.
    ترجع (route_from, route_to, trip_route, vehicle_type_id, price, notes, error)
    — v2.88: نوع السيارة صار مطالباً (السعر لكل نوع على حدة)."""
    route_from = (request.form.get("route_from") or "").strip()
    route_to = (request.form.get("route_to") or "").strip()
    trip_route = request.form.get("trip_route") or ""
    vehicle_type_id = (request.form.get("vehicle_type_id") or "").strip() or None
    notes = (request.form.get("notes") or "").strip() or None
    try:
        price = float(request.form.get("price") or 0)
    except ValueError:
        price = 0
    if not route_from or not route_to or trip_route not in ROUTE_TRIP_ROUTE_LABELS:
        return None, None, None, None, 0, None, "يجب ادخال نقطة الانطلاق والوجهة ونوع الرحلة"
    if not vehicle_type_id:
        return None, None, None, None, 0, None, "يجب ادخال نوع السيارة"
    if price <= 0:
        return None, None, None, None, 0, None, "يجب ادخال سعر صحيح اكبر من صفر"
    return route_from, route_to, trip_route, vehicle_type_id, price, notes, None


@marketing_bp.route("/route-pricing")
@login_required
def route_pricing():
    with get_web_session() as session:
        from src.core.models.marketing_models import RouteTripPrice
        from src.core.models.base_models import VehicleType
        prices = session.query(RouteTripPrice).order_by(
            RouteTripPrice.route_from.asc(), RouteTripPrice.route_to.asc()
        ).all()
        vehicle_types = session.query(VehicleType).filter(
            VehicleType.is_active == True
        ).order_by(VehicleType.name_ar).all()
        return render_template(
            "marketing/route_pricing.html",
            page_title="تسعير الرحلات بالمسار",
            prices=prices,
            trip_route_labels=ROUTE_TRIP_ROUTE_LABELS,
            locations=_route_pricing_locations(session),
            vehicle_types=vehicle_types,
        )


@marketing_bp.route("/route-pricing/add", methods=["POST"])
@login_required
def route_pricing_add():
    route_from, route_to, trip_route, vehicle_type_id, price, notes, error = _read_route_pricing_form()
    if error:
        flash(error, "danger")
        return redirect(url_for("marketing.route_pricing"))
    with get_web_session() as session:
        from src.core.models.marketing_models import RouteTripPrice
        # v2.88: مفتاح التفرّد = (من، الى، نوع الرحلة، نوع السيارة)
        existing = session.query(RouteTripPrice).filter(
            RouteTripPrice.route_from == route_from,
            RouteTripPrice.route_to == route_to,
            RouteTripPrice.trip_route == trip_route,
            RouteTripPrice.vehicle_type_id == vehicle_type_id,
        ).first()
        if existing:
            existing.price = price
            existing.notes = notes
            existing.vehicle_type_id = vehicle_type_id
            session.commit()
            flash("تم تحديث تسعير هذا المسار (موجود مسبقاً بنفس البيانات)", "success")
        else:
            session.add(RouteTripPrice(
                route_from=route_from,
                route_to=route_to,
                trip_route=trip_route,
                vehicle_type_id=vehicle_type_id,
                price=price,
                notes=notes,
            ))
            session.commit()
            flash("تم اضافة تسعير المسار بنجاح", "success")
        return redirect(url_for("marketing.route_pricing"))


@marketing_bp.route("/route-pricing/<price_id>/edit", methods=["POST"])
@login_required
def route_pricing_edit(price_id):
    route_from, route_to, trip_route, vehicle_type_id, price, notes, error = _read_route_pricing_form()
    if error:
        flash(error, "danger")
        return redirect(url_for("marketing.route_pricing"))
    with get_web_session() as session:
        from src.core.models.marketing_models import RouteTripPrice
        row = session.query(RouteTripPrice).get(price_id)
        if not row:
            flash("تسعير المسار غير موجود", "danger")
            return redirect(url_for("marketing.route_pricing"))
        dupe = session.query(RouteTripPrice).filter(
            RouteTripPrice.id != price_id,
            RouteTripPrice.route_from == route_from,
            RouteTripPrice.route_to == route_to,
            RouteTripPrice.trip_route == trip_route,
            RouteTripPrice.vehicle_type_id == vehicle_type_id,
        ).first()
        if dupe:
            flash("مسار بنفس (من <- الى) ونوع الرحلة ونوع السيارة موجود مسبقاً - عدّل السعر الحالي بدلاً من التكرار", "danger")
            return redirect(url_for("marketing.route_pricing"))
        row.route_from = route_from
        row.route_to = route_to
        row.trip_route = trip_route
        row.vehicle_type_id = vehicle_type_id
        row.price = price
        row.notes = notes
        session.commit()
        flash("تم تحديث تسعير المسار بنجاح", "success")
        return redirect(url_for("marketing.route_pricing"))


@marketing_bp.route("/route-pricing/<price_id>/delete", methods=["POST"])
@login_required
def route_pricing_delete(price_id):
    with get_web_session() as session:
        from src.core.models.marketing_models import RouteTripPrice
        row = session.query(RouteTripPrice).get(price_id)
        if row:
            session.delete(row)
            session.commit()
            flash("تم حذف تسعير المسار بنجاح", "success")
        return redirect(url_for("marketing.route_pricing"))


@marketing_bp.route("/api/route-trip-price")
@login_required
def api_route_trip_price():
    """جلب سعر المسار الثابت (يستخدمه نموذج امر التشغيل في وضع تسعير من المسار)."""
    route_from = (request.args.get("from") or "").strip()
    route_to = (request.args.get("to") or "").strip()
    trip_route = request.args.get("trip_route") or ""
    vehicle_type_id = (request.args.get("vehicle_type_id") or "").strip() or None
    with get_web_session() as session:
        from src.core.models.marketing_models import RouteTripPrice
        if not route_from or not route_to or trip_route not in ROUTE_TRIP_ROUTE_LABELS:
            return jsonify({"success": False, "price": 0, "count": 0})
        base = and_(
            RouteTripPrice.route_from == route_from,
            RouteTripPrice.route_to == route_to,
            RouteTripPrice.trip_route == trip_route,
        )
        # v2.88: عدد اسعار هذا المسار (لكل أنواع السيارات) لعرض حالة الصندوق
        count = session.query(RouteTripPrice).filter(base).count()
        row = None
        if vehicle_type_id:
            # مطابقة دقيقة لنوع السيارة المطلوب
            row = session.query(RouteTripPrice).filter(
                base, RouteTripPrice.vehicle_type_id == vehicle_type_id
            ).first()
        if row is None:
            # رجوع للصف العام (بلا نوع — بيانات قديمة/سعر شامل)
            row = session.query(RouteTripPrice).filter(
                base, RouteTripPrice.vehicle_type_id.is_(None)
            ).first()
        if row:
            return jsonify({
                "success": True,
                "price": row.price,
                "id": row.id,
                "count": count,
                "exact": bool(vehicle_type_id and row.vehicle_type_id == vehicle_type_id),
            })
        return jsonify({"success": False, "price": 0, "count": count})

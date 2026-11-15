from flask import Blueprint, redirect, url_for
from flask_login import login_required

customers_bp = Blueprint("customers", __name__, url_prefix="/customers")


@customers_bp.route("/")
@login_required
def customers_list():
    # العملاء الموحدون لأوامر التشغيل والعقود موجودون في marketing_clients.
    return redirect(url_for("marketing.clients_list"))


@customers_bp.route("/add", methods=["GET", "POST"])
@login_required
def customers_add():
    return redirect(url_for("marketing.client_add"))


@customers_bp.route("/<id>")
@login_required
def customers_detail(id):
    return redirect(url_for("marketing.client_edit", client_id=id))


@customers_bp.route("/<id>/edit", methods=["GET", "POST"])
@login_required
def customers_edit(id):
    return redirect(url_for("marketing.client_edit", client_id=id))


@customers_bp.route("/<id>/delete", methods=["POST"])
@login_required
def customers_delete(id):
    return redirect(url_for("marketing.clients_list"))

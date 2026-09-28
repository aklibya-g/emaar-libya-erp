"""معرض التصاميم المستقبلية: عرض ثلاثة اتجاهات لاختيار ثيم جديد للمنظومة."""
from __future__ import annotations

from flask import Blueprint, render_template

design_lab_bp = Blueprint("design_lab", __name__)


@design_lab_bp.route("/design-lab")
def design_lab():
    return render_template("design_lab.html")

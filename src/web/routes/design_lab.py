"""معرض التصاميم: عرض أربعة اتجاهات هادئة لاختيار ثيم جديد للمنظوم."""
from __future__ import annotations

from flask import Blueprint, render_template

design_lab_bp = Blueprint("design_lab", __name__)


@design_lab_bp.route("/design-lab")
def design_lab():
    return render_template("design_lab.html")

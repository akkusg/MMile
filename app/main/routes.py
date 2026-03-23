from flask import Blueprint, render_template

from app.extensions import get_db

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def dashboard():
    db = get_db()
    facility_count = db.facilities.count_documents({"isActive": True})
    lane_count = db.lanes.count_documents({"isActive": True})
    return render_template(
        "dashboard/index.html",
        facility_count=facility_count,
        lane_count=lane_count,
    )

from flask import Blueprint, redirect, render_template, url_for

from app.extensions import get_db
from app.control_tower import services as control_tower_svc
from app.main import services as main_svc

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def dashboard():
    db = get_db()
    facility_count = db.facilities.count_documents({"isActive": True})
    lane_count = db.lanes.count_documents({"isActive": True})
    map_payload = main_svc.build_network_map_payload()
    control_tower_preview = control_tower_svc.build_dashboard_preview(limit=5)
    return render_template(
        "dashboard/index.html",
        facility_count=facility_count,
        lane_count=lane_count,
        map_payload=map_payload,
        control_tower_preview=control_tower_preview,
    )


@main_bp.route("/network-map")
def network_map():
    return redirect(url_for("main.dashboard") + "#network-map-overview")

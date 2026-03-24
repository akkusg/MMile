from flask import Blueprint, redirect, render_template, url_for

from app.extensions import get_db
from app.main import services as main_svc

main_bp = Blueprint("main", __name__)


@main_bp.route("/")
def dashboard():
    db = get_db()
    facility_count = db.facilities.count_documents({"isActive": True})
    lane_count = db.lanes.count_documents({"isActive": True})
    map_payload = main_svc.build_network_map_payload()
    return render_template(
        "dashboard/index.html",
        facility_count=facility_count,
        lane_count=lane_count,
        map_payload=map_payload,
    )


@main_bp.route("/network-map")
def network_map():
    return redirect(url_for("main.dashboard") + "#network-map-overview")

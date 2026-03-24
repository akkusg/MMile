from flask import Blueprint, render_template, request

from app.extensions import get_db
from app.main import services as main_svc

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


@main_bp.route("/network-map")
def network_map():
    payload = main_svc.build_network_map_payload()
    return render_template(
        "dashboard/network_map.html",
        map_payload=payload,
        active_facility_filter=request.args.get("facilityType", "").strip(),
        active_lane_filter=request.args.get("laneType", "").strip(),
        default_view_mode=request.args.get("viewMode", "network").strip() or "network",
    )

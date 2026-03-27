from datetime import datetime

from flask import Blueprint, render_template, request, flash, redirect, url_for

from app.monitoring import services as mon_svc
from app.dispatch import services as dispatch_svc
from app.common.validators import ValidationError
from app.common.enums import TripState, LiveExecutionStatus, TripPositionSourceType

monitoring_bp = Blueprint("monitoring", __name__, template_folder="templates")


@monitoring_bp.route("/")
def index():
    filters = {
        "originFacilityId": request.args.get("originFacilityId", "").strip(),
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
        "status": request.args.get("status", "").strip(),
        "liveExecutionStatus": request.args.get("liveExecutionStatus", "").strip(),
    }
    sort_by = request.args.get("sortBy", "plannedDepartureAt").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    trips = mon_svc.list_trips_for_monitoring(
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        status=filters["status"] or None,
        live_execution_status=filters["liveExecutionStatus"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    map_payload = mon_svc.build_live_trip_map_payload(trips)

    all_trips = dispatch_svc.list_trips()
    origin_options = {}
    destination_options = {}
    at_risk_count = 0
    no_position_count = 0
    for t in all_trips:
        if t.get("_originFacility"):
            f = t["_originFacility"]
            origin_options[str(f["_id"])] = f
        if t.get("_destinationFacility"):
            f = t["_destinationFacility"]
            destination_options[str(f["_id"])] = f
        if t.get("liveExecutionStatus") in mon_svc.AT_RISK_LIVE_STATUSES:
            at_risk_count += 1

    for t in trips:
        if not t.get("_latestPosition"):
            no_position_count += 1

    summary = {
        "total_monitored_trips": len(trips),
        "at_risk_trips": at_risk_count,
        "no_position_yet": no_position_count,
    }

    return render_template(
        "monitoring/index.html",
        trips=trips,
        map_payload=map_payload,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        summary=summary,
        origin_options=sorted(origin_options.values(), key=lambda x: x.get("facilityCode", "")),
        destination_options=sorted(destination_options.values(), key=lambda x: x.get("facilityCode", "")),
        trip_statuses=[x.value for x in TripState],
        live_statuses=[x.value for x in LiveExecutionStatus],
    )


@monitoring_bp.route("/at-risk")
def at_risk_trips():
    trips = mon_svc.list_at_risk_trips()
    return render_template("monitoring/at_risk.html", trips=trips)


@monitoring_bp.route("/trips/<trip_id>")
def trip_detail(trip_id):
    detail = mon_svc.get_trip_monitoring_detail(trip_id)
    if detail is None:
        flash("Trip not found.", "warning")
        return redirect(url_for("monitoring.index"))

    form_data = {
        "recordedAt": datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "sourceType": TripPositionSourceType.MANUAL.value,
    }
    map_payload = mon_svc.build_trip_detail_map_payload(detail["trip"], detail["latest_position"])
    return render_template(
        "monitoring/trip_detail.html",
        trip=detail["trip"],
        latest_position=detail["latest_position"],
        positions=detail["positions"],
        map_payload=map_payload,
        form_data=form_data,
        source_types=[x.value for x in TripPositionSourceType],
    )


@monitoring_bp.route("/trips/<trip_id>/positions/new", methods=["POST"])
def trip_position_new(trip_id):
    data = request.form.to_dict()
    data["tripId"] = trip_id
    try:
        mon_svc.create_trip_position(data)
        flash("Trip position recorded.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("monitoring.trip_detail", trip_id=trip_id))

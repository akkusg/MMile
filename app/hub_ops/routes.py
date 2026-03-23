from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.common.enums import (
    LiveExecutionStatus,
    ReconciliationDiscrepancyType,
    ReconciliationStatus,
    TripState,
)
from app.common.validators import ValidationError
from app.dispatch import services as dispatch_svc
from app.hub_ops import services as hub_ops_svc

hub_ops_bp = Blueprint("hub_ops", __name__, template_folder="templates")


@hub_ops_bp.route("/")
def index():
    return redirect(url_for("hub_ops.inbound_board"))


@hub_ops_bp.route("/inbound")
def inbound_board():
    filters = {
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
        "status": request.args.get("status", "").strip(),
        "liveExecutionStatus": request.args.get("liveExecutionStatus", "").strip(),
    }
    sort_by = request.args.get("sortBy", "plannedArrivalAt").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    trips = hub_ops_svc.list_inbound_trips(
        destination_facility_id=filters["destinationFacilityId"] or None,
        status=filters["status"] or None,
        live_execution_status=filters["liveExecutionStatus"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    summary = hub_ops_svc.get_inbound_summary()

    destination_options = {}
    for trip in dispatch_svc.list_trips():
        facility = trip.get("_destinationFacility")
        if facility:
            destination_options[str(facility["_id"])] = facility

    return render_template(
        "hub_ops/inbound_board.html",
        trips=trips,
        summary=summary,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        destination_options=sorted(destination_options.values(), key=lambda item: item.get("facilityCode", "")),
        trip_statuses=[
            TripState.IN_TRANSIT.value,
            TripState.ARRIVED.value,
            TripState.AWAITING_DOCK.value,
            TripState.UNLOADING.value,
        ],
        live_statuses=[value.value for value in LiveExecutionStatus],
        at_risk_live_statuses=hub_ops_svc.AT_RISK_LIVE_STATUSES,
    )


@hub_ops_bp.route("/trips/<trip_id>")
def trip_detail(trip_id):
    detail = hub_ops_svc.get_receiving_detail(trip_id)
    if detail is None:
        flash("Trip not found.", "warning")
        return redirect(url_for("hub_ops.inbound_board"))

    trip = detail["trip"]
    reconciliation = detail["reconciliation"]
    form_data = {
        "reconciliationStatus": ReconciliationStatus.NOT_STARTED.value,
        "expectedLoadUnits": trip.get("plannedLoadUnits") if trip.get("plannedLoadUnits") is not None else "",
        "actualLoadUnits": "",
        "expectedParcelCount": trip.get("plannedParcelCount") if trip.get("plannedParcelCount") is not None else "",
        "actualParcelCount": "",
        "discrepancyType": "",
        "notes": "",
    }
    if reconciliation:
        form_data.update(
            {
                "reconciliationStatus": reconciliation.get("reconciliationStatus") or ReconciliationStatus.NOT_STARTED.value,
                "expectedLoadUnits": reconciliation.get("expectedLoadUnits") if reconciliation.get("expectedLoadUnits") is not None else "",
                "actualLoadUnits": reconciliation.get("actualLoadUnits") if reconciliation.get("actualLoadUnits") is not None else "",
                "expectedParcelCount": reconciliation.get("expectedParcelCount") if reconciliation.get("expectedParcelCount") is not None else "",
                "actualParcelCount": reconciliation.get("actualParcelCount") if reconciliation.get("actualParcelCount") is not None else "",
                "discrepancyType": reconciliation.get("discrepancyType") or "",
                "notes": reconciliation.get("notes") or "",
            }
        )

    return render_template(
        "hub_ops/trip_detail.html",
        trip=trip,
        reconciliation=reconciliation,
        form_data=form_data,
        allowed_actions=detail["allowed_actions"],
        reconciliation_statuses=[value.value for value in ReconciliationStatus],
        discrepancy_types=[value.value for value in ReconciliationDiscrepancyType],
        now_local=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        at_risk_live_statuses=hub_ops_svc.AT_RISK_LIVE_STATUSES,
    )


@hub_ops_bp.route("/trips/<trip_id>/transition", methods=["POST"])
def trip_transition(trip_id):
    target_status = request.form.get("targetStatus", "")
    try:
        hub_ops_svc.transition_trip_receiving(trip_id, target_status)
        flash(f"Trip moved to {target_status}.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("hub_ops.trip_detail", trip_id=trip_id))


@hub_ops_bp.route("/trips/<trip_id>/reconciliation", methods=["POST"])
def reconciliation_save(trip_id):
    try:
        hub_ops_svc.upsert_trip_reconciliation(trip_id, request.form.to_dict())
        flash("Trip reconciliation saved.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("hub_ops.trip_detail", trip_id=trip_id))

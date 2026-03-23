from flask import Blueprint, render_template, redirect, url_for, flash, request

from app.dispatch import services as dispatch_svc
from app.hub_ops import services as hub_ops_svc
from app.planning import cycle_services as cycle_svc
from app.common.validators import ValidationError
from app.common.enums import TripState, LiveExecutionStatus

dispatch_bp = Blueprint("dispatch", __name__, template_folder="templates")


@dispatch_bp.route("/")
def index():
    return redirect(url_for("dispatch.trip_board"))


@dispatch_bp.route("/board")
def trip_board():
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

    all_trips = dispatch_svc.list_trips()
    trips = dispatch_svc.list_trips_for_board(
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        status=filters["status"] or None,
        live_execution_status=filters["liveExecutionStatus"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    for t in trips:
        t["_allowedNext"] = dispatch_svc.get_allowed_next_statuses(t.get("status", ""))
        live = t.get("liveExecutionStatus")
        status = t.get("status")
        missing_assignment = (
            status not in ("PLANNED", "ASSIGNED", "CANCELLED", "COMPLETED")
            and (not t.get("assignedVehicleCode") or not t.get("driverName"))
        )
        t["_needsAttention"] = (
            status in ("EXCEPTION", "CANCELLED")
            or live in ("AT_RISK", "SEVERELY_DELAYED", "OFF_ROUTE", "STOPPED_UNEXPECTEDLY")
            or missing_assignment
        )
        t["_missingAssignment"] = missing_assignment

    summary = {
        "total": len(trips),
        "planned_assigned_loading": 0,
        "dispatched_in_transit": 0,
        "arrived_unloading_completed": 0,
        "exception_cancelled": 0,
        "attention_required": 0,
    }
    for t in trips:
        st = t.get("status")
        if st in ("PLANNED", "ASSIGNED", "LOADING"):
            summary["planned_assigned_loading"] += 1
        if st in ("DISPATCHED", "IN_TRANSIT"):
            summary["dispatched_in_transit"] += 1
        if st in ("ARRIVED", "AWAITING_DOCK", "UNLOADING", "COMPLETED"):
            summary["arrived_unloading_completed"] += 1
        if st in ("EXCEPTION", "CANCELLED"):
            summary["exception_cancelled"] += 1
        if t.get("_needsAttention"):
            summary["attention_required"] += 1

    origin_options = {}
    destination_options = {}
    for t in all_trips:
        if t.get("_originFacility"):
            f = t["_originFacility"]
            origin_options[str(f["_id"])] = f
        if t.get("_destinationFacility"):
            f = t["_destinationFacility"]
            destination_options[str(f["_id"])] = f

    return render_template(
        "dispatch/trips/board.html",
        trips=trips,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        summary=summary,
        origin_options=sorted(origin_options.values(), key=lambda x: x.get("facilityCode", "")),
        destination_options=sorted(destination_options.values(), key=lambda x: x.get("facilityCode", "")),
        trip_statuses=[s.value for s in TripState],
        live_statuses=[s.value for s in LiveExecutionStatus],
    )


@dispatch_bp.route("/trips/")
def trip_list():
    trips = dispatch_svc.list_trips()
    return render_template("dispatch/trips/list.html", trips=trips)


@dispatch_bp.route("/trips/new/from-trip-plan/<trip_plan_id>", methods=["GET", "POST"])
def trip_new_from_trip_plan(trip_plan_id):
    cycle = None
    try:
        plan, form_data = dispatch_svc.build_prefill_from_trip_plan(trip_plan_id)
        if plan.get("_cycle"):
            cycle = plan["_cycle"]
        elif plan.get("planningCycleId"):
            cycle = cycle_svc.get_cycle(str(plan["planningCycleId"]))
    except ValidationError as e:
        existing_trip = dispatch_svc.get_trip_by_trip_plan_id(trip_plan_id)
        if existing_trip:
            flash("Trip already exists for this trip plan.", "info")
            return redirect(url_for("dispatch.trip_detail", trip_id=existing_trip["_id"]))
        flash(str(e), "warning")
        return redirect(url_for("planning.cycle_list"))

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["tripPlanId"] = trip_plan_id
        try:
            trip_id = dispatch_svc.create_trip_from_trip_plan(form_data)
            flash("Trip created from trip plan.", "success")
            return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "dispatch/trips/form.html",
        plan=plan,
        cycle=cycle,
        form_data=form_data,
        action_url=url_for("dispatch.trip_new_from_trip_plan", trip_plan_id=trip_plan_id),
    )


@dispatch_bp.route("/trips/<trip_id>")
def trip_detail(trip_id):
    trip = dispatch_svc.get_trip(trip_id)
    if trip is None:
        flash("Trip not found.", "warning")
        return redirect(url_for("dispatch.trip_list"))

    cycle = None
    if trip.get("_tripPlan") and trip["_tripPlan"].get("planningCycleId"):
        cycle = cycle_svc.get_cycle(str(trip["_tripPlan"]["planningCycleId"]))

    allowed_next_statuses = dispatch_svc.get_allowed_next_statuses(trip.get("status", ""))
    transition_history = dispatch_svc.get_trip_transition_history(trip_id)
    live_status_values = [s.value for s in LiveExecutionStatus]
    reconciliation = hub_ops_svc.get_trip_reconciliation(trip_id)

    return render_template(
        "dispatch/trips/detail.html",
        trip=trip,
        cycle=cycle,
        allowed_next_statuses=allowed_next_statuses,
        transition_history=transition_history,
        live_status_values=live_status_values,
        reconciliation=reconciliation,
    )


@dispatch_bp.route("/trips/<trip_id>/transition", methods=["POST"])
def trip_transition(trip_id):
    target_status = request.form.get("targetStatus", "")
    reason = request.form.get("reason", "")
    try:
        dispatch_svc.transition_trip_status(trip_id, target_status=target_status, reason=reason)
        flash(f"Trip moved to {target_status}.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/<trip_id>/live-status", methods=["POST"])
def trip_update_live_status(trip_id):
    live_status = request.form.get("liveExecutionStatus", "")
    try:
        dispatch_svc.update_live_execution_status(trip_id, live_status=live_status)
        flash("Live execution status updated.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))

from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.recovery_actions import services as recovery_svc
from app.dispatch import services as dispatch_svc
from app.network import services as network_svc
from app.network import lane_services as lane_svc
from app.exceptions import services as exc_svc
from app.hub_ops import services as hub_ops_svc
from app.planning import cycle_services as cycle_svc
from app.planning import trip_plan_services as trip_plan_svc
from app.vehicles import services as vehicle_svc
from app.common.validators import ValidationError


recovery_actions_bp = Blueprint("recovery_actions", __name__, template_folder="templates")


@recovery_actions_bp.route("/")
def index():
    status = (request.args.get("status") or "").strip().upper()
    action_type = (request.args.get("actionType") or "").strip().upper()
    priority = (request.args.get("priority") or "").strip().upper()
    outcome_status = (request.args.get("outcomeStatus") or "").strip().upper()
    outcome_quality = (request.args.get("outcomeQuality") or "").strip().upper()
    follow_up_only = (request.args.get("followUpOnly") or "") in {"1", "true", "on", "yes"}
    open_only = (request.args.get("openOnly") or "") in {"1", "true", "on", "yes"}
    sort_by = (request.args.get("sortBy") or "createdAt").strip()
    sort_dir = (request.args.get("sortDir") or "desc").strip().lower()

    actions = recovery_svc.list_recovery_actions(
        status=status or None,
        action_type=action_type or None,
        priority=priority or None,
        open_only=open_only,
        outcome_status=outcome_status or None,
        outcome_quality=outcome_quality or None,
        follow_up_only=follow_up_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    summary = recovery_svc.get_recovery_summary()

    return render_template(
        "recovery_actions/list.html",
        actions=actions,
        summary=summary,
        filters={
            "status": status,
            "actionType": action_type,
            "priority": priority,
            "outcomeStatus": outcome_status,
            "outcomeQuality": outcome_quality,
            "followUpOnly": follow_up_only,
            "openOnly": open_only,
        },
        sort_by=sort_by,
        sort_dir=sort_dir,
        statuses=recovery_svc.STATUSES,
        action_types=recovery_svc.ACTION_TYPES,
        priorities=recovery_svc.PRIORITIES,
        outcome_statuses=recovery_svc.OUTCOME_STATUSES,
        outcome_qualities=recovery_svc.OUTCOME_QUALITIES,
    )


@recovery_actions_bp.route("/new", methods=["GET", "POST"])
def new_action():
    form_data = recovery_svc.build_form_prefill(request.args.to_dict())

    if request.method == "POST":
        form_data = recovery_svc.build_form_prefill(request.form.to_dict())
        try:
            action_id = recovery_svc.create_recovery_action(request.form.to_dict())
            flash("Recovery action created.", "success")
            return redirect(url_for("recovery_actions.detail", action_id=action_id))
        except ValidationError as exc:
            flash(str(exc), "danger")

    trip = dispatch_svc.get_trip(form_data.get("tripId")) if form_data.get("tripId") else None
    facility = network_svc.get_facility(form_data.get("facilityId")) if form_data.get("facilityId") else None
    lane = lane_svc.get_lane(form_data.get("laneId")) if form_data.get("laneId") else None
    exception_case = exc_svc.get_exception_case(form_data.get("exceptionCaseId")) if form_data.get("exceptionCaseId") else None
    cycle = cycle_svc.get_cycle(form_data.get("planningCycleId")) if form_data.get("planningCycleId") else None
    trip_plan = trip_plan_svc.get_trip_plan(form_data.get("tripPlanId")) if form_data.get("tripPlanId") else None

    gates = []
    if trip and trip.get("originFacilityId"):
        gates = hub_ops_svc.list_gates(str(trip.get("originFacilityId")), show_inactive=False)
        gates = [g for g in gates if g.get("gateType") in {"OUTBOUND", "MIXED"}]

    reservable_vehicles = vehicle_svc.list_vehicles(status="AVAILABLE", is_active=True, sort_by="vehicleCode", sort_dir="asc")

    return render_template(
        "recovery_actions/form.html",
        action=None,
        form_data=form_data,
        action_url=url_for("recovery_actions.new_action"),
        statuses=recovery_svc.STATUSES,
        action_types=recovery_svc.ACTION_TYPES,
        priorities=recovery_svc.PRIORITIES,
        trip=trip,
        facility=facility,
        lane=lane,
        exception_case=exception_case,
        cycle=cycle,
        trip_plan=trip_plan,
        gates=gates,
        reservable_vehicles=reservable_vehicles,
    )


@recovery_actions_bp.route("/<action_id>")
def detail(action_id):
    action = recovery_svc.get_recovery_action(action_id)
    if action is None:
        flash("Recovery action not found.", "warning")
        return redirect(url_for("recovery_actions.index"))

    allowed_statuses = sorted(recovery_svc.STATUS_TRANSITIONS.get(action.get("status"), set()))

    gates = []
    trip = action.get("_trip")
    if trip and trip.get("_id"):
        trip_full = dispatch_svc.get_trip(str(trip["_id"]))
        if trip_full and trip_full.get("originFacilityId"):
            gates = hub_ops_svc.list_gates(str(trip_full.get("originFacilityId")), show_inactive=False)
            gates = [g for g in gates if g.get("gateType") in {"OUTBOUND", "MIXED"}]

    reservable_vehicles = vehicle_svc.list_vehicles(status="AVAILABLE", is_active=True, sort_by="vehicleCode", sort_dir="asc")
    effectiveness = recovery_svc.get_recovery_effectiveness_snapshot(limit_patterns=6)

    return render_template(
        "recovery_actions/detail.html",
        action=action,
        allowed_statuses=allowed_statuses,
        statuses=recovery_svc.STATUSES,
        action_types=recovery_svc.ACTION_TYPES,
        priorities=recovery_svc.PRIORITIES,
        outcome_statuses=recovery_svc.OUTCOME_STATUSES,
        outcome_qualities=recovery_svc.OUTCOME_QUALITIES,
        effectiveness=effectiveness,
        gates=gates,
        reservable_vehicles=reservable_vehicles,
    )


@recovery_actions_bp.route("/<action_id>/status", methods=["POST"])
def update_status(action_id):
    target_status = request.form.get("targetStatus", "")
    note = request.form.get("note", "")
    try:
        recovery_svc.transition_recovery_action_status(action_id, target_status=target_status, note=note)
        flash("Recovery action status updated.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("recovery_actions.detail", action_id=action_id))


@recovery_actions_bp.route("/<action_id>/execute", methods=["POST"])
def execute(action_id):
    execution_notes = request.form.get("executionNotes", "")
    target_vehicle_id = (request.form.get("targetVehicleId") or "").strip()
    target_gate_id = (request.form.get("targetGateId") or "").strip()

    try:
        result = recovery_svc.execute_recovery_action(
            action_id,
            execution_notes=execution_notes,
            override_vehicle_id=target_vehicle_id or None,
            override_gate_id=target_gate_id or None,
        )
        flash(f"Execution completed: {result['executionType']}.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")

    return redirect(url_for("recovery_actions.detail", action_id=action_id))


@recovery_actions_bp.route("/<action_id>/outcome", methods=["POST"])
def update_outcome(action_id):
    try:
        recovery_svc.upsert_recovery_outcome(action_id, request.form.to_dict())
        flash("Recovery outcome recorded.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("recovery_actions.detail", action_id=action_id))


@recovery_actions_bp.route("/<action_id>/reopen", methods=["POST"])
def reopen_follow_up(action_id):
    reason = request.form.get("reason", "")
    try:
        recovery_svc.reopen_recovery_action_for_follow_up(action_id, reason=reason)
        flash("Recovery action reopened for follow-up.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("recovery_actions.detail", action_id=action_id))

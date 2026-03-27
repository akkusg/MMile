from flask import Blueprint, render_template, redirect, url_for, flash, request

from app.dispatch import services as dispatch_svc
from app.hub_ops import services as hub_ops_svc
from app.planning import cycle_services as cycle_svc
from app.network import services as facility_svc
from app.common.validators import ValidationError
from app.common.enums import (
    GroupLabelStatus,
    LiveExecutionStatus,
    LoadUnitHandlingMode,
    LoadUnitItemType,
    LoadUnitStatus,
    LoadUnitType,
    TripState,
)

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
        "vehicleCommitment": request.args.get("vehicleCommitment", "").strip().upper(),
        "opsHandoffStatus": request.args.get("opsHandoffStatus", "").strip().upper(),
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

    if filters["vehicleCommitment"]:
        trips = [
            trip for trip in trips
            if str(trip.get("_vehicleCommitmentState") or "") == filters["vehicleCommitment"]
        ]
    if filters["opsHandoffStatus"]:
        trips = [
            trip for trip in trips
            if str(trip.get("opsHandoffStatus") or "NOT_READY") == filters["opsHandoffStatus"]
        ]

    hub_ops_svc.attach_trip_execution_checks(trips)

    for t in trips:
        t["_allowedNext"] = dispatch_svc.get_allowed_next_statuses(t.get("status", ""))
        live = t.get("liveExecutionStatus")
        status = t.get("status")
        missing_assignment = (
            status not in ("PLANNED", "ASSIGNED", "CANCELLED", "COMPLETED")
            and (not t.get("assignedVehicleCode") or not t.get("driverName"))
        )
        execution_check = t.get("_executionCheck") or {}
        readiness_reasons = execution_check.get("_readinessReasons") or []
        readiness_block = execution_check.get("readinessStatus") in ("BLOCKED", "NOT_READY")
        t["_needsAttention"] = (
            status in ("EXCEPTION", "CANCELLED")
            or live in ("AT_RISK", "SEVERELY_DELAYED", "OFF_ROUTE", "STOPPED_UNEXPECTEDLY")
            or missing_assignment
            or (status == TripState.READY_TO_DISPATCH.value and execution_check.get("readinessStatus") != "READY_FOR_DISPATCH")
            or readiness_block
        )
        t["_missingAssignment"] = missing_assignment
        t["_readinessReasons"] = readiness_reasons

    summary = {
        "total": len(trips),
        "planned_assigned_loading": 0,
        "dispatched_in_transit": 0,
        "arrived_unloading_completed": 0,
        "exception_cancelled": 0,
        "attention_required": 0,
        "ready_for_dispatch": 0,
        "blocked_readiness": 0,
        "reserved_vehicle": 0,
        "confirmed_vehicle": 0,
        "vehicle_conflict": 0,
        "ops_handoff_ready": 0,
        "ops_handed_over": 0,
    }
    for t in trips:
        st = t.get("status")
        readiness_status = (t.get("_executionCheck") or {}).get("readinessStatus")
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
        if readiness_status == "READY_FOR_DISPATCH":
            summary["ready_for_dispatch"] += 1
        if readiness_status == "BLOCKED":
            summary["blocked_readiness"] += 1
        commitment = t.get("_vehicleCommitmentState")
        if commitment == "RESERVED":
            summary["reserved_vehicle"] += 1
        elif commitment == "CONFIRMED":
            summary["confirmed_vehicle"] += 1
        elif commitment == "CONFLICT":
            summary["vehicle_conflict"] += 1
        handoff = str(t.get("opsHandoffStatus") or "NOT_READY")
        if handoff == "READY_FOR_OPS":
            summary["ops_handoff_ready"] += 1
        elif handoff == "HANDED_OVER":
            summary["ops_handed_over"] += 1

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
        vehicle_commitment_values=["NO_VEHICLE", "SUGGESTED", "RESERVED", "CONFIRMED", "CONFLICT"],
        ops_handoff_values=["NOT_READY", "READY_FOR_OPS", "HANDED_OVER"],
    )


@dispatch_bp.route("/trips/")
def trip_list():
    filters = {
        "vehicleCommitment": request.args.get("vehicleCommitment", "").strip().upper(),
        "opsHandoffStatus": request.args.get("opsHandoffStatus", "").strip().upper(),
    }
    trips = dispatch_svc.list_trips()
    if filters["vehicleCommitment"]:
        trips = [
            trip for trip in trips
            if str(trip.get("_vehicleCommitmentState") or "") == filters["vehicleCommitment"]
        ]
    if filters["opsHandoffStatus"]:
        trips = [
            trip for trip in trips
            if str(trip.get("opsHandoffStatus") or "NOT_READY") == filters["opsHandoffStatus"]
        ]

    return render_template(
        "dispatch/trips/list.html",
        trips=trips,
        filters=filters,
        vehicle_commitment_values=["NO_VEHICLE", "SUGGESTED", "RESERVED", "CONFIRMED", "CONFLICT"],
        ops_handoff_values=["NOT_READY", "READY_FOR_OPS", "HANDED_OVER"],
    )


@dispatch_bp.route("/load-units")
def load_unit_list():
    filters = {
        "loadUnitType": request.args.get("loadUnitType", "").strip(),
        "currentStatus": request.args.get("currentStatus", "").strip(),
        "handlingMode": request.args.get("handlingMode", "").strip(),
        "originFacilityId": request.args.get("originFacilityId", "").strip(),
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
        "assignment": request.args.get("assignment", "").strip().upper(),
    }
    sort_by = request.args.get("sortBy", "createdAt").strip()
    sort_dir = request.args.get("sortDir", "desc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    load_units = dispatch_svc.list_load_units(
        load_unit_type=filters["loadUnitType"] or None,
        current_status=filters["currentStatus"] or None,
        handling_mode=filters["handlingMode"] or None,
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        assignment_filter=filters["assignment"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    summary = {
        "total": len(load_units),
        "assigned": sum(1 for item in load_units if item.get("tripId")),
        "grouped": sum(1 for item in load_units if item.get("handlingMode") == "GROUPED"),
        "nested": sum(1 for item in load_units if item.get("handlingMode") == "NESTED_GROUP"),
        "damaged_missing": sum(
            1 for item in load_units if item.get("currentStatus") in ("DAMAGED", "MISSING", "EXCEPTION_HOLD")
        ),
    }

    return render_template(
        "dispatch/load_units/list.html",
        load_units=load_units,
        facilities=facility_svc.list_facilities(show_inactive=True),
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        summary=summary,
        load_unit_types=[value.value for value in LoadUnitType],
        load_unit_statuses=[value.value for value in LoadUnitStatus],
        handling_modes=[value.value for value in LoadUnitHandlingMode],
    )


@dispatch_bp.route("/load-units/new", methods=["GET", "POST"])
def load_unit_new():
    prefill_trip_id = request.args.get("tripId", "").strip()
    prefill_trip = dispatch_svc.get_trip(prefill_trip_id) if prefill_trip_id else None
    prefill_parent_id = request.args.get("parentLoadUnitId", "").strip()
    prefill_parent = dispatch_svc.get_load_unit(prefill_parent_id) if prefill_parent_id else None

    form_data = {
        "loadUnitCode": "",
        "loadUnitType": LoadUnitType.BAG.value,
        "handlingMode": LoadUnitHandlingMode.LOOSE.value,
        "currentStatus": LoadUnitStatus.CREATED.value,
        "groupBarcode": "",
        "groupQrCode": "",
        "groupLabelStatus": GroupLabelStatus.NOT_REQUIRED.value,
        "groupLabelPrintedAt": "",
        "parentLoadUnitId": str(prefill_parent.get("_id")) if prefill_parent else "",
        "originFacilityId": str(prefill_trip.get("originFacilityId") or "") if prefill_trip else "",
        "currentFacilityId": "",
        "destinationFacilityId": str(prefill_trip.get("destinationFacilityId") or "") if prefill_trip else "",
        "tripId": str(prefill_trip.get("_id")) if prefill_trip else "",
        "sealed": False,
        "weightKg": "",
        "volumeM3": "",
        "parcelCount": "",
        "notes": "",
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["sealed"] = "sealed" in request.form
        try:
            load_unit_id = dispatch_svc.create_load_unit(form_data)
            flash("Load Unit created.", "success")
            return redirect(url_for("dispatch.load_unit_detail", load_unit_id=load_unit_id))
        except ValidationError as exc:
            flash(str(exc), "danger")

    return render_template(
        "dispatch/load_units/form.html",
        load_unit=None,
        form_data=form_data,
        facilities=facility_svc.list_facilities(show_inactive=False),
        trips=dispatch_svc.list_trips(),
        parent_load_units=dispatch_svc.list_load_units(sort_by="loadUnitCode", sort_dir="asc"),
        load_unit_types=[value.value for value in LoadUnitType],
        load_unit_statuses=[value.value for value in LoadUnitStatus],
        handling_modes=[value.value for value in LoadUnitHandlingMode],
        group_label_statuses=[value.value for value in GroupLabelStatus],
        action_url=url_for("dispatch.load_unit_new"),
    )


@dispatch_bp.route("/load-units/<load_unit_id>")
def load_unit_detail(load_unit_id):
    load_unit = dispatch_svc.get_load_unit(load_unit_id)
    if load_unit is None:
        flash("Load Unit not found.", "warning")
        return redirect(url_for("dispatch.load_unit_list"))
    related_handling_events = hub_ops_svc.list_handling_events_for_load_unit(load_unit_id, limit=20)
    return render_template(
        "dispatch/load_units/detail.html",
        load_unit=load_unit,
        related_handling_events=related_handling_events,
        membership_item_types=[value.value for value in LoadUnitItemType],
        child_candidate_units=[
            unit for unit in dispatch_svc.list_load_units(sort_by="loadUnitCode", sort_dir="asc")
            if str(unit.get("_id")) != str(load_unit.get("_id"))
        ],
    )


@dispatch_bp.route("/load-units/<load_unit_id>/edit", methods=["GET", "POST"])
def load_unit_edit(load_unit_id):
    load_unit = dispatch_svc.get_load_unit(load_unit_id)
    if load_unit is None:
        flash("Load Unit not found.", "warning")
        return redirect(url_for("dispatch.load_unit_list"))

    form_data = {
        "loadUnitCode": load_unit.get("loadUnitCode", ""),
        "loadUnitType": load_unit.get("loadUnitType", LoadUnitType.BAG.value),
        "handlingMode": load_unit.get("handlingMode", LoadUnitHandlingMode.LOOSE.value),
        "currentStatus": load_unit.get("currentStatus", LoadUnitStatus.CREATED.value),
        "groupBarcode": load_unit.get("groupBarcode") or "",
        "groupQrCode": load_unit.get("groupQrCode") or "",
        "groupLabelStatus": load_unit.get("groupLabelStatus", GroupLabelStatus.NOT_REQUIRED.value),
        "groupLabelPrintedAt": load_unit["groupLabelPrintedAt"].strftime("%Y-%m-%dT%H:%M") if load_unit.get("groupLabelPrintedAt") else "",
        "parentLoadUnitId": str(load_unit.get("parentLoadUnitId") or ""),
        "originFacilityId": str(load_unit.get("originFacilityId") or ""),
        "currentFacilityId": str(load_unit.get("currentFacilityId") or ""),
        "destinationFacilityId": str(load_unit.get("destinationFacilityId") or ""),
        "tripId": str(load_unit.get("tripId") or ""),
        "sealed": bool(load_unit.get("sealed")),
        "weightKg": load_unit.get("weightKg") if load_unit.get("weightKg") is not None else "",
        "volumeM3": load_unit.get("volumeM3") if load_unit.get("volumeM3") is not None else "",
        "parcelCount": load_unit.get("parcelCount") if load_unit.get("parcelCount") is not None else "",
        "notes": load_unit.get("notes") or "",
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["sealed"] = "sealed" in request.form
        try:
            dispatch_svc.update_load_unit(load_unit_id, form_data)
            flash("Load Unit updated.", "success")
            return redirect(url_for("dispatch.load_unit_detail", load_unit_id=load_unit_id))
        except ValidationError as exc:
            flash(str(exc), "danger")

    return render_template(
        "dispatch/load_units/form.html",
        load_unit=load_unit,
        form_data=form_data,
        facilities=facility_svc.list_facilities(show_inactive=False),
        trips=dispatch_svc.list_trips(),
        parent_load_units=[
            unit for unit in dispatch_svc.list_load_units(sort_by="loadUnitCode", sort_dir="asc")
            if str(unit.get("_id")) != str(load_unit.get("_id"))
        ],
        load_unit_types=[value.value for value in LoadUnitType],
        load_unit_statuses=[value.value for value in LoadUnitStatus],
        handling_modes=[value.value for value in LoadUnitHandlingMode],
        group_label_statuses=[value.value for value in GroupLabelStatus],
        action_url=url_for("dispatch.load_unit_edit", load_unit_id=load_unit_id),
    )


@dispatch_bp.route("/load-units/<load_unit_id>/items", methods=["POST"])
def load_unit_item_create(load_unit_id):
    try:
        dispatch_svc.create_load_unit_item(load_unit_id, request.form.to_dict())
        flash("Load Unit membership item added.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dispatch.load_unit_detail", load_unit_id=load_unit_id))


@dispatch_bp.route("/load-units/<load_unit_id>/items/<item_id>", methods=["POST"])
def load_unit_item_update(load_unit_id, item_id):
    try:
        dispatch_svc.update_load_unit_item(load_unit_id, item_id, request.form.to_dict())
        flash("Load Unit membership item updated.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dispatch.load_unit_detail", load_unit_id=load_unit_id))


@dispatch_bp.route("/load-units/<load_unit_id>/items/<item_id>/delete", methods=["POST"])
def load_unit_item_delete(load_unit_id, item_id):
    try:
        dispatch_svc.delete_load_unit_item(load_unit_id, item_id)
        flash("Load Unit membership item removed.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("dispatch.load_unit_detail", load_unit_id=load_unit_id))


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
    outbound_gate_assignment = hub_ops_svc.get_outbound_gate_assignment_for_trip(trip_id)
    execution_check = hub_ops_svc.get_trip_execution_check(trip_id, build_default=True)
    execution_check_form_data = hub_ops_svc.get_execution_check_form_data(trip, execution_check)
    execution_check_editable = hub_ops_svc.can_edit_trip_execution_check(trip.get("status"))
    related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
    related_handling_events = hub_ops_svc.list_handling_events_for_trip(trip_id, limit=20)
    operational_summary = hub_ops_svc.get_trip_operational_summary(
        trip_id,
        trip=trip,
        related_load_units=related_load_units,
        reconciliation=reconciliation,
        execution_check=execution_check,
    )

    from app.vehicles import services as vehicle_svc
    from app.recovery_actions import services as recovery_svc
    reservable_vehicles = vehicle_svc.list_vehicles(status="AVAILABLE", is_active=True, sort_by="vehicleCode", sort_dir="asc")
    trip_vehicle_context = dispatch_svc.get_trip_vehicle_context(trip_id)
    recovery_actions = recovery_svc.list_recovery_actions(trip_id=trip_id, open_only=True, sort_by="updatedAt", sort_dir="desc", limit=8)

    return render_template(
        "dispatch/trips/detail.html",
        trip=trip,
        cycle=cycle,
        allowed_next_statuses=allowed_next_statuses,
        transition_history=transition_history,
        live_status_values=live_status_values,
        reconciliation=reconciliation,
        outbound_gate_assignment=outbound_gate_assignment,
        execution_check=execution_check,
        execution_check_form_data=execution_check_form_data,
        execution_check_editable=execution_check_editable,
        operational_summary=operational_summary,
        related_load_units=related_load_units,
        related_handling_events=related_handling_events,
        trip_vehicle_context=trip_vehicle_context,
        recovery_actions=recovery_actions,
        reservable_vehicles=reservable_vehicles,
        manifest_status_values=["NOT_STARTED", "IN_PROGRESS", "CLOSED"],
        load_status_values=["NOT_STARTED", "PARTIAL", "COMPLETE", "DISCREPANCY"],
        execution_check_item_defs=hub_ops_svc.EXECUTION_CHECK_ITEM_DEFS,
        ops_handoff_values=["NOT_READY", "READY_FOR_OPS", "HANDED_OVER"],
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


@dispatch_bp.route("/trips/<trip_id>/execution-check", methods=["POST"])
def trip_update_execution_check(trip_id):
    try:
        hub_ops_svc.upsert_trip_execution_check(trip_id, request.form.to_dict())
        flash("Outbound readiness check saved.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/<trip_id>/reserve-vehicle", methods=["POST"])
def trip_reserve_vehicle(trip_id):
    vehicle_id = (request.form.get("vehicleId") or "").strip() or None
    use_suggested = str(request.form.get("useSuggested") or "") == "1"
    notes = request.form.get("notes") or None
    try:
        result = dispatch_svc.reserve_trip_vehicle(
            trip_id,
            vehicle_id=vehicle_id,
            use_suggested=use_suggested,
            notes=notes,
        )
        flash(f"Vehicle {result['vehicleCode']} reserved.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/<trip_id>/confirm-reservation", methods=["POST"])
def trip_confirm_reservation(trip_id):
    notes = request.form.get("notes") or None
    try:
        result = dispatch_svc.confirm_trip_vehicle_reservation(trip_id, notes=notes)
        flash(f"Vehicle reservation confirmed for {result['vehicleCode']}.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/<trip_id>/release-reservation", methods=["POST"])
def trip_release_reservation(trip_id):
    notes = request.form.get("notes") or None
    cancelled = str(request.form.get("cancelled") or "") == "1"
    try:
        result = dispatch_svc.release_trip_vehicle_reservation(trip_id, notes=notes, cancelled=cancelled)
        flash(f"Reservation marked {result['reservationStatus']}.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/<trip_id>/ops-handoff", methods=["POST"])
def trip_set_ops_handoff(trip_id):
    handoff_status = request.form.get("opsHandoffStatus", "")
    notes = request.form.get("notes") or None
    allow_override = str(request.form.get("allowBlockedOverride") or "") == "1"
    try:
        dispatch_svc.set_trip_ops_handoff_status(
            trip_id,
            handoff_status=handoff_status,
            notes=notes,
            allow_blocked_override=allow_override,
        )
        flash("Ops handoff status updated.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("dispatch.trip_detail", trip_id=trip_id))


@dispatch_bp.route("/trips/bulk-vehicle-actions", methods=["POST"])
def trips_bulk_vehicle_actions():
    action = (request.form.get("action") or "").strip().lower()
    trip_ids = [trip_id for trip_id in request.form.getlist("tripIds") if trip_id]
    if not trip_ids:
        flash("Select at least one Trip.", "warning")
        return redirect(url_for("dispatch.trip_list"))

    allowed_actions = {"reserve_suggested", "confirm_reservations"}
    if action not in allowed_actions:
        flash("Select a valid bulk action.", "warning")
        return redirect(url_for("dispatch.trip_list"))

    succeeded = 0
    failures = []
    for trip_id in trip_ids:
        try:
            if action == "reserve_suggested":
                dispatch_svc.reserve_trip_vehicle(trip_id, use_suggested=True)
            elif action == "confirm_reservations":
                dispatch_svc.confirm_trip_vehicle_reservation(trip_id)
            succeeded += 1
        except ValidationError as e:
            failures.append(f"{trip_id}: {e}")

    if succeeded:
        flash(f"Bulk action completed on {succeeded} trip(s).", "success")
    if failures:
        flash("; ".join(failures[:5]), "warning")

    next_url = (request.form.get("next") or "").strip()
    if next_url:
        return redirect(next_url)
    return redirect(url_for("dispatch.trip_list"))

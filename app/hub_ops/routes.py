from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.common.enums import (
    ChuteAssignmentDestinationType,
    ChuteAssignmentStatus,
    ChuteStatus,
    GateAssignmentStatus,
    GateAssignmentType,
    GateStatus,
    GateType,
    LiveExecutionStatus,
    ReconciliationDiscrepancyType,
    ReconciliationStatus,
    ServiceStrategy,
    SortPlanStatus,
    TripState,
)
from app.common.validators import ValidationError
from app.dispatch import services as dispatch_svc
from app.extensions import get_db
from app.hub_ops import services as hub_ops_svc
from app.network import services as facility_svc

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


@hub_ops_bp.route("/outbound")
def outbound_board():
    filters = {
        "originFacilityId": request.args.get("originFacilityId", "").strip(),
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
        "status": request.args.get("status", "").strip(),
        "liveExecutionStatus": request.args.get("liveExecutionStatus", "").strip(),
        "gateAssigned": request.args.get("gateAssigned", "").strip(),
    }
    sort_by = request.args.get("sortBy", "plannedDepartureAt").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    trips = hub_ops_svc.list_outbound_trips(
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        status=filters["status"] or None,
        live_execution_status=filters["liveExecutionStatus"] or None,
        gate_filter=filters["gateAssigned"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    summary = hub_ops_svc.get_outbound_summary()

    origin_options = {}
    destination_options = {}
    for trip in dispatch_svc.list_trips():
        if trip.get("_originFacility"):
            origin_options[str(trip["_originFacility"]["_id"])] = trip["_originFacility"]
        if trip.get("_destinationFacility"):
            destination_options[str(trip["_destinationFacility"]["_id"])] = trip["_destinationFacility"]

    return render_template(
        "hub_ops/outbound_board.html",
        trips=trips,
        summary=summary,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        origin_options=sorted(origin_options.values(), key=lambda item: item.get("facilityCode", "")),
        destination_options=sorted(destination_options.values(), key=lambda item: item.get("facilityCode", "")),
        trip_statuses=[
            TripState.PLANNED.value,
            TripState.ASSIGNED.value,
            TripState.LOADING.value,
            TripState.LOADED.value,
            TripState.READY_TO_DISPATCH.value,
            TripState.DISPATCHED.value,
        ],
        live_statuses=[value.value for value in LiveExecutionStatus],
        at_risk_live_statuses=hub_ops_svc.AT_RISK_LIVE_STATUSES,
    )


@hub_ops_bp.route("/sort-plans")
def sort_plan_list():
    filters = {
        "facilityId": request.args.get("facilityId", "").strip(),
        "status": request.args.get("status", "").strip(),
        "businessDate": request.args.get("businessDate", "").strip(),
    }
    sort_by = request.args.get("sortBy", "businessDate").strip()
    sort_dir = request.args.get("sortDir", "desc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    plans = hub_ops_svc.list_sort_plans(
        facility_id=filters["facilityId"] or None,
        status=filters["status"] or None,
        business_date=filters["businessDate"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )
    facilities = facility_svc.list_facilities(show_inactive=True)
    return render_template(
        "hub_ops/sort_plans/list.html",
        plans=plans,
        facilities=facilities,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        statuses=[value.value for value in SortPlanStatus],
    )


@hub_ops_bp.route("/sort-plans/new", methods=["GET", "POST"])
def sort_plan_new():
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "status": SortPlanStatus.DRAFT.value,
        "businessDate": datetime.now().strftime("%Y-%m-%d"),
        "sortWaveCode": "",
        "plannedStartAt": "",
        "plannedEndAt": "",
        "actualStartAt": "",
        "actualEndAt": "",
        "notes": "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            sort_plan_id = hub_ops_svc.create_sort_plan(form_data)
            flash("Sort plan created.", "success")
            return redirect(url_for("hub_ops.sort_plan_detail", sort_plan_id=sort_plan_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/sort_plans/form.html",
        plan=None,
        facilities=facilities,
        form_data=form_data,
        statuses=[value.value for value in SortPlanStatus],
        action_url=url_for("hub_ops.sort_plan_new"),
    )


@hub_ops_bp.route("/sort-plans/<sort_plan_id>")
def sort_plan_detail(sort_plan_id):
    plan = hub_ops_svc.get_sort_plan(sort_plan_id)
    if plan is None:
        flash("Sort plan not found.", "warning")
        return redirect(url_for("hub_ops.sort_plan_list"))
    return render_template("hub_ops/sort_plans/detail.html", plan=plan)


@hub_ops_bp.route("/sort-plans/<sort_plan_id>/edit", methods=["GET", "POST"])
def sort_plan_edit(sort_plan_id):
    plan = hub_ops_svc.get_sort_plan(sort_plan_id)
    if plan is None:
        flash("Sort plan not found.", "warning")
        return redirect(url_for("hub_ops.sort_plan_list"))
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "sortPlanCode": plan.get("sortPlanCode", ""),
        "facilityId": str(plan.get("facilityId") or ""),
        "businessDate": plan["businessDate"].strftime("%Y-%m-%d") if plan.get("businessDate") else "",
        "sortWaveCode": plan.get("sortWaveCode") or "",
        "status": plan.get("status", SortPlanStatus.DRAFT.value),
        "plannedStartAt": plan["plannedStartAt"].strftime("%Y-%m-%dT%H:%M") if plan.get("plannedStartAt") else "",
        "plannedEndAt": plan["plannedEndAt"].strftime("%Y-%m-%dT%H:%M") if plan.get("plannedEndAt") else "",
        "actualStartAt": plan["actualStartAt"].strftime("%Y-%m-%dT%H:%M") if plan.get("actualStartAt") else "",
        "actualEndAt": plan["actualEndAt"].strftime("%Y-%m-%dT%H:%M") if plan.get("actualEndAt") else "",
        "notes": plan.get("notes") or "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            hub_ops_svc.update_sort_plan(sort_plan_id, form_data)
            flash("Sort plan updated.", "success")
            return redirect(url_for("hub_ops.sort_plan_detail", sort_plan_id=sort_plan_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/sort_plans/form.html",
        plan=plan,
        facilities=facilities,
        form_data=form_data,
        statuses=[value.value for value in SortPlanStatus],
        action_url=url_for("hub_ops.sort_plan_edit", sort_plan_id=sort_plan_id),
    )


@hub_ops_bp.route("/sort-plans/<sort_plan_id>/assignments/new", methods=["GET", "POST"])
def chute_assignment_new(sort_plan_id):
    plan = hub_ops_svc.get_sort_plan(sort_plan_id)
    if plan is None:
        flash("Sort plan not found.", "warning")
        return redirect(url_for("hub_ops.sort_plan_list"))
    chutes = hub_ops_svc.list_chutes(facility_id=str(plan.get("facilityId")), is_active=True)
    facilities = facility_svc.list_facilities(show_inactive=True)
    db = get_db()
    lanes = sorted(db.lanes.find({}, {"laneCode": 1}), key=lambda item: item.get("laneCode", ""))
    trips = sorted(db.trips.find({}, {"tripCode": 1}), key=lambda item: item.get("tripCode", ""))
    form_data = {
        "sortPlanId": sort_plan_id,
        "status": ChuteAssignmentStatus.PLANNED.value,
        "sortDestinationType": ChuteAssignmentDestinationType.FACILITY.value,
        "sortDestinationRefId": "",
        "sortDestinationLabel": "",
        "serviceStrategy": ServiceStrategy.MIXED.value,
        "plannedVolume": "",
        "actualVolume": "",
        "priority": "0",
        "notes": "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["sortPlanId"] = sort_plan_id
        try:
            assignment_id = hub_ops_svc.create_chute_assignment(form_data)
            flash("Chute assignment created.", "success")
            return redirect(url_for("hub_ops.chute_assignment_edit", assignment_id=assignment_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/sort_plans/assignment_form.html",
        assignment=None,
        plan=plan,
        chutes=chutes,
        facilities=facilities,
        lanes=lanes,
        trips=trips,
        form_data=form_data,
        action_url=url_for("hub_ops.chute_assignment_new", sort_plan_id=sort_plan_id),
        destination_types=[value.value for value in ChuteAssignmentDestinationType],
        service_strategies=[value.value for value in ServiceStrategy],
        statuses=[value.value for value in ChuteAssignmentStatus],
    )


@hub_ops_bp.route("/sort-plan-assignments/<assignment_id>", methods=["GET", "POST"])
def chute_assignment_edit(assignment_id):
    assignment = hub_ops_svc.get_chute_assignment(assignment_id)
    if assignment is None:
        flash("Chute assignment not found.", "warning")
        return redirect(url_for("hub_ops.sort_plan_list"))
    plan = assignment.get("_sortPlan") or hub_ops_svc.get_sort_plan(str(assignment.get("sortPlanId")))
    if plan is None:
        flash("Sort plan not found.", "warning")
        return redirect(url_for("hub_ops.sort_plan_list"))
    chutes = hub_ops_svc.list_chutes(facility_id=str(plan.get("facilityId")), is_active=True)
    facilities = facility_svc.list_facilities(show_inactive=True)
    db = get_db()
    lanes = sorted(db.lanes.find({}, {"laneCode": 1}), key=lambda item: item.get("laneCode", ""))
    trips = sorted(db.trips.find({}, {"tripCode": 1}), key=lambda item: item.get("tripCode", ""))
    form_data = {
        "sortPlanId": str(assignment.get("sortPlanId") or ""),
        "chuteId": str(assignment.get("chuteId") or ""),
        "sortDestinationType": assignment.get("sortDestinationType") or ChuteAssignmentDestinationType.FACILITY.value,
        "sortDestinationRefId": assignment.get("sortDestinationRefId") or "",
        "sortDestinationLabel": assignment.get("sortDestinationLabel") or "",
        "serviceStrategy": assignment.get("serviceStrategy") or ServiceStrategy.MIXED.value,
        "plannedVolume": assignment.get("plannedVolume") if assignment.get("plannedVolume") is not None else "",
        "actualVolume": assignment.get("actualVolume") if assignment.get("actualVolume") is not None else "",
        "priority": assignment.get("priority") if assignment.get("priority") is not None else "0",
        "status": assignment.get("status") or ChuteAssignmentStatus.PLANNED.value,
        "notes": assignment.get("notes") or "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["sortPlanId"] = str(plan.get("_id"))
        try:
            hub_ops_svc.update_chute_assignment(assignment_id, form_data)
            flash("Chute assignment updated.", "success")
            return redirect(url_for("hub_ops.chute_assignment_edit", assignment_id=assignment_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/sort_plans/assignment_form.html",
        assignment=assignment,
        plan=plan,
        chutes=chutes,
        facilities=facilities,
        lanes=lanes,
        trips=trips,
        form_data=form_data,
        action_url=url_for("hub_ops.chute_assignment_edit", assignment_id=assignment_id),
        destination_types=[value.value for value in ChuteAssignmentDestinationType],
        service_strategies=[value.value for value in ServiceStrategy],
        statuses=[value.value for value in ChuteAssignmentStatus],
    )


@hub_ops_bp.route("/chutes")
def chute_list():
    facility_id = request.args.get("facilityId", "").strip()
    status = request.args.get("status", "").strip()
    active_filter = request.args.get("isActive", "").strip()
    is_active = None
    if active_filter == "1":
        is_active = True
    elif active_filter == "0":
        is_active = False
    chutes = hub_ops_svc.list_chutes(
        facility_id=facility_id or None,
        status=status or None,
        is_active=is_active,
    )
    facilities = facility_svc.list_facilities(show_inactive=True)
    return render_template(
        "hub_ops/chutes/list.html",
        chutes=chutes,
        facilities=facilities,
        filters={"facilityId": facility_id, "status": status, "isActive": active_filter},
        chute_statuses=[value.value for value in ChuteStatus],
    )


@hub_ops_bp.route("/chutes/new", methods=["GET", "POST"])
def chute_new():
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {"status": ChuteStatus.AVAILABLE.value, "isActive": True, "maxCapacityPerHour": "0"}
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        try:
            chute_id = hub_ops_svc.create_chute(form_data)
            flash("Chute created.", "success")
            return redirect(url_for("hub_ops.chute_detail", chute_id=chute_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/chutes/form.html",
        chute=None,
        facilities=facilities,
        form_data=form_data,
        statuses=[value.value for value in ChuteStatus],
        action_url=url_for("hub_ops.chute_new"),
    )


@hub_ops_bp.route("/chutes/<chute_id>")
def chute_detail(chute_id):
    chute = hub_ops_svc.get_chute(chute_id)
    if chute is None:
        flash("Chute not found.", "warning")
        return redirect(url_for("hub_ops.chute_list"))
    return render_template("hub_ops/chutes/detail.html", chute=chute)


@hub_ops_bp.route("/chutes/<chute_id>/edit", methods=["GET", "POST"])
def chute_edit(chute_id):
    chute = hub_ops_svc.get_chute(chute_id)
    if chute is None:
        flash("Chute not found.", "warning")
        return redirect(url_for("hub_ops.chute_list"))
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "chuteCode": chute.get("chuteCode") or "",
        "facilityId": str(chute.get("facilityId") or ""),
        "sorterZone": chute.get("sorterZone") or "",
        "sorterName": chute.get("sorterName") or "",
        "status": chute.get("status") or ChuteStatus.AVAILABLE.value,
        "maxCapacityPerHour": chute.get("maxCapacityPerHour") if chute.get("maxCapacityPerHour") is not None else "0",
        "isActive": chute.get("isActive", True),
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        try:
            hub_ops_svc.update_chute(chute_id, form_data)
            flash("Chute updated.", "success")
            return redirect(url_for("hub_ops.chute_detail", chute_id=chute_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/chutes/form.html",
        chute=chute,
        facilities=facilities,
        form_data=form_data,
        statuses=[value.value for value in ChuteStatus],
        action_url=url_for("hub_ops.chute_edit", chute_id=chute_id),
    )


@hub_ops_bp.route("/gates/")
def gate_list():
    facility_id = request.args.get("facilityId", "").strip()
    status = request.args.get("status", "").strip()
    gates = hub_ops_svc.list_gates(
        facility_id=facility_id or None,
        status=status or None,
        show_inactive=request.args.get("show_inactive") == "1",
    )
    facilities = facility_svc.list_facilities(show_inactive=True)
    return render_template(
        "hub_ops/gates/list.html",
        gates=gates,
        facilities=facilities,
        filters={"facilityId": facility_id, "status": status},
        show_inactive=request.args.get("show_inactive") == "1",
        gate_statuses=[value.value for value in GateStatus],
    )


@hub_ops_bp.route("/gates/new", methods=["GET", "POST"])
def gate_new():
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {"status": GateStatus.AVAILABLE.value, "gateType": GateType.OUTBOUND.value}
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["supportsSorterFeed"] = "supportsSorterFeed" in request.form
        form_data["isActive"] = "isActive" in request.form
        try:
            gate_id = hub_ops_svc.create_gate(form_data)
            flash("Gate created.", "success")
            return redirect(url_for("hub_ops.gate_detail", gate_id=gate_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/gates/form.html",
        facilities=facilities,
        form_data=form_data,
        gate=None,
        gate_types=[value.value for value in GateType],
        gate_statuses=[value.value for value in GateStatus],
        action_url=url_for("hub_ops.gate_new"),
    )


@hub_ops_bp.route("/gates/<gate_id>")
def gate_detail(gate_id):
    gate = hub_ops_svc.get_gate(gate_id)
    if gate is None:
        flash("Gate not found.", "warning")
        return redirect(url_for("hub_ops.gate_list"))
    return render_template("hub_ops/gates/detail.html", gate=gate)


@hub_ops_bp.route("/gates/<gate_id>/edit", methods=["GET", "POST"])
def gate_edit(gate_id):
    gate = hub_ops_svc.get_gate(gate_id)
    if gate is None:
        flash("Gate not found.", "warning")
        return redirect(url_for("hub_ops.gate_list"))
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "gateCode": gate.get("gateCode", ""),
        "facilityId": str(gate.get("facilityId") or ""),
        "gateType": gate.get("gateType", ""),
        "zone": gate.get("zone", "") or "",
        "status": gate.get("status", ""),
        "supportsSorterFeed": gate.get("supportsSorterFeed", False),
        "isActive": gate.get("isActive", False),
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["supportsSorterFeed"] = "supportsSorterFeed" in request.form
        form_data["isActive"] = "isActive" in request.form
        try:
            hub_ops_svc.update_gate(gate_id, form_data)
            flash("Gate updated.", "success")
            return redirect(url_for("hub_ops.gate_detail", gate_id=gate_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/gates/form.html",
        facilities=facilities,
        form_data=form_data,
        gate=gate,
        gate_types=[value.value for value in GateType],
        gate_statuses=[value.value for value in GateStatus],
        action_url=url_for("hub_ops.gate_edit", gate_id=gate_id),
    )


@hub_ops_bp.route("/gate-assignments/new", methods=["GET", "POST"])
def gate_assignment_new():
    trip_id = request.args.get("tripId", "").strip()
    trip = dispatch_svc.get_trip(trip_id) if trip_id else None
    trips = hub_ops_svc.list_outbound_trips(sort_by="plannedDepartureAt")
    selected_trip = trip or (trips[0] if trips else None)
    gates = hub_ops_svc.list_gates(facility_id=str(selected_trip.get("originFacilityId")) if selected_trip else None, show_inactive=False)
    gates = [gate for gate in gates if gate.get("gateType") in (GateType.OUTBOUND.value, GateType.MIXED.value)]
    form_data = {
        "tripId": trip_id,
        "assignmentType": GateAssignmentType.OUTBOUND.value,
        "status": GateAssignmentStatus.PLANNED.value,
        "plannedStartAt": "",
        "plannedEndAt": "",
        "actualStartAt": "",
        "actualEndAt": "",
        "notes": "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            assignment_id = hub_ops_svc.create_gate_assignment(form_data)
            flash("Gate assignment created.", "success")
            return redirect(url_for("hub_ops.gate_assignment_detail", assignment_id=assignment_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
        selected_trip = dispatch_svc.get_trip(form_data.get("tripId", ""))
        gates = hub_ops_svc.list_gates(facility_id=str(selected_trip.get("originFacilityId")) if selected_trip else None, show_inactive=False)
        gates = [gate for gate in gates if gate.get("gateType") in (GateType.OUTBOUND.value, GateType.MIXED.value)]
    return render_template(
        "hub_ops/gate_assignments/form.html",
        assignment=None,
        form_data=form_data,
        trips=trips,
        gates=gates,
        selected_trip=selected_trip,
        action_url=url_for("hub_ops.gate_assignment_new", tripId=trip_id),
        assignment_statuses=[value.value for value in GateAssignmentStatus],
    )


@hub_ops_bp.route("/gate-assignments/<assignment_id>", methods=["GET", "POST"])
def gate_assignment_detail(assignment_id):
    assignment = hub_ops_svc.get_gate_assignment(assignment_id)
    if assignment is None:
        flash("Gate assignment not found.", "warning")
        return redirect(url_for("hub_ops.outbound_board"))
    selected_trip = assignment.get("_trip") or dispatch_svc.get_trip(str(assignment.get("tripId")))
    trips = hub_ops_svc.list_outbound_trips(sort_by="plannedDepartureAt")
    gates = hub_ops_svc.list_gates(facility_id=str(selected_trip.get("originFacilityId")) if selected_trip else None, show_inactive=False)
    gates = [gate for gate in gates if gate.get("gateType") in (GateType.OUTBOUND.value, GateType.MIXED.value)]
    form_data = {
        "tripId": str(assignment.get("tripId") or ""),
        "gateId": str(assignment.get("gateId") or ""),
        "assignmentType": assignment.get("assignmentType", GateAssignmentType.OUTBOUND.value),
        "plannedStartAt": assignment["plannedStartAt"].strftime("%Y-%m-%dT%H:%M") if assignment.get("plannedStartAt") else "",
        "plannedEndAt": assignment["plannedEndAt"].strftime("%Y-%m-%dT%H:%M") if assignment.get("plannedEndAt") else "",
        "actualStartAt": assignment["actualStartAt"].strftime("%Y-%m-%dT%H:%M") if assignment.get("actualStartAt") else "",
        "actualEndAt": assignment["actualEndAt"].strftime("%Y-%m-%dT%H:%M") if assignment.get("actualEndAt") else "",
        "status": assignment.get("status", GateAssignmentStatus.PLANNED.value),
        "notes": assignment.get("notes", "") or "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            hub_ops_svc.update_gate_assignment(assignment_id, form_data)
            flash("Gate assignment updated.", "success")
            return redirect(url_for("hub_ops.gate_assignment_detail", assignment_id=assignment_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
        selected_trip = dispatch_svc.get_trip(form_data.get("tripId", ""))
        gates = hub_ops_svc.list_gates(facility_id=str(selected_trip.get("originFacilityId")) if selected_trip else None, show_inactive=False)
        gates = [gate for gate in gates if gate.get("gateType") in (GateType.OUTBOUND.value, GateType.MIXED.value)]
    return render_template(
        "hub_ops/gate_assignments/form.html",
        assignment=assignment,
        form_data=form_data,
        trips=trips,
        gates=gates,
        selected_trip=selected_trip,
        action_url=url_for("hub_ops.gate_assignment_detail", assignment_id=assignment_id),
        assignment_statuses=[value.value for value in GateAssignmentStatus],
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
        outbound_assignment=hub_ops_svc.get_outbound_gate_assignment_for_trip(trip_id),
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

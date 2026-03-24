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
    HandlingEventResultStatus,
    HandlingEventType,
    LiveExecutionStatus,
    OverflowBinStatus,
    OverflowBinType,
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
    return redirect(url_for("hub_ops.overview"))


@hub_ops_bp.route("/overview")
def overview():
    return render_template(
        "hub_ops/overview.html",
        inbound_summary=hub_ops_svc.get_inbound_summary(),
        outbound_summary=hub_ops_svc.get_outbound_summary(),
    )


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


@hub_ops_bp.route("/handling-events")
def handling_event_list():
    filters = {
        "eventType": request.args.get("eventType", "").strip().upper(),
        "resultStatus": request.args.get("resultStatus", "").strip().upper(),
        "facilityId": request.args.get("facilityId", "").strip(),
        "tripId": request.args.get("tripId", "").strip(),
        "loadUnitId": request.args.get("loadUnitId", "").strip(),
        "dateFrom": request.args.get("dateFrom", "").strip(),
        "dateTo": request.args.get("dateTo", "").strip(),
    }
    sort_by = request.args.get("sortBy", "eventAt").strip()
    sort_dir = request.args.get("sortDir", "desc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    events = hub_ops_svc.list_handling_events(
        event_type=filters["eventType"] or None,
        result_status=filters["resultStatus"] or None,
        facility_id=filters["facilityId"] or None,
        trip_id=filters["tripId"] or None,
        load_unit_id=filters["loadUnitId"] or None,
        date_from=filters["dateFrom"] or None,
        date_to=filters["dateTo"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    return render_template(
        "hub_ops/handling_events/list.html",
        events=events,
        summary=hub_ops_svc.get_handling_event_summary(),
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        facilities=facility_svc.list_facilities(show_inactive=True),
        trips=dispatch_svc.list_trips(),
        load_units=dispatch_svc.list_load_units(sort_by="loadUnitCode", sort_dir="asc"),
        event_types=[value.value for value in HandlingEventType],
        result_statuses=[value.value for value in HandlingEventResultStatus],
    )


@hub_ops_bp.route("/handling-events/new", methods=["GET", "POST"])
def handling_event_new():
    prefill = {
        "tripId": request.args.get("tripId", "").strip(),
        "loadUnitId": request.args.get("loadUnitId", "").strip(),
        "facilityId": request.args.get("facilityId", "").strip(),
        "gateId": request.args.get("gateId", "").strip(),
    }
    form_data = {
        "eventCode": "",
        "eventType": HandlingEventType.TRIP_ARRIVAL_CONFIRMED.value,
        "facilityId": prefill["facilityId"],
        "tripId": prefill["tripId"],
        "loadUnitId": prefill["loadUnitId"],
        "gateId": prefill["gateId"],
        "chuteId": "",
        "operatorName": "",
        "operatorCode": "",
        "deviceCode": "",
        "scannedCode": "",
        "eventAt": datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "resultStatus": HandlingEventResultStatus.SUCCESS.value,
        "notes": "",
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            event_id = hub_ops_svc.create_handling_event(form_data)
            flash("Handling event created.", "success")
            return redirect(url_for("hub_ops.handling_event_detail", event_id=event_id))
        except ValidationError as exc:
            flash(str(exc), "danger")

    return render_template(
        "hub_ops/handling_events/form.html",
        form_data=form_data,
        event_types=[value.value for value in HandlingEventType],
        result_statuses=[value.value for value in HandlingEventResultStatus],
        facilities=facility_svc.list_facilities(show_inactive=True),
        trips=dispatch_svc.list_trips(),
        load_units=dispatch_svc.list_load_units(sort_by="loadUnitCode", sort_dir="asc"),
        gates=hub_ops_svc.list_gates(show_inactive=True),
        chutes=hub_ops_svc.list_chutes(),
        action_url=url_for("hub_ops.handling_event_new"),
    )


@hub_ops_bp.route("/handling-events/<event_id>")
def handling_event_detail(event_id):
    event = hub_ops_svc.get_handling_event(event_id)
    if event is None:
        flash("Handling event not found.", "warning")
        return redirect(url_for("hub_ops.handling_event_list"))
    return render_template("hub_ops/handling_events/detail.html", event=event)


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


@hub_ops_bp.route("/overflow-bins")
def overflow_bin_list():
    filters = {
        "facilityId": request.args.get("facilityId", "").strip(),
        "binType": request.args.get("binType", "").strip().upper(),
        "status": request.args.get("status", "").strip().upper(),
    }
    show_inactive = request.args.get("show_inactive") == "1"
    bins = hub_ops_svc.list_overflow_bins(
        facility_id=filters["facilityId"] or None,
        bin_type=filters["binType"] or None,
        status=filters["status"] or None,
        show_inactive=show_inactive,
    )
    return render_template(
        "hub_ops/overflow_bins/list.html",
        bins=bins,
        facilities=facility_svc.list_facilities(show_inactive=True),
        filters=filters,
        show_inactive=show_inactive,
        bin_types=[value.value for value in OverflowBinType],
        statuses=[value.value for value in OverflowBinStatus],
    )


@hub_ops_bp.route("/overflow-bins/new", methods=["GET", "POST"])
def overflow_bin_new():
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "binCode": "",
        "facilityId": "",
        "binType": OverflowBinType.OVERFLOW.value,
        "status": OverflowBinStatus.ACTIVE.value,
        "notes": "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            bin_id = hub_ops_svc.create_overflow_bin(form_data)
            flash("Overflow bin created.", "success")
            return redirect(url_for("hub_ops.overflow_bin_detail", bin_id=bin_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/overflow_bins/form.html",
        overflow_bin=None,
        facilities=facilities,
        form_data=form_data,
        bin_types=[value.value for value in OverflowBinType],
        statuses=[value.value for value in OverflowBinStatus],
        action_url=url_for("hub_ops.overflow_bin_new"),
    )


@hub_ops_bp.route("/overflow-bins/<bin_id>")
def overflow_bin_detail(bin_id):
    overflow_bin = hub_ops_svc.get_overflow_bin(bin_id)
    if overflow_bin is None:
        flash("Overflow bin not found.", "warning")
        return redirect(url_for("hub_ops.overflow_bin_list"))
    return render_template("hub_ops/overflow_bins/detail.html", overflow_bin=overflow_bin)


@hub_ops_bp.route("/overflow-bins/<bin_id>/edit", methods=["GET", "POST"])
def overflow_bin_edit(bin_id):
    overflow_bin = hub_ops_svc.get_overflow_bin(bin_id)
    if overflow_bin is None:
        flash("Overflow bin not found.", "warning")
        return redirect(url_for("hub_ops.overflow_bin_list"))
    facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "binCode": overflow_bin.get("binCode") or "",
        "facilityId": str(overflow_bin.get("facilityId") or ""),
        "binType": overflow_bin.get("binType") or OverflowBinType.OVERFLOW.value,
        "status": overflow_bin.get("status") or OverflowBinStatus.ACTIVE.value,
        "notes": overflow_bin.get("notes") or "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            hub_ops_svc.update_overflow_bin(bin_id, form_data)
            flash("Overflow bin updated.", "success")
            return redirect(url_for("hub_ops.overflow_bin_detail", bin_id=bin_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    return render_template(
        "hub_ops/overflow_bins/form.html",
        overflow_bin=overflow_bin,
        facilities=facilities,
        form_data=form_data,
        bin_types=[value.value for value in OverflowBinType],
        statuses=[value.value for value in OverflowBinStatus],
        action_url=url_for("hub_ops.overflow_bin_edit", bin_id=bin_id),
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
        operational_summary=detail["operational_summary"],
        outbound_assignment=hub_ops_svc.get_outbound_gate_assignment_for_trip(trip_id),
        form_data=form_data,
        allowed_actions=detail["allowed_actions"],
        reconciliation_statuses=[value.value for value in ReconciliationStatus],
        discrepancy_types=[value.value for value in ReconciliationDiscrepancyType],
        now_local=datetime.now().strftime("%Y-%m-%dT%H:%M"),
        at_risk_live_statuses=hub_ops_svc.AT_RISK_LIVE_STATUSES,
    )


@hub_ops_bp.route("/trips/<trip_id>/unload-scan", methods=["GET", "POST"])
def unload_scan(trip_id):
    detail = hub_ops_svc.get_unload_scan_context(trip_id)
    if detail is None:
        flash("Trip not found.", "warning")
        return redirect(url_for("hub_ops.inbound_board"))

    active_session = detail["active_session"]
    gate_assignment = detail["gate_assignment"]
    form_data = {
        "operatorName": "",
        "operatorCode": "",
        "deviceCode": "",
        "gateId": str((active_session or {}).get("gateId") or (gate_assignment or {}).get("gateId") or ""),
        "scanCode": "",
        "sessionNotes": "",
        "confirmCompletion": False,
    }
    exception_form = {
        "summary": "",
        "details": "",
        "scannedCode": "",
        "loadUnitId": "",
        "rootCauseCode": ReconciliationDiscrepancyType.OTHER.value,
    }
    feedback = None
    exception_case_id = None

    if request.method == "POST":
        form_values = request.form.to_dict()
        form_data.update(
            {
                "operatorName": form_values.get("operatorName", "").strip(),
                "operatorCode": form_values.get("operatorCode", "").strip(),
                "deviceCode": form_values.get("deviceCode", "").strip(),
                "gateId": form_values.get("gateId", "").strip(),
                "scanCode": form_values.get("scanCode", "").strip().upper(),
                "sessionNotes": form_values.get("sessionNotes", "").strip(),
                "confirmCompletion": form_values.get("confirmCompletion") in ("1", "true", "on", "yes"),
            }
        )
        exception_form.update(
            {
                "summary": form_values.get("summary", "").strip(),
                "details": form_values.get("details", "").strip(),
                "scannedCode": form_values.get("scannedCode", "").strip().upper(),
                "loadUnitId": form_values.get("loadUnitId", "").strip(),
                "rootCauseCode": form_values.get("rootCauseCode", ReconciliationDiscrepancyType.OTHER.value).strip() or ReconciliationDiscrepancyType.OTHER.value,
            }
        )
        action_type = request.form.get("actionType", "").strip().lower()
        try:
            if action_type == "start":
                feedback = hub_ops_svc.start_unload_session(trip_id, form_values)
            elif action_type == "scan":
                feedback = hub_ops_svc.process_unload_scan(trip_id, form_values)
                form_data["scanCode"] = ""
            elif action_type == "complete":
                feedback = hub_ops_svc.complete_unload_session(trip_id, form_values)
            elif action_type == "flag_exception":
                exception_case_id = hub_ops_svc.create_unload_exception_case(trip_id, form_values)
                feedback = {
                    "level": HandlingEventResultStatus.WARNING.value,
                    "headline": "Exception case opened",
                    "message": "Problem flagged and sent to Exceptions.",
                    "scannedCode": exception_form["scannedCode"] or None,
                    "loadUnit": None,
                }
                exception_form = {
                    "summary": "",
                    "details": "",
                    "scannedCode": "",
                    "loadUnitId": "",
                    "rootCauseCode": ReconciliationDiscrepancyType.OTHER.value,
                }
            else:
                raise ValidationError("Unknown unload action.")
        except ValidationError as exc:
            feedback = {
                "level": HandlingEventResultStatus.FAILED.value,
                "headline": "Action blocked",
                "message": str(exc),
                "scannedCode": form_data["scanCode"] or exception_form["scannedCode"] or None,
                "loadUnit": None,
            }

        detail = hub_ops_svc.get_unload_scan_context(trip_id)
        if feedback and feedback.get("scannedCode"):
            exception_form["scannedCode"] = feedback["scannedCode"]
        if feedback and feedback.get("loadUnit"):
            exception_form["loadUnitId"] = str(feedback["loadUnit"].get("_id") or "")
            if not exception_form["summary"] and feedback["level"] != HandlingEventResultStatus.SUCCESS.value:
                exception_form["summary"] = f"Unload issue on {detail['trip'].get('tripCode')}"
                exception_form["details"] = feedback.get("message", "")

    return render_template(
        "hub_ops/unload_scan.html",
        trip=detail["trip"],
        gate_assignment=detail["gate_assignment"],
        active_session=detail["active_session"],
        latest_session=detail["latest_session"],
        progress=detail["progress"],
        operational_summary=detail["operational_summary"],
        reconciliation=detail["reconciliation"],
        recent_events=detail["recent_events"],
        expected_load_units=detail["expected_load_units"],
        form_data=form_data,
        exception_form=exception_form,
        feedback=feedback,
        exception_case_id=exception_case_id,
        discrepancy_types=[value.value for value in ReconciliationDiscrepancyType],
    )


@hub_ops_bp.route("/unload-scan", methods=["GET", "POST"])
def unload_scan_launcher():
    selected_trip_id = (request.args.get("tripId") or request.form.get("tripId") or "").strip()
    if request.method == "POST" and selected_trip_id:
        return redirect(url_for("hub_ops.unload_scan", trip_id=selected_trip_id))
    if request.method == "GET" and selected_trip_id:
        return redirect(url_for("hub_ops.unload_scan", trip_id=selected_trip_id))

    trips = hub_ops_svc.list_inbound_trips(sort_by="plannedArrivalAt", sort_dir="asc")
    return render_template(
        "hub_ops/scan_launcher.html",
        title="Unload Scan Launcher",
        subtitle="Select an inbound trip and open the operator unload scan screen.",
        launch_endpoint="hub_ops.unload_scan",
        action_url=url_for("hub_ops.unload_scan_launcher"),
        trip_options=trips,
        selected_trip_id=selected_trip_id,
        launch_button_label="Open Unload Scan",
        board_url=url_for("hub_ops.inbound_board"),
        board_label="Inbound Board",
    )


@hub_ops_bp.route("/trips/<trip_id>/load-scan", methods=["GET", "POST"])
def load_scan(trip_id):
    detail = hub_ops_svc.get_load_scan_context(trip_id)
    if detail is None:
        flash("Trip not found.", "warning")
        return redirect(url_for("hub_ops.outbound_board"))

    active_session = detail["active_session"]
    gate_assignment = detail["gate_assignment"]
    form_data = {
        "operatorName": "",
        "operatorCode": "",
        "deviceCode": "",
        "gateId": str((active_session or {}).get("gateId") or (gate_assignment or {}).get("gateId") or ""),
        "scanCode": "",
        "sessionNotes": "",
        "confirmCompletion": False,
    }
    exception_form = {
        "summary": "",
        "details": "",
        "scannedCode": "",
        "loadUnitId": "",
        "rootCauseCode": ReconciliationDiscrepancyType.OTHER.value,
    }
    feedback = None
    exception_case_id = None

    if request.method == "POST":
        form_values = request.form.to_dict()
        form_data.update(
            {
                "operatorName": form_values.get("operatorName", "").strip(),
                "operatorCode": form_values.get("operatorCode", "").strip(),
                "deviceCode": form_values.get("deviceCode", "").strip(),
                "gateId": form_values.get("gateId", "").strip(),
                "scanCode": form_values.get("scanCode", "").strip().upper(),
                "sessionNotes": form_values.get("sessionNotes", "").strip(),
                "confirmCompletion": form_values.get("confirmCompletion") in ("1", "true", "on", "yes"),
            }
        )
        exception_form.update(
            {
                "summary": form_values.get("summary", "").strip(),
                "details": form_values.get("details", "").strip(),
                "scannedCode": form_values.get("scannedCode", "").strip().upper(),
                "loadUnitId": form_values.get("loadUnitId", "").strip(),
                "rootCauseCode": form_values.get("rootCauseCode", ReconciliationDiscrepancyType.OTHER.value).strip() or ReconciliationDiscrepancyType.OTHER.value,
            }
        )
        action_type = request.form.get("actionType", "").strip().lower()
        try:
            if action_type == "start":
                feedback = hub_ops_svc.start_load_session(trip_id, form_values)
            elif action_type == "scan":
                feedback = hub_ops_svc.process_load_scan(trip_id, form_values)
                form_data["scanCode"] = ""
            elif action_type == "complete":
                feedback = hub_ops_svc.complete_load_session(trip_id, form_values)
            elif action_type == "flag_exception":
                exception_case_id = hub_ops_svc.create_load_exception_case(trip_id, form_values)
                feedback = {
                    "level": HandlingEventResultStatus.WARNING.value,
                    "headline": "Exception case opened",
                    "message": "Problem flagged and sent to Exceptions.",
                    "scannedCode": exception_form["scannedCode"] or None,
                    "loadUnit": None,
                }
                exception_form = {
                    "summary": "",
                    "details": "",
                    "scannedCode": "",
                    "loadUnitId": "",
                    "rootCauseCode": ReconciliationDiscrepancyType.OTHER.value,
                }
            else:
                raise ValidationError("Unknown load action.")
        except ValidationError as exc:
            feedback = {
                "level": HandlingEventResultStatus.FAILED.value,
                "headline": "Action blocked",
                "message": str(exc),
                "scannedCode": form_data["scanCode"] or exception_form["scannedCode"] or None,
                "loadUnit": None,
            }

        detail = hub_ops_svc.get_load_scan_context(trip_id)
        if feedback and feedback.get("scannedCode"):
            exception_form["scannedCode"] = feedback["scannedCode"]
        if feedback and feedback.get("loadUnit"):
            exception_form["loadUnitId"] = str(feedback["loadUnit"].get("_id") or "")
            if not exception_form["summary"] and feedback["level"] != HandlingEventResultStatus.SUCCESS.value:
                exception_form["summary"] = f"Load issue on {detail['trip'].get('tripCode')}"
                exception_form["details"] = feedback.get("message", "")

    return render_template(
        "hub_ops/load_scan.html",
        trip=detail["trip"],
        gate_assignment=detail["gate_assignment"],
        execution_check=detail["execution_check"],
        active_session=detail["active_session"],
        latest_session=detail["latest_session"],
        progress=detail["progress"],
        operational_summary=detail["operational_summary"],
        recent_events=detail["recent_events"],
        expected_load_units=detail["expected_load_units"],
        form_data=form_data,
        exception_form=exception_form,
        feedback=feedback,
        exception_case_id=exception_case_id,
        discrepancy_types=[value.value for value in ReconciliationDiscrepancyType],
    )


@hub_ops_bp.route("/load-scan", methods=["GET", "POST"])
def load_scan_launcher():
    selected_trip_id = (request.args.get("tripId") or request.form.get("tripId") or "").strip()
    if request.method == "POST" and selected_trip_id:
        return redirect(url_for("hub_ops.load_scan", trip_id=selected_trip_id))
    if request.method == "GET" and selected_trip_id:
        return redirect(url_for("hub_ops.load_scan", trip_id=selected_trip_id))

    trips = hub_ops_svc.list_outbound_trips(sort_by="plannedDepartureAt", sort_dir="asc")
    return render_template(
        "hub_ops/scan_launcher.html",
        title="Load Scan Launcher",
        subtitle="Select an outbound trip and open the operator load scan screen.",
        launch_endpoint="hub_ops.load_scan",
        action_url=url_for("hub_ops.load_scan_launcher"),
        trip_options=trips,
        selected_trip_id=selected_trip_id,
        launch_button_label="Open Load Scan",
        board_url=url_for("hub_ops.outbound_board"),
        board_label="Outbound Board",
    )


@hub_ops_bp.route("/trips/<trip_id>/exception-overflow-scan")
def trip_exception_overflow_scan(trip_id):
    return redirect(url_for("hub_ops.exception_overflow_scan", tripId=trip_id))


@hub_ops_bp.route("/exception-overflow-scan", methods=["GET", "POST"])
def exception_overflow_scan():
    trip_id = (request.args.get("tripId") or request.form.get("tripId") or "").strip()
    load_unit_id = (request.args.get("loadUnitId") or request.form.get("loadUnitId") or "").strip()
    detail = hub_ops_svc.get_exception_overflow_scan_context(trip_id=trip_id or None, load_unit_id=load_unit_id or None)

    form_data = {
        "tripId": trip_id,
        "loadUnitId": load_unit_id,
        "operatorName": "",
        "operatorCode": "",
        "deviceCode": "",
        "scanCode": detail["prefill_load_unit"].get("loadUnitCode") if detail.get("prefill_load_unit") else "",
        "diversionAction": "SEND_TO_EXCEPTION",
        "reasonCode": "OTHER",
        "createExceptionCase": False,
        "linkExceptionCaseCode": "",
        "caseSummary": "",
        "caseDetails": "",
        "overflowBinId": "",
        "actionNotes": "",
    }
    feedback = None
    exception_case_id = None

    if request.method == "POST":
        values = request.form.to_dict()
        form_data.update(
            {
                "tripId": values.get("tripId", "").strip(),
                "loadUnitId": values.get("loadUnitId", "").strip(),
                "operatorName": values.get("operatorName", "").strip(),
                "operatorCode": values.get("operatorCode", "").strip(),
                "deviceCode": values.get("deviceCode", "").strip(),
                "scanCode": values.get("scanCode", "").strip().upper(),
                "diversionAction": values.get("diversionAction", "SEND_TO_EXCEPTION").strip().upper(),
                "reasonCode": values.get("reasonCode", "OTHER").strip().upper(),
                "createExceptionCase": values.get("createExceptionCase") in ("1", "true", "on", "yes"),
                "linkExceptionCaseCode": values.get("linkExceptionCaseCode", "").strip().upper(),
                "caseSummary": values.get("caseSummary", "").strip(),
                "caseDetails": values.get("caseDetails", "").strip(),
                "overflowBinId": values.get("overflowBinId", "").strip(),
                "actionNotes": values.get("actionNotes", "").strip(),
            }
        )
        try:
            feedback = hub_ops_svc.process_exception_overflow_scan(values)
            exception_case_id = feedback.get("exceptionCaseId")
            form_data["scanCode"] = ""
            form_data["loadUnitId"] = str((feedback.get("loadUnit") or {}).get("_id") or form_data.get("loadUnitId") or "")
        except ValidationError as exc:
            feedback = {
                "level": HandlingEventResultStatus.FAILED.value,
                "headline": "Action blocked",
                "message": str(exc),
                "scannedCode": form_data.get("scanCode") or None,
                "loadUnit": None,
            }

        detail = hub_ops_svc.get_exception_overflow_scan_context(
            trip_id=form_data.get("tripId") or None,
            load_unit_id=form_data.get("loadUnitId") or None,
        )

    return render_template(
        "hub_ops/exception_overflow_scan.html",
        trip=detail.get("trip"),
        prefill_load_unit=detail.get("prefill_load_unit"),
        overflow_bins=detail.get("overflow_bins") or [],
        recent_events=detail.get("recent_events") or [],
        summary=detail.get("summary") or {},
        form_data=form_data,
        feedback=feedback,
        exception_case_id=exception_case_id,
        action_values=hub_ops_svc.EXCEPTION_OVERFLOW_ACTIONS,
        reason_values=hub_ops_svc.EXCEPTION_OVERFLOW_REASONS,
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

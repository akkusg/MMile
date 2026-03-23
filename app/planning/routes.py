from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.planning import cycle_services as cycle_svc
from app.planning import trip_plan_services as tp_svc
from app.network import services as facility_svc
from app.extensions import get_db
from app.common.validators import ValidationError
from app.common.enums import (
    PlanningCycleType, PlanningCycleStatus,
    TripPlanStatus, ServiceStrategy,
)

planning_bp = Blueprint("planning", __name__, template_folder="templates")

_CYCLE_TYPES    = list(PlanningCycleType)
_CYCLE_STATUSES = list(PlanningCycleStatus)
_TP_STATUSES    = list(TripPlanStatus)
_STRATEGIES     = list(ServiceStrategy)


# ──────────────────────────────────────────────────────────────
# Index redirect
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/")
def index():
    return redirect(url_for("planning.cycle_list"))


# ──────────────────────────────────────────────────────────────
# Planning cycle list
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/")
def cycle_list():
    status_filter = request.args.get("status") or None
    cycles = cycle_svc.list_cycles(status_filter=status_filter)
    return render_template(
        "planning/cycles/list.html",
        cycles=cycles,
        cycle_statuses=_CYCLE_STATUSES,
        status_filter=status_filter,
    )


# ──────────────────────────────────────────────────────────────
# Create planning cycle
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/new", methods=["GET", "POST"])
def cycle_new():
    form_data = {}
    active_facilities = facility_svc.list_facilities(show_inactive=False)

    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            cycle_id = cycle_svc.create_cycle(form_data)
            flash("Planning cycle created.", "success")
            return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "planning/cycles/form.html",
        cycle=None,
        form_data=form_data,
        cycle_types=_CYCLE_TYPES,
        cycle_statuses=_CYCLE_STATUSES,
        active_facilities=active_facilities,
        action_url=url_for("planning.cycle_new"),
    )


# ──────────────────────────────────────────────────────────────
# Planning cycle detail
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/<cycle_id>")
def cycle_detail(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))
    trip_plans = tp_svc.list_trip_plans(cycle_id)
    return render_template(
        "planning/cycles/detail.html",
        cycle=cycle,
        trip_plans=trip_plans,
    )


@planning_bp.route("/cycles/<cycle_id>/board")
def cycle_board(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    filters = {
        "originFacilityId": request.args.get("originFacilityId", "").strip(),
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
        "status": request.args.get("status", "").strip(),
        "serviceStrategy": request.args.get("serviceStrategy", "").strip(),
    }
    sort_by = request.args.get("sortBy", "plannedDepartureAt").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    all_cycle_plans = tp_svc.list_trip_plans(cycle_id)
    board_plans = tp_svc.list_trip_plans_for_board(
        cycle_id,
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        status=filters["status"] or None,
        service_strategy=filters["serviceStrategy"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    from app.dispatch import services as dispatch_svc
    trips_by_plan = dispatch_svc.get_trips_by_trip_plan_ids([str(p.get("_id")) for p in board_plans])
    for p in board_plans:
        p["_trip"] = trips_by_plan.get(str(p.get("_id")))

    origin_options = {}
    destination_options = {}
    for p in all_cycle_plans:
        if p.get("_originFacility"):
            f = p["_originFacility"]
            origin_options[str(f["_id"])] = f
        if p.get("_destinationFacility"):
            f = p["_destinationFacility"]
            destination_options[str(f["_id"])] = f

    status_counts = {}
    total_planned_parcels = 0
    low_load_threshold = 0.70
    low_load_count = 0
    for p in all_cycle_plans:
        st = p.get("status") or "UNKNOWN"
        status_counts[st] = status_counts.get(st, 0) + 1
        total_planned_parcels += p.get("plannedParcelCount") or 0
        lf = p.get("targetLoadFactor")
        if lf is not None and lf < low_load_threshold:
            low_load_count += 1

    summary = {
        "total_trip_plans": len(all_cycle_plans),
        "status_counts": status_counts,
        "total_planned_parcels": total_planned_parcels,
        "draft_count": status_counts.get("DRAFT", 0),
        "approved_published_count": status_counts.get("APPROVED", 0) + status_counts.get("PUBLISHED", 0),
        "low_load_count": low_load_count,
        "low_load_threshold": low_load_threshold,
    }

    return render_template(
        "planning/cycles/board.html",
        cycle=cycle,
        trip_plans=board_plans,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        cycle_summary=summary,
        origin_options=sorted(origin_options.values(), key=lambda x: x.get("facilityCode", "")),
        destination_options=sorted(destination_options.values(), key=lambda x: x.get("facilityCode", "")),
        tp_statuses=_TP_STATUSES,
        strategies=_STRATEGIES,
    )


# ──────────────────────────────────────────────────────────────
# Edit planning cycle
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/<cycle_id>/edit", methods=["GET", "POST"])
def cycle_edit(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    active_facilities = facility_svc.list_facilities(show_inactive=False)

    form_data = {}
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            cycle_svc.update_cycle(cycle_id, form_data)
            flash("Planning cycle updated.", "success")
            return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))
        except ValidationError as e:
            flash(str(e), "danger")
    else:
        form_data = {
            "cycleCode":       cycle.get("cycleCode", ""),
            "cycleType":       cycle.get("cycleType", ""),
            "planningDate":    cycle["planningDate"].strftime("%Y-%m-%d") if cycle.get("planningDate") else "",
            "scopeFacilityId": str(cycle.get("scopeFacilityId", "") or ""),
            "status":          cycle.get("status", ""),
            "createdBy":       cycle.get("createdBy", "") or "",
            "approvedBy":      cycle.get("approvedBy", "") or "",
            "notes":           cycle.get("notes", "") or "",
        }

    return render_template(
        "planning/cycles/form.html",
        cycle=cycle,
        form_data=form_data,
        cycle_types=_CYCLE_TYPES,
        cycle_statuses=_CYCLE_STATUSES,
        active_facilities=active_facilities,
        action_url=url_for("planning.cycle_edit", cycle_id=cycle_id),
    )


# ──────────────────────────────────────────────────────────────
# Create trip plan
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/<cycle_id>/trip-plans/new", methods=["GET", "POST"])
def trip_plan_new(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    active_lanes, _ = _load_lanes_with_facilities()
    form_data = {"planningCycleId": cycle_id, "status": "DRAFT"}

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["planningCycleId"] = cycle_id
        try:
            plan_id = tp_svc.create_trip_plan(form_data)
            flash("Trip plan created.", "success")
            return redirect(url_for("planning.trip_plan_detail", cycle_id=cycle_id, plan_id=plan_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "planning/trip_plans/form.html",
        cycle=cycle,
        plan=None,
        form_data=form_data,
        active_lanes=active_lanes,
        tp_statuses=_TP_STATUSES,
        strategies=_STRATEGIES,
        action_url=url_for("planning.trip_plan_new", cycle_id=cycle_id),
    )


# ──────────────────────────────────────────────────────────────
# Trip plan detail
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/<cycle_id>/trip-plans/<plan_id>")
def trip_plan_detail(cycle_id, plan_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    plan = tp_svc.get_trip_plan(plan_id)
    if cycle is None or plan is None:
        flash("Trip plan not found.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    from app.dispatch import services as dispatch_svc
    trip = dispatch_svc.get_trip_by_trip_plan_id(plan_id)

    return render_template(
        "planning/trip_plans/detail.html",
        cycle=cycle,
        plan=plan,
        trip=trip,
    )


# ──────────────────────────────────────────────────────────────
# Edit trip plan
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/cycles/<cycle_id>/trip-plans/<plan_id>/edit", methods=["GET", "POST"])
def trip_plan_edit(cycle_id, plan_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    plan = tp_svc.get_trip_plan(plan_id)
    if cycle is None or plan is None:
        flash("Trip plan not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    active_lanes, _ = _load_lanes_with_facilities()

    form_data = {}
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["planningCycleId"] = cycle_id
        try:
            tp_svc.update_trip_plan(plan_id, form_data)
            flash("Trip plan updated.", "success")
            return redirect(url_for("planning.trip_plan_detail", cycle_id=cycle_id, plan_id=plan_id))
        except ValidationError as e:
            flash(str(e), "danger")
    else:
        def _fmt_dt(val):
            if not val:
                return ""
            if hasattr(val, "strftime"):
                return val.strftime("%Y-%m-%dT%H:%M")
            return str(val)[:16]

        form_data = {
            "tripPlanCode":           plan.get("tripPlanCode", ""),
            "planningCycleId":        cycle_id,
            "laneId":                 str(plan.get("laneId", "") or ""),
            "originFacilityId":       str(plan.get("originFacilityId", "") or ""),
            "destinationFacilityId":  str(plan.get("destinationFacilityId", "") or ""),
            "plannedDepartureAt":     _fmt_dt(plan.get("plannedDepartureAt")),
            "plannedArrivalAt":       _fmt_dt(plan.get("plannedArrivalAt")),
            "requiredArrivalWaveCode": plan.get("requiredArrivalWaveCode", "") or "",
            "vehicleTypeName":        plan.get("vehicleTypeName", "") or "",
            "serviceStrategy":        plan.get("serviceStrategy", ""),
            "plannedWeightKg":        "" if plan.get("plannedWeightKg") is None else plan["plannedWeightKg"],
            "plannedVolumeM3":        "" if plan.get("plannedVolumeM3") is None else plan["plannedVolumeM3"],
            "plannedLoadUnits":       "" if plan.get("plannedLoadUnits") is None else plan["plannedLoadUnits"],
            "plannedParcelCount":     "" if plan.get("plannedParcelCount") is None else plan["plannedParcelCount"],
            "targetLoadFactor":       "" if plan.get("targetLoadFactor") is None else plan["targetLoadFactor"],
            "status":                 plan.get("status", ""),
            "planningNotes":          plan.get("planningNotes", "") or "",
        }

    return render_template(
        "planning/trip_plans/form.html",
        cycle=cycle,
        plan=plan,
        form_data=form_data,
        active_lanes=active_lanes,
        tp_statuses=_TP_STATUSES,
        strategies=_STRATEGIES,
        action_url=url_for("planning.trip_plan_edit", cycle_id=cycle_id, plan_id=plan_id),
    )


# ──────────────────────────────────────────────────────────────
# Shared helpers
# ──────────────────────────────────────────────────────────────

def _load_lanes_with_facilities():
    db = get_db()
    active_lanes = list(db.lanes.find({"isActive": True}).sort("laneCode", 1))
    fac_ids = set()
    for lane in active_lanes:
        if lane.get("originFacilityId"):
            fac_ids.add(lane["originFacilityId"])
        if lane.get("destinationFacilityId"):
            fac_ids.add(lane["destinationFacilityId"])
    fac_map = {
        f["_id"]: f
        for f in db.facilities.find(
            {"_id": {"$in": list(fac_ids)}},
            {"facilityCode": 1, "name": 1},
        )
    } if fac_ids else {}
    for lane in active_lanes:
        lane["_originFacility"] = fac_map.get(lane.get("originFacilityId"))
        lane["_destinationFacility"] = fac_map.get(lane.get("destinationFacilityId"))
    return active_lanes, fac_map

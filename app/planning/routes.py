from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.planning import cycle_services as cycle_svc
from app.planning import operations_services as ops_svc
from app.planning import services as planning_svc
from app.planning import trip_plan_services as tp_svc
from app.economics import services as economics_svc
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
_RUN_SCOPE_TYPES = ["NETWORK", "FACILITY", "LANE_GROUP"]
_RUN_EXECUTION_TYPES = ["SCHEDULED", "MANUAL", "REPLAN", "RECOVERY"]
_FREEZE_STATES = ["OPEN", "APPROACHING_FREEZE", "FROZEN", "OVERRIDDEN"]


# ──────────────────────────────────────────────────────────────
# Index redirect
# ──────────────────────────────────────────────────────────────

@planning_bp.route("/")
def index():
    return redirect(url_for("planning.cycle_list"))


@planning_bp.route("/cadence/")
def cadence_overview():
    templates = ops_svc.list_plan_run_templates(active_only=True)
    calendar_rows = ops_svc.list_planning_calendar_rows(hours_ahead=48)
    upcoming_slots = ops_svc.list_upcoming_template_slots(hours_ahead=48)
    return render_template(
        "planning/cadence/index.html",
        templates=templates,
        calendar_rows=calendar_rows,
        upcoming_slots=upcoming_slots,
    )


@planning_bp.route("/templates/")
def template_list():
    templates = ops_svc.list_plan_run_templates(active_only=False)
    return render_template("planning/templates/list.html", templates=templates)


@planning_bp.route("/templates/new", methods=["GET", "POST"])
def template_new():
    form_data = {
        "scopeType": "NETWORK",
        "cycleType": PlanningCycleType.NIGHTLY.value,
        "runTime": "21:00",
        "dayOfWeekMask": [0, 1, 2, 3, 4, 5, 6],
        "freezeMinutesBeforeDeparture": 120,
        "includeForecastByDefault": True,
        "autoSuggestVehiclesByDefault": True,
        "splitPremiumByDefault": True,
        "adrStrictModeByDefault": False,
        "isActive": True,
    }
    facilities = facility_svc.list_facilities(show_inactive=False)

    if request.method == "POST":
        form_data = request.form.to_dict(flat=True)
        form_data["dayOfWeekMask"] = [int(d) for d in request.form.getlist("dayOfWeekMask") if d.isdigit()]
        form_data["includeForecastByDefault"] = "includeForecastByDefault" in request.form
        form_data["autoSuggestVehiclesByDefault"] = "autoSuggestVehiclesByDefault" in request.form
        form_data["splitPremiumByDefault"] = "splitPremiumByDefault" in request.form
        form_data["adrStrictModeByDefault"] = "adrStrictModeByDefault" in request.form
        form_data["isActive"] = "isActive" in request.form
        try:
            template_id = ops_svc.create_plan_run_template(form_data)
            flash("Plan run template created.", "success")
            return redirect(url_for("planning.template_detail", template_id=template_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "planning/templates/form.html",
        template=None,
        form_data=form_data,
        facilities=facilities,
        scope_types=_RUN_SCOPE_TYPES,
        cycle_types=_CYCLE_TYPES,
        action_url=url_for("planning.template_new"),
    )


@planning_bp.route("/templates/<template_id>")
def template_detail(template_id):
    template = ops_svc.get_plan_run_template(template_id)
    if template is None:
        flash("Plan run template not found.", "warning")
        return redirect(url_for("planning.template_list"))

    return render_template(
        "planning/templates/detail.html",
        template=template,
    )


@planning_bp.route("/templates/<template_id>/edit", methods=["GET", "POST"])
def template_edit(template_id):
    template = ops_svc.get_plan_run_template(template_id)
    if template is None:
        flash("Plan run template not found.", "warning")
        return redirect(url_for("planning.template_list"))

    facilities = facility_svc.list_facilities(show_inactive=False)
    if request.method == "POST":
        form_data = request.form.to_dict(flat=True)
        form_data["dayOfWeekMask"] = [int(d) for d in request.form.getlist("dayOfWeekMask") if d.isdigit()]
        form_data["includeForecastByDefault"] = "includeForecastByDefault" in request.form
        form_data["autoSuggestVehiclesByDefault"] = "autoSuggestVehiclesByDefault" in request.form
        form_data["splitPremiumByDefault"] = "splitPremiumByDefault" in request.form
        form_data["adrStrictModeByDefault"] = "adrStrictModeByDefault" in request.form
        form_data["isActive"] = "isActive" in request.form
        try:
            ops_svc.update_plan_run_template(template_id, form_data)
            flash("Plan run template updated.", "success")
            return redirect(url_for("planning.template_detail", template_id=template_id))
        except ValidationError as e:
            flash(str(e), "danger")
    else:
        form_data = {
            "templateCode": template.get("templateCode", ""),
            "name": template.get("name", ""),
            "scopeType": template.get("scopeType", "NETWORK"),
            "scopeFacilityId": str(template.get("scopeFacilityId") or ""),
            "laneTypeFilter": template.get("laneTypeFilter") or "",
            "cycleType": template.get("cycleType", PlanningCycleType.NIGHTLY.value),
            "runTime": template.get("runTime", "21:00"),
            "dayOfWeekMask": list(template.get("dayOfWeekMask") or []),
            "freezeMinutesBeforeDeparture": template.get("freezeMinutesBeforeDeparture", 0),
            "includeForecastByDefault": bool(template.get("includeForecastByDefault", True)),
            "autoSuggestVehiclesByDefault": bool(template.get("autoSuggestVehiclesByDefault", True)),
            "splitPremiumByDefault": bool(template.get("splitPremiumByDefault", True)),
            "adrStrictModeByDefault": bool(template.get("adrStrictModeByDefault", False)),
            "isActive": bool(template.get("isActive", True)),
        }

    return render_template(
        "planning/templates/form.html",
        template=template,
        form_data=form_data,
        facilities=facilities,
        scope_types=_RUN_SCOPE_TYPES,
        cycle_types=_CYCLE_TYPES,
        action_url=url_for("planning.template_edit", template_id=template_id),
    )


@planning_bp.route("/templates/<template_id>/create-run", methods=["POST"])
def template_create_run(template_id):
    mode = (request.form.get("mode") or "TODAY").strip().upper()
    try:
        result = ops_svc.create_plan_run_from_template(
            template_id,
            next_matching=(mode == "NEXT"),
        )
        flash(f"Plan Run {result['cycleCode']} created from template.", "success")
        return redirect(url_for("planning.cycle_detail", cycle_id=result["planRunId"]))
    except ValidationError as e:
        flash(str(e), "danger")
        return redirect(url_for("planning.template_detail", template_id=template_id))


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

    status_filter = (request.args.get("proposalStatus") or "").strip().upper()
    review_filter = (request.args.get("reviewFilter") or "").strip().lower()

    all_trip_plans = tp_svc.list_trip_plans(cycle_id)

    from app.dispatch import services as dispatch_svc
    trips_by_plan = dispatch_svc.get_trips_by_trip_plan_ids([str(p.get("_id")) for p in all_trip_plans])

    converted_trips = []

    for plan in all_trip_plans:
        plan["_trip"] = trips_by_plan.get(str(plan.get("_id")))
        plan["_reviewState"] = tp_svc.get_review_action_state(plan)
        if plan.get("_trip"):
            converted_trips.append(plan["_trip"])

    dispatch_svc.attach_trip_vehicle_context(converted_trips)

    filtered_plans = all_trip_plans
    if status_filter:
        filtered_plans = [p for p in filtered_plans if str(p.get("status") or "") == status_filter]

    if review_filter:
        if review_filter == "reviewable":
            filtered_plans = [p for p in filtered_plans if p.get("_reviewState", {}).get("canApprove")]
        elif review_filter == "approved_pending_conversion":
            filtered_plans = [
                p for p in filtered_plans
                if str(p.get("status") or "") == TripPlanStatus.APPROVED.value and not p.get("_trip")
            ]
        elif review_filter == "converted":
            filtered_plans = [
                p for p in filtered_plans
                if str(p.get("status") or "") == TripPlanStatus.CONVERTED.value or p.get("_trip")
            ]
        elif review_filter == "needs_attention":
            filtered_plans = [p for p in filtered_plans if _trip_plan_needs_attention(p)]
        elif review_filter == "converted_only":
            filtered_plans = [p for p in filtered_plans if p.get("_trip")]
        elif review_filter == "reserved_only":
            filtered_plans = [
                p for p in filtered_plans
                if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") in {"RESERVED", "CONFIRMED"}
            ]
        elif review_filter == "uncovered_only":
            filtered_plans = [
                p for p in filtered_plans
                if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") in {"NO_VEHICLE", "SUGGESTED"}
            ]
        elif review_filter == "conflict_only":
            filtered_plans = [
                p for p in filtered_plans
                if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") == "CONFLICT"
            ]

    generation_summary = planning_svc.summarize_generation_for_cycle(cycle)
    review_summary = planning_svc.build_cycle_review_summary(all_trip_plans)
    calibration_context = planning_svc.get_cycle_calibration_context(cycle_id)
    recent_scenarios = planning_svc.list_cycle_scenarios(cycle_id, limit=5)
    source_template = None
    if cycle.get("sourceTemplateId"):
        source_template = ops_svc.get_plan_run_template(str(cycle.get("sourceTemplateId")))
    freeze_state = ops_svc.get_plan_run_freeze_state(cycle_id)
    execution_history = ops_svc.list_plan_run_executions(cycle_id, limit=8)
    change_logs = ops_svc.list_plan_run_change_logs(cycle_id, limit=24)
    intervention_summary = ops_svc.get_plan_run_intervention_summary(cycle_id)
    review_summary.update({
        "totalProposalCount": len(all_trip_plans),
        "reviewableCount": sum(1 for p in all_trip_plans if p.get("_reviewState", {}).get("canApprove")),
        "approvedCount": sum(1 for p in all_trip_plans if str(p.get("status") or "") == TripPlanStatus.APPROVED.value),
        "rejectedCount": sum(1 for p in all_trip_plans if str(p.get("status") or "") == TripPlanStatus.REJECTED.value),
        "convertedCount": sum(
            1
            for p in all_trip_plans
            if str(p.get("status") or "") == TripPlanStatus.CONVERTED.value or p.get("_trip")
        ),
        "reservedTripsCount": sum(
            1
            for p in all_trip_plans
            if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") == "RESERVED"
        ),
        "confirmedTripsCount": sum(
            1
            for p in all_trip_plans
            if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") == "CONFIRMED"
        ),
        "uncoveredTripsCount": sum(
            1
            for p in all_trip_plans
            if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") in {"NO_VEHICLE", "SUGGESTED"}
        ),
        "conflictTripsCount": sum(
            1
            for p in all_trip_plans
            if p.get("_trip") and str(p["_trip"].get("_vehicleCommitmentState") or "") == "CONFLICT"
        ),
        "readyForOpsCount": sum(
            1
            for p in all_trip_plans
            if p.get("_trip") and str(p["_trip"].get("opsHandoffStatus") or "NOT_READY") in {"READY_FOR_OPS", "HANDED_OVER"}
        ),
        "needsAttentionCount": sum(1 for p in all_trip_plans if _trip_plan_needs_attention(p)),
    })
    economics_tradeoff = economics_svc.build_cycle_tradeoff_view(
        cycle_id,
        trip_plans=all_trip_plans,
        trips_by_plan=trips_by_plan,
    )

    return render_template(
        "planning/cycles/detail.html",
        cycle=cycle,
        trip_plans=filtered_plans,
        generation_summary=generation_summary,
        review_summary=review_summary,
        source_template=source_template,
        freeze_state=freeze_state,
        execution_history=execution_history,
        change_logs=change_logs,
        intervention_summary=intervention_summary,
        calibration_context=calibration_context,
        recent_scenarios=recent_scenarios,
        filters={
            "proposalStatus": status_filter,
            "reviewFilter": review_filter,
        },
        proposal_statuses=_TP_STATUSES,
        economics_tradeoff=economics_tradeoff,
    )


@planning_bp.route("/cycles/<cycle_id>/feedback")
def cycle_feedback(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    filters = {
        "demandAccuracyStatus": (request.args.get("demandAccuracyStatus") or "").strip().upper(),
        "executionOutcomeStatus": (request.args.get("executionOutcomeStatus") or "").strip().upper(),
        "issueFlag": (request.args.get("issueFlag") or "").strip().lower(),
    }

    feedback = planning_svc.build_cycle_feedback(cycle_id, raw_filters=filters, persist_snapshot=True)
    calibration_context = planning_svc.get_cycle_calibration_context(cycle_id)
    recent_scenarios = planning_svc.list_cycle_scenarios(cycle_id, limit=6)
    return render_template(
        "planning/cycles/feedback.html",
        cycle=cycle,
        feedback=feedback,
        calibration_context=calibration_context,
        recent_scenarios=recent_scenarios,
    )


@planning_bp.route("/cycles/<cycle_id>/scenario", methods=["GET", "POST"])
def cycle_scenario(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    result = None
    form_data = {
        "scenarioType": "FORECAST_OVERRIDE",
        "includeForecastUplift": "1",
        "splitPremiumSeparately": "",
        "adrStrictMode": "",
        "upliftFactorOverride": "",
        "vehicleAvailabilityReductionPct": "",
        "capacityFactor": "",
    }
    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            result = planning_svc.run_cycle_scenario(
                cycle_id,
                raw_input=request.form.to_dict(),
                persist=True,
            )
            flash("Scenario run completed.", "success")
        except ValidationError as e:
            flash(str(e), "danger")

    recent_scenarios = planning_svc.list_cycle_scenarios(cycle_id, limit=8)
    return render_template(
        "planning/cycles/scenario.html",
        cycle=cycle,
        form_data=form_data,
        result=result,
        recent_scenarios=recent_scenarios,
        scenario_types=[
            "FORECAST_OVERRIDE",
            "VEHICLE_SHORTAGE",
            "PREMIUM_SPLIT",
            "ADR_STRICT",
            "CAPACITY_TIGHTENED",
            "CAPACITY_RELAXED",
        ],
    )


@planning_bp.route("/calibration/")
def calibration_list():
    profiles = planning_svc.list_forecast_calibration_profiles(refresh=True)
    return render_template(
        "planning/calibration/list.html",
        profiles=profiles,
        day_labels=["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    )


@planning_bp.route("/calibration/<profile_id>/review", methods=["POST"])
def calibration_review(profile_id):
    decision = (request.form.get("decision") or "").strip().upper()
    try:
        planning_svc.review_forecast_calibration_profile(profile_id, decision=decision)
        flash("Calibration review saved.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("planning.calibration_list"))


@planning_bp.route("/cycles/<cycle_id>/generate-proposals", methods=["POST"])
def cycle_generate_proposals(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    try:
        result = ops_svc.run_plan_generation_with_execution(
            cycle_id,
            raw_generation_options=request.form.to_dict(),
            execution_type=request.form.get("executionType") or "MANUAL",
            reason=request.form.get("reason") or None,
            allow_freeze_override=(request.form.get("allowFreezeOverride") == "1"),
        )
        summary = result["summary"]
        change_summary = result.get("changeSummary") or {}
        flash(
            (
                f"Generated {summary['createdProposalCount']} Trip Proposals "
                f"from known demand (replaced {summary['removedProposalCount']}, "
                f"kept {summary['lockedExistingCount']} locked)."
            ),
            "success",
        )
        if change_summary:
            flash(
                (
                    f"Change summary: +{change_summary.get('proposalAddedCount', 0)} added, "
                    f"-{change_summary.get('proposalCancelledCount', 0)} cancelled, "
                    f"vehicle suggestions changed {change_summary.get('vehicleSuggestionChangedCount', 0)}."
                ),
                "info",
            )
        if summary.get("warnings"):
            flash("; ".join(summary["warnings"][:3]), "warning")
    except ValidationError as e:
        flash(str(e), "danger")

    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))


@planning_bp.route("/cycles/<cycle_id>/trip-actions", methods=["POST"])
def cycle_trip_bulk_actions(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    freeze_state = ops_svc.get_plan_run_freeze_state(cycle_id)
    if freeze_state.get("state") == "FROZEN" and request.form.get("allowFreezeOverride") != "1":
        flash("Plan Run is frozen. Use override reason on Plan Run detail to continue.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    action = (request.form.get("action") or "").strip().lower()
    allowed_actions = {"reserve_suggested", "confirm_reservations"}
    if action not in allowed_actions:
        flash("Select a valid trip action.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    plan_ids = [plan_id for plan_id in request.form.getlist("planIds") if plan_id]
    if not plan_ids:
        flash("Select at least one Trip Proposal.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    from app.dispatch import services as dispatch_svc

    succeeded = 0
    failures = []
    for plan_id in plan_ids:
        plan = tp_svc.get_trip_plan(plan_id)
        if not plan:
            failures.append(f"{plan_id}: proposal not found")
            continue
        if str(plan.get("planningCycleId") or "") != str(cycle.get("_id")):
            failures.append(f"{plan.get('tripPlanCode', plan_id)}: wrong cycle")
            continue

        trip = dispatch_svc.get_trip_by_trip_plan_id(plan_id)
        if not trip:
            failures.append(f"{plan.get('tripPlanCode', plan_id)}: no converted trip")
            continue

        try:
            if action == "reserve_suggested":
                dispatch_svc.reserve_trip_vehicle(str(trip["_id"]), use_suggested=True)
            else:
                dispatch_svc.confirm_trip_vehicle_reservation(str(trip["_id"]))
            succeeded += 1
        except ValidationError as e:
            failures.append(f"{plan.get('tripPlanCode', plan_id)}: {e}")

    if succeeded:
        flash(f"Trip action completed on {succeeded} trip(s).", "success")
    if failures:
        flash("; ".join(failures[:5]), "warning")

    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))


@planning_bp.route("/cycles/<cycle_id>/replan", methods=["POST"])
def cycle_replan(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    reason = (request.form.get("reason") or "").strip()
    if not reason:
        flash("Replan reason is required.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    options = request.form.to_dict()
    options["executionType"] = "REPLAN"
    try:
        result = ops_svc.run_plan_generation_with_execution(
            cycle_id,
            raw_generation_options=options,
            execution_type="REPLAN",
            reason=reason,
            allow_freeze_override=(request.form.get("allowFreezeOverride") == "1"),
        )
        cs = result.get("changeSummary") or {}
        flash(
            (
                f"Replan completed. Added {cs.get('proposalAddedCount', 0)}, "
                f"cancelled {cs.get('proposalCancelledCount', 0)}, "
                f"vehicle suggestion changes {cs.get('vehicleSuggestionChangedCount', 0)}."
            ),
            "success",
        )
    except ValidationError as e:
        flash(str(e), "danger")

    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))


@planning_bp.route("/cycles/<cycle_id>/freeze-override", methods=["POST"])
def cycle_freeze_override(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    reason = (request.form.get("reason") or "").strip()
    minutes = request.form.get("minutes") or "45"
    try:
        ops_svc.apply_freeze_override(cycle_id, reason=reason, minutes=int(minutes))
        flash("Freeze override applied.", "success")
    except (ValidationError, ValueError) as e:
        flash(str(e), "danger")

    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))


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
    generation_explanation = planning_svc.build_trip_plan_explanation(plan)
    trip_feedback = planning_svc.build_trip_feedback_for_plan(plan, trip)
    cost_estimate = economics_svc.build_trip_cost_estimate(plan, trip=trip, feedback_row=trip_feedback)

    return render_template(
        "planning/trip_plans/detail.html",
        cycle=cycle,
        plan=plan,
        trip=trip,
        generation_explanation=generation_explanation,
        trip_feedback=trip_feedback,
        cost_estimate=cost_estimate,
        review_action_state=tp_svc.get_review_action_state(plan),
        review_history=list(plan.get("reviewHistory") or []),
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

    edit_locked = not tp_svc.is_trip_plan_editable(plan)

    active_lanes, _ = _load_lanes_with_facilities()

    form_data = {}
    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["planningCycleId"] = cycle_id
        try:
            tp_svc.update_trip_plan(plan_id, form_data)
            ops_svc.log_plan_change(
                plan_run_id=cycle_id,
                change_type="PLANNER_OVERRIDE",
                changed_entity_type="TripPlan",
                changed_entity_id=plan_id,
                old_value_summary={"status": plan.get("status")},
                new_value_summary={"status": "PLANNER_ADJUSTED"},
                reason="Manual planner edit",
            )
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
        edit_locked=edit_locked,
        active_lanes=active_lanes,
        tp_statuses=_TP_STATUSES,
        strategies=_STRATEGIES,
        action_url=url_for("planning.trip_plan_edit", cycle_id=cycle_id, plan_id=plan_id),
    )


@planning_bp.route("/cycles/<cycle_id>/trip-plans/<plan_id>/review-action", methods=["POST"])
def trip_plan_review_action(cycle_id, plan_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    plan = tp_svc.get_trip_plan(plan_id)
    if cycle is None or plan is None:
        flash("Trip proposal not found.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    if str(plan.get("planningCycleId") or "") != str(cycle.get("_id")):
        flash("Trip proposal does not belong to this Plan Run.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    action = (request.form.get("action") or "").strip().lower()
    note = request.form.get("note") or ""
    redirect_to_trip = str(request.form.get("redirectToTrip") or "") == "1"

    freeze_state = ops_svc.get_plan_run_freeze_state(cycle_id)
    if freeze_state.get("state") == "FROZEN" and action in {"reject", "send_back"}:
        flash("Plan Run is frozen. Rejection/send-back requires freeze override first.", "warning")
        return redirect(url_for("planning.trip_plan_detail", cycle_id=cycle_id, plan_id=plan_id))

    try:
        if action == "convert":
            result = tp_svc.convert_trip_plan_to_trip(
                plan_id,
                trip_code=request.form.get("tripCode") or None,
            )
            ops_svc.log_plan_change(
                plan_run_id=cycle_id,
                change_type="PLANNER_OVERRIDE",
                changed_entity_type="TripPlan",
                changed_entity_id=plan_id,
                old_value_summary={"status": plan.get("status")},
                new_value_summary={"status": "CONVERTED", "tripId": result.get("tripId")},
                reason=(note or "Converted to trip").strip(),
            )
            flash(
                f"Trip proposal converted to trip {result['tripCode']}.",
                "success",
            )
            if redirect_to_trip:
                return redirect(url_for("dispatch.trip_detail", trip_id=result["tripId"]))
        else:
            tp_svc.apply_review_action(plan_id, action=action, note=note)
            ops_svc.log_plan_change(
                plan_run_id=cycle_id,
                change_type="PLANNER_OVERRIDE",
                changed_entity_type="TripPlan",
                changed_entity_id=plan_id,
                old_value_summary={"status": plan.get("status")},
                new_value_summary={"status": action.upper()},
                reason=(note or "Review action").strip(),
            )
            flash("Trip proposal review action applied.", "success")
    except ValidationError as e:
        flash(str(e), "danger")

    next_url = (request.form.get("next") or "").strip()
    if next_url:
        return redirect(next_url)
    return redirect(url_for("planning.trip_plan_detail", cycle_id=cycle_id, plan_id=plan_id))


@planning_bp.route("/cycles/<cycle_id>/trip-plans/bulk-review-action", methods=["POST"])
def trip_plan_bulk_review_action(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    action = (request.form.get("action") or "").strip().lower()
    allowed_actions = {"approve", "send_back", "reject", "convert"}
    if action not in allowed_actions:
        flash("Select a valid bulk action.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    note = request.form.get("note") or ""
    selected_ids = [pid for pid in request.form.getlist("planIds") if pid]
    if not selected_ids:
        flash("Select at least one Trip Proposal for bulk action.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    freeze_state = ops_svc.get_plan_run_freeze_state(cycle_id)
    if freeze_state.get("state") == "FROZEN" and action in {"reject", "send_back"}:
        flash("Plan Run is frozen. Reject/send-back bulk action requires override.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    succeeded = 0
    failures = []
    for plan_id in selected_ids:
        plan = tp_svc.get_trip_plan(plan_id)
        if not plan:
            failures.append(f"{plan_id}: proposal not found")
            continue
        if str(plan.get("planningCycleId") or "") != str(cycle.get("_id")):
            failures.append(f"{plan.get('tripPlanCode', plan_id)}: wrong cycle")
            continue

        try:
            if action == "convert":
                tp_svc.convert_trip_plan_to_trip(plan_id)
            else:
                tp_svc.apply_review_action(plan_id, action=action, note=note)
            ops_svc.log_plan_change(
                plan_run_id=cycle_id,
                change_type="PLANNER_OVERRIDE",
                changed_entity_type="TripPlan",
                changed_entity_id=plan_id,
                old_value_summary={"status": plan.get("status")},
                new_value_summary={"status": action.upper()},
                reason=(note or "Bulk planner action").strip(),
            )
            succeeded += 1
        except ValidationError as e:
            failures.append(f"{plan.get('tripPlanCode', plan_id)}: {e}")

    if succeeded:
        flash(f"Bulk action completed on {succeeded} proposal(s).", "success")
    if failures:
        flash("; ".join(failures[:5]), "warning")

    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))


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


def _trip_plan_needs_attention(plan: dict) -> bool:
    if plan.get("compatibilityStatus") in {"WARNING", "BLOCKED"}:
        return True
    if plan.get("vehiclePlanningStatus") == "SHORTAGE":
        return True
    if plan.get("laneResolvedFlag") is False:
        return True
    return False


@planning_bp.route("/cycles/<cycle_id>/status", methods=["POST"])
def cycle_update_status(cycle_id):
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        flash("Planning cycle not found.", "warning")
        return redirect(url_for("planning.cycle_list"))

    target_status = (request.form.get("status") or "").strip().upper()
    allowed = {
        "DRAFT",
        "GENERATED",
        "UNDER_REVIEW",
        "APPROVED",
        "PARTIALLY_RELEASED",
        "RELEASED",
        "FROZEN",
        "CLOSED",
        "CANCELLED",
    }
    if target_status not in allowed:
        flash("Invalid plan run status.", "warning")
        return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

    db = get_db()
    db.planning_cycles.update_one(
        {"_id": cycle["_id"]},
        {"$set": {"status": target_status, "updatedAt": planning_svc.utcnow()}},
    )
    try:
        ops_svc.log_plan_change(
            plan_run_id=cycle_id,
            change_type="PLANNER_OVERRIDE",
            changed_entity_type="PlanningCycle",
            changed_entity_id=cycle_id,
            old_value_summary={"status": cycle.get("status")},
            new_value_summary={"status": target_status},
            reason=(request.form.get("reason") or "Status progression update").strip(),
        )
    except ValidationError:
        pass

    flash("Plan run status updated.", "success")
    return redirect(url_for("planning.cycle_detail", cycle_id=cycle_id))

from __future__ import annotations

from collections import defaultdict
from datetime import datetime

from bson import ObjectId

from app.common.enums import (
    ExceptionSeverity,
    ExceptionState,
    LiveExecutionStatus,
    ReconciliationStatus,
    TripReadinessStatus,
    TripState,
)
from app.extensions import get_db
from app.dispatch import services as dispatch_svc
from app.planning import operations_services as planning_ops_svc
from app.recovery_actions import services as recovery_svc
from app.common.validators import ValidationError

ACTIVE_TRIP_STATES = {
    TripState.PLANNED.value,
    TripState.ASSIGNED.value,
    TripState.LOADING.value,
    TripState.LOADED.value,
    TripState.READY_TO_DISPATCH.value,
    TripState.DISPATCHED.value,
    TripState.IN_TRANSIT.value,
    TripState.ARRIVED.value,
    TripState.AWAITING_DOCK.value,
    TripState.UNLOADING.value,
    TripState.EXCEPTION.value,
}

TRANSIT_STATES = {
    TripState.DISPATCHED.value,
    TripState.IN_TRANSIT.value,
}

OUTBOUND_ACTIVE_STATES = {
    TripState.PLANNED.value,
    TripState.ASSIGNED.value,
    TripState.LOADING.value,
    TripState.LOADED.value,
    TripState.READY_TO_DISPATCH.value,
    TripState.DISPATCHED.value,
}

INBOUND_ACTIVE_STATES = {
    TripState.IN_TRANSIT.value,
    TripState.ARRIVED.value,
    TripState.AWAITING_DOCK.value,
    TripState.UNLOADING.value,
}

AT_RISK_LIVE_STATUSES = {
    LiveExecutionStatus.AT_RISK.value,
    LiveExecutionStatus.SEVERELY_DELAYED.value,
    LiveExecutionStatus.OFF_ROUTE.value,
    LiveExecutionStatus.STOPPED_UNEXPECTEDLY.value,
    LiveExecutionStatus.RECOVERY_IN_PROGRESS.value,
}

DELAYED_LIVE_STATUSES = {
    LiveExecutionStatus.AT_RISK.value,
    LiveExecutionStatus.SEVERELY_DELAYED.value,
}

ACTIVE_EXCEPTION_STATUSES = {
    ExceptionState.OPEN.value,
    ExceptionState.ANALYZING.value,
    ExceptionState.RECOMMENDATION_READY.value,
    ExceptionState.APPROVED.value,
    ExceptionState.IN_PROGRESS.value,
    ExceptionState.ESCALATED.value,
}

RISK_ORDER = {
    "NONE": 0,
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}


def build_control_tower_view(raw_filters: dict | None = None) -> dict:
    filters = _normalize_filters(raw_filters or {})
    db = get_db()

    trips = _load_base_trips(db)
    if not trips:
        empty_recovery = recovery_svc.get_recovery_effectiveness_snapshot(limit_patterns=6)
        return {
            "lastUpdated": datetime.utcnow(),
            "summary": _empty_summary(),
            "tripRows": [],
            "facilityRows": [],
            "laneRows": [],
            "recoveryEffectiveness": empty_recovery,
            "recoveryInsights": _build_recovery_insights(empty_recovery, [], []),
            "filters": filters,
            "options": _build_filter_options([]),
            "riskLegend": ["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"],
            "stressLegend": ["NORMAL", "WATCH", "STRESSED", "CRITICAL"],
        }

    dispatch_svc._attach_refs(trips)
    dispatch_svc.attach_trip_vehicle_context(trips)

    trip_ids = [t.get("_id") for t in trips if t.get("_id")]
    plan_ids = [t.get("tripPlanId") for t in trips if t.get("tripPlanId")]
    lane_ids = [t.get("laneId") for t in trips if t.get("laneId")]

    plan_map = _load_plan_map(db, plan_ids)
    checks_by_trip = _index_by_oid(
        db.trip_execution_checks.find({"tripId": {"$in": trip_ids}}),
        "tripId",
    )
    rec_by_trip = _index_by_oid(
        db.trip_reconciliations.find({"tripId": {"$in": trip_ids}}),
        "tripId",
    )
    latest_pos_by_trip = _load_latest_positions(db, trip_ids)
    gate_by_trip = _index_by_oid(
        db.gate_assignments.find({"tripId": {"$in": trip_ids}, "status": {"$ne": "CANCELLED"}}),
        "tripId",
    )
    ex_by_trip = _load_exception_summary_by_trip(db, trip_ids)
    handling_by_trip = _load_handling_summary_by_trip(db, trip_ids)
    lane_feedback_by_lane = _load_lane_feedback_snapshot_summary(db, lane_ids)
    recovery_counts = recovery_svc.get_open_counts_by_dimension(
        trip_ids=trip_ids,
        facility_ids=[t.get("originFacilityId") for t in trips if t.get("originFacilityId")]
        + [t.get("destinationFacilityId") for t in trips if t.get("destinationFacilityId")],
        lane_ids=lane_ids,
    )

    freeze_cache: dict[str, dict] = {}
    trip_rows = []
    for trip in trips:
        row = _build_trip_row(
            trip,
            plan_map=plan_map,
            checks_by_trip=checks_by_trip,
            rec_by_trip=rec_by_trip,
            latest_pos_by_trip=latest_pos_by_trip,
            gate_by_trip=gate_by_trip,
            ex_by_trip=ex_by_trip,
            handling_by_trip=handling_by_trip,
            recovery_by_trip=recovery_counts.get("trip") or {},
            freeze_cache=freeze_cache,
        )
        trip_rows.append(row)

    filtered_rows = _filter_trip_rows(trip_rows, filters)
    sorted_rows = _sort_trip_rows(filtered_rows, filters)

    facility_rows = _build_facility_rows(db, trip_rows, recovery_counts.get("facility") or {})
    lane_rows = _build_lane_rows(trip_rows, lane_feedback_by_lane, recovery_counts.get("lane") or {})
    recovery_effectiveness = recovery_svc.get_recovery_effectiveness_snapshot(limit_patterns=6)
    recovery_insights = _build_recovery_insights(recovery_effectiveness, facility_rows, lane_rows)
    summary = _build_summary(
        db,
        trip_rows,
        facility_rows,
        recovery_counts.get("totalOpen") or 0,
        recovery_effectiveness,
    )

    return {
        "lastUpdated": datetime.utcnow(),
        "summary": summary,
        "tripRows": sorted_rows,
        "facilityRows": facility_rows,
        "laneRows": lane_rows,
        "recoveryEffectiveness": recovery_effectiveness,
        "recoveryInsights": recovery_insights,
        "filters": filters,
        "options": _build_filter_options(trip_rows),
        "riskLegend": ["NONE", "LOW", "MEDIUM", "HIGH", "CRITICAL"],
        "stressLegend": ["NORMAL", "WATCH", "STRESSED", "CRITICAL"],
    }


def build_dashboard_preview(limit: int = 5) -> dict:
    data = build_control_tower_view({
        "atRiskOnly": "1",
        "sortBy": "riskSeverity",
        "sortDir": "desc",
    })
    top_trips = data["tripRows"][: max(1, int(limit))]
    critical_facilities = [f for f in data["facilityRows"] if f.get("stressLevel") == "CRITICAL"][:4]

    return {
        "topTrips": top_trips,
        "criticalFacilities": critical_facilities,
        "openCriticalExceptions": data["summary"].get("openCriticalExceptions", 0),
        "atRiskTrips": data["summary"].get("tripsAtRisk", 0),
    }


def _load_base_trips(db):
    return list(
        db.trips.find(
            {"status": {"$in": list(ACTIVE_TRIP_STATES)}},
            {
                "tripCode": 1,
                "tripPlanId": 1,
                "laneId": 1,
                "originFacilityId": 1,
                "destinationFacilityId": 1,
                "status": 1,
                "liveExecutionStatus": 1,
                "plannedDepartureAt": 1,
                "plannedArrivalAt": 1,
                "createdAt": 1,
                "opsHandoffStatus": 1,
                "vehicleCommitmentState": 1,
                "reservedVehicleCode": 1,
                "assignedVehicleCode": 1,
                "suggestedVehicleCode": 1,
            },
        )
    )


def _load_plan_map(db, plan_ids):
    valid_ids = [oid for oid in plan_ids if isinstance(oid, ObjectId)]
    plans = list(
        db.trip_plans.find(
            {"_id": {"$in": valid_ids}},
            {
                "tripPlanCode": 1,
                "planningCycleId": 1,
                "proposalSource": 1,
                "generationExecutionType": 1,
                "plannerInterventionState": 1,
                "replanGeneratedFlag": 1,
                "vehiclePlanningStatus": 1,
                "compatibilityStatus": 1,
                "laneResolvedFlag": 1,
                "planningWarnings": 1,
            },
        )
    )
    return {p["_id"]: p for p in plans}


def _load_latest_positions(db, trip_ids):
    if not trip_ids:
        return {}
    rows = db.trip_positions.aggregate(
        [
            {"$match": {"tripId": {"$in": trip_ids}}},
            {"$sort": {"recordedAt": -1}},
            {
                "$group": {
                    "_id": "$tripId",
                    "recordedAt": {"$first": "$recordedAt"},
                    "sourceType": {"$first": "$sourceType"},
                }
            },
        ]
    )
    return {r["_id"]: r for r in rows}


def _load_exception_summary_by_trip(db, trip_ids):
    if not trip_ids:
        return {}
    rows = db.exception_cases.aggregate(
        [
            {
                "$match": {
                    "tripId": {"$in": trip_ids},
                    "status": {"$in": list(ACTIVE_EXCEPTION_STATUSES)},
                }
            },
            {
                "$group": {
                    "_id": "$tripId",
                    "openCount": {"$sum": 1},
                    "criticalOpenCount": {
                        "$sum": {
                            "$cond": [{"$eq": ["$severity", ExceptionSeverity.CRITICAL.value]}, 1, 0]
                        }
                    },
                }
            },
        ]
    )
    return {r["_id"]: r for r in rows}


def _load_handling_summary_by_trip(db, trip_ids):
    if not trip_ids:
        return {}
    rows = db.handling_events.aggregate(
        [
            {"$match": {"tripId": {"$in": trip_ids}}},
            {
                "$group": {
                    "_id": "$tripId",
                    "warningCount": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$resultStatus", ["WARNING", "FAILED"]]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
    )
    return {r["_id"]: r for r in rows}


def _load_lane_feedback_snapshot_summary(db, lane_ids):
    valid_ids = [oid for oid in lane_ids if isinstance(oid, ObjectId)]
    if not valid_ids:
        return {}
    rows = db.planning_feedback_snapshots.aggregate(
        [
            {"$match": {"laneId": {"$in": valid_ids}}},
            {
                "$group": {
                    "_id": "$laneId",
                    "warningCount": {
                        "$sum": {
                            "$cond": [
                                {
                                    "$or": [
                                        {"$in": ["$executionOutcomeStatus", ["SHORTAGE_ISSUE", "RECONCILIATION_ISSUE", "DELAYED"]]},
                                        {"$in": ["$demandAccuracyStatus", ["TOO_LOW", "TOO_HIGH"]]},
                                    ]
                                },
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
    )
    return {r["_id"]: r for r in rows}


def _build_trip_row(
    trip: dict,
    plan_map: dict,
    checks_by_trip: dict,
    rec_by_trip: dict,
    latest_pos_by_trip: dict,
    gate_by_trip: dict,
    ex_by_trip: dict,
    handling_by_trip: dict,
    recovery_by_trip: dict,
    freeze_cache: dict,
) -> dict:
    trip_id = trip.get("_id")
    plan = plan_map.get(trip.get("tripPlanId"))
    check = checks_by_trip.get(trip_id)
    reconciliation = rec_by_trip.get(trip_id)
    latest_pos = latest_pos_by_trip.get(trip_id)
    gate = gate_by_trip.get(trip_id)
    exception_summary = ex_by_trip.get(trip_id) or {}
    handling = handling_by_trip.get(trip_id) or {}
    open_recovery_action_count = int((recovery_by_trip or {}).get(str(trip_id)) or 0)

    commitment_state = str(trip.get("_vehicleCommitmentState") or trip.get("vehicleCommitmentState") or "NO_VEHICLE").upper()
    readiness_status = str((check or {}).get("readinessStatus") or "NOT_READY").upper()
    recon_status = str((reconciliation or {}).get("reconciliationStatus") or "NOT_STARTED").upper()
    recon_discrepancy = bool((reconciliation or {}).get("discrepancyFlag")) or recon_status == ReconciliationStatus.DISCREPANCY_FOUND.value

    freeze_sensitive = False
    freeze_state = None
    cycle_id = (plan or {}).get("planningCycleId")
    if cycle_id:
        cache_key = str(cycle_id)
        if cache_key not in freeze_cache:
            try:
                freeze_cache[cache_key] = planning_ops_svc.get_plan_run_freeze_state(cache_key)
            except ValidationError:
                freeze_cache[cache_key] = {"state": "OPEN"}
        freeze_state = freeze_cache[cache_key]
        freeze_sensitive = str((freeze_state or {}).get("state") or "") in {"APPROACHING_FREEZE", "FROZEN", "OVERRIDDEN"}

    unresolved_issue = _has_unresolved_issue(
        trip=trip,
        plan=plan,
        readiness_status=readiness_status,
        commitment_state=commitment_state,
        recon_discrepancy=recon_discrepancy,
        open_exceptions=int(exception_summary.get("openCount") or 0),
        gate_assigned=bool(gate),
    )

    risk = _classify_risk(
        trip=trip,
        plan=plan,
        readiness_status=readiness_status,
        commitment_state=commitment_state,
        recon_discrepancy=recon_discrepancy,
        open_exceptions=int(exception_summary.get("openCount") or 0),
        critical_open_exceptions=int(exception_summary.get("criticalOpenCount") or 0),
        gate_assigned=bool(gate),
        freeze_sensitive=freeze_sensitive,
        unresolved_issue=unresolved_issue,
        handling_warning_count=int(handling.get("warningCount") or 0),
    )

    intervention = _derive_intervention(risk_level=risk["riskLevel"], risk_reason=risk["riskReason"])
    planning_source = _derive_planning_source(plan)
    planning_warnings = list((plan or {}).get("planningWarnings") or [])

    vehicle_planning_state = "SHORTAGE" if (plan or {}).get("vehiclePlanningStatus") == "SHORTAGE" else commitment_state

    return {
        "trip": trip,
        "tripId": str(trip_id),
        "tripCode": trip.get("tripCode"),
        "status": trip.get("status"),
        "liveExecutionStatus": trip.get("liveExecutionStatus"),
        "plannedDepartureAt": trip.get("plannedDepartureAt"),
        "plannedArrivalAt": trip.get("plannedArrivalAt"),
        "createdAt": trip.get("createdAt"),
        "originFacility": trip.get("_originFacility"),
        "destinationFacility": trip.get("_destinationFacility"),
        "lane": trip.get("_lane"),
        "tripPlan": plan,
        "tripPlanCode": (plan or {}).get("tripPlanCode"),
        "planningSource": planning_source,
        "planningWarnings": planning_warnings,
        "freezeState": (freeze_state or {}).get("state"),
        "freezeSensitive": freeze_sensitive,
        "opsHandoffStatus": trip.get("opsHandoffStatus") or "NOT_READY",
        "vehicleCommitmentState": commitment_state,
        "vehiclePlanningState": vehicle_planning_state,
        "reservedVehicleCode": trip.get("reservedVehicleCode") or trip.get("assignedVehicleCode") or trip.get("suggestedVehicleCode"),
        "readinessStatus": readiness_status,
        "reconciliationStatus": recon_status,
        "reconciliationDiscrepancy": recon_discrepancy,
        "openExceptionCount": int(exception_summary.get("openCount") or 0),
        "criticalOpenExceptionCount": int(exception_summary.get("criticalOpenCount") or 0),
        "latestPositionAt": (latest_pos or {}).get("recordedAt"),
        "latestPositionSource": (latest_pos or {}).get("sourceType"),
        "gateAssigned": bool(gate),
        "gateAssignment": gate,
        "handlingWarningCount": int(handling.get("warningCount") or 0),
        "riskLevel": risk["riskLevel"],
        "riskReason": risk["riskReason"],
        "riskIssueCount": risk["issueCount"],
        "riskSortWeight": RISK_ORDER.get(risk["riskLevel"], 0),
        "primaryIntervention": intervention["primaryIntervention"],
        "interventionPriority": intervention["interventionPriority"],
        "unresolvedIssue": unresolved_issue,
        "openRecoveryActionCount": open_recovery_action_count,
    }


def _has_unresolved_issue(
    trip: dict,
    plan: dict | None,
    readiness_status: str,
    commitment_state: str,
    recon_discrepancy: bool,
    open_exceptions: int,
    gate_assigned: bool,
) -> bool:
    if readiness_status == TripReadinessStatus.BLOCKED.value:
        return True
    if commitment_state in {"NO_VEHICLE", "CONFLICT"}:
        return True
    if (plan or {}).get("vehiclePlanningStatus") == "SHORTAGE":
        return True
    if recon_discrepancy:
        return True
    if open_exceptions > 0:
        return True
    if trip.get("status") in {TripState.AWAITING_DOCK.value, TripState.UNLOADING.value} and not gate_assigned:
        return True
    return False


def _classify_risk(
    trip: dict,
    plan: dict | None,
    readiness_status: str,
    commitment_state: str,
    recon_discrepancy: bool,
    open_exceptions: int,
    critical_open_exceptions: int,
    gate_assigned: bool,
    freeze_sensitive: bool,
    unresolved_issue: bool,
    handling_warning_count: int,
) -> dict:
    issues = []
    live_status = str(trip.get("liveExecutionStatus") or "").upper()

    if critical_open_exceptions > 0:
        issues.append(("CRITICAL", "open critical exception"))
    if live_status == LiveExecutionStatus.SEVERELY_DELAYED.value:
        issues.append(("CRITICAL", "severely delayed"))
    if live_status == LiveExecutionStatus.OFF_ROUTE.value:
        issues.append(("CRITICAL", "off-route / stopped unexpectedly"))
    if live_status == LiveExecutionStatus.STOPPED_UNEXPECTEDLY.value:
        issues.append(("CRITICAL", "off-route / stopped unexpectedly"))

    if freeze_sensitive and unresolved_issue:
        issues.append(("HIGH", "freeze window + unresolved issue"))
    if readiness_status == TripReadinessStatus.BLOCKED.value:
        issues.append(("HIGH", "readiness blocked"))
    if commitment_state in {"NO_VEHICLE", "CONFLICT"}:
        issues.append(("HIGH", "no reserved vehicle" if commitment_state == "NO_VEHICLE" else "vehicle reservation conflict"))
    if (plan or {}).get("vehiclePlanningStatus") == "SHORTAGE":
        issues.append(("HIGH", "shortage issue"))
    if recon_discrepancy:
        issues.append(("HIGH", "reconciliation discrepancy"))
    if trip.get("status") in {TripState.AWAITING_DOCK.value, TripState.UNLOADING.value} and not gate_assigned:
        issues.append(("MEDIUM", "gate missing"))
    if live_status == LiveExecutionStatus.AT_RISK.value:
        issues.append(("MEDIUM", "delayed in transit"))
    if live_status == LiveExecutionStatus.RECOVERY_IN_PROGRESS.value:
        issues.append(("MEDIUM", "recovery in progress"))
    if live_status == LiveExecutionStatus.MINOR_RISK.value:
        issues.append(("LOW", "minor execution risk"))
    if open_exceptions > 0:
        issues.append(("MEDIUM", "open exception"))
    if handling_warning_count > 0:
        issues.append(("LOW", "sorter / overflow issue"))

    if not issues:
        return {"riskLevel": "NONE", "riskReason": "none", "issueCount": 0}

    issues.sort(key=lambda x: RISK_ORDER.get(x[0], 0), reverse=True)
    primary = issues[0]
    return {
        "riskLevel": primary[0],
        "riskReason": primary[1],
        "issueCount": len(issues),
    }


def _derive_intervention(risk_level: str, risk_reason: str) -> dict:
    reason = str(risk_reason or "").lower()
    if risk_level == "NONE":
        return {"primaryIntervention": "No immediate action", "interventionPriority": "INFO"}

    if "critical exception" in reason:
        return {"primaryIntervention": "Escalate exception immediately", "interventionPriority": "URGENT"}
    if "vehicle" in reason or "shortage" in reason:
        return {"primaryIntervention": "Reserve vehicle urgently", "interventionPriority": "URGENT"}
    if "readiness blocked" in reason:
        return {"primaryIntervention": "Review blocked readiness", "interventionPriority": "URGENT"}
    if "freeze" in reason:
        return {"primaryIntervention": "Hold dispatch / review freeze override", "interventionPriority": "URGENT"}
    if "gate" in reason:
        return {"primaryIntervention": "Check gate assignment", "interventionPriority": "ACTION"}
    if "reconciliation" in reason or "discrepancy" in reason:
        return {"primaryIntervention": "Review reconciliation discrepancy", "interventionPriority": "ACTION"}
    if "off-route" in reason:
        return {"primaryIntervention": "Escalate exception", "interventionPriority": "URGENT"}
    if "delayed" in reason:
        return {"primaryIntervention": "Create recovery trip", "interventionPriority": "ACTION"}
    if "sorter" in reason or "overflow" in reason:
        return {"primaryIntervention": "Escalate exception", "interventionPriority": "ACTION"}

    if risk_level in {"CRITICAL", "HIGH"}:
        return {"primaryIntervention": "Escalate exception", "interventionPriority": "URGENT"}
    if risk_level == "MEDIUM":
        return {"primaryIntervention": "Review issue and intervene", "interventionPriority": "ACTION"}
    return {"primaryIntervention": "Monitor", "interventionPriority": "INFO"}


def _derive_planning_source(plan: dict | None) -> str:
    if not plan:
        return "MANUAL"
    if str(plan.get("generationExecutionType") or "").upper() == "REPLAN" or bool(plan.get("replanGeneratedFlag")):
        return "REPLAN"
    source = str(plan.get("proposalSource") or "").upper()
    if source == "GENERATED_FROM_KNOWN_DEMAND":
        return "GENERATED"
    return "MANUAL"


def _build_summary(
    db,
    trip_rows: list[dict],
    facility_rows: list[dict],
    open_recovery_actions: int,
    recovery_effectiveness: dict,
) -> dict:
    active_rows = [r for r in trip_rows if r.get("status") in ACTIVE_TRIP_STATES]
    trip_ids = [ObjectId(r["tripId"]) for r in trip_rows if ObjectId.is_valid(r.get("tripId"))]

    open_critical_exceptions = db.exception_cases.count_documents(
        {
            "status": {"$in": list(ACTIVE_EXCEPTION_STATUSES)},
            "severity": ExceptionSeverity.CRITICAL.value,
        }
    )

    return {
        "activeTrips": len(active_rows),
        "inTransitTrips": sum(1 for r in active_rows if r.get("status") in TRANSIT_STATES),
        "tripsAtRisk": sum(1 for r in active_rows if r.get("riskLevel") in {"HIGH", "CRITICAL"}),
        "delayedTrips": sum(1 for r in active_rows if str(r.get("liveExecutionStatus") or "") in DELAYED_LIVE_STATUSES),
        "shortageOrConflictTrips": sum(
            1
            for r in active_rows
            if r.get("vehiclePlanningState") in {"SHORTAGE", "CONFLICT", "NO_VEHICLE"}
        ),
        "reconciliationDiscrepancyTrips": sum(1 for r in active_rows if bool(r.get("reconciliationDiscrepancy"))),
        "openCriticalExceptions": int(open_critical_exceptions),
        "openRecoveryActions": int(open_recovery_actions),
        "recoveryEffectivenessRate": int(recovery_effectiveness.get("effectivenessRate") or 0),
        "recoveryFollowUpNeeded": int(recovery_effectiveness.get("followUpNeeded") or 0),
        "recoveryAvgResolutionMinutes": recovery_effectiveness.get("avgResolutionMinutes"),
        "freezeSensitiveUnresolvedTrips": sum(
            1 for r in active_rows if bool(r.get("freezeSensitive")) and bool(r.get("unresolvedIssue"))
        ),
        "stressedFacilities": sum(1 for f in facility_rows if f.get("stressLevel") in {"STRESSED", "CRITICAL"}),
        "tripCount": len(trip_rows),
        "tripObjectCount": len(trip_ids),
    }


def _build_facility_rows(db, trip_rows: list[dict], recovery_by_facility: dict[str, int]) -> list[dict]:
    by_facility = defaultdict(
        lambda: {
            "facility": None,
            "inboundActive": 0,
            "outboundActive": 0,
            "awaitingDock": 0,
            "unloading": 0,
            "readyNotHandoff": 0,
            "openExceptionCount": 0,
            "criticalExceptionCount": 0,
            "reconciliationDiscrepancyCount": 0,
            "shortageTripCount": 0,
            "atRiskTripCount": 0,
            "trips": 0,
        }
    )

    for row in trip_rows:
        origin = row.get("originFacility")
        destination = row.get("destinationFacility")
        status = row.get("status")

        if origin:
            oid = str(origin.get("_id"))
            b = by_facility[oid]
            b["facility"] = origin
            b["trips"] += 1
            if status in OUTBOUND_ACTIVE_STATES:
                b["outboundActive"] += 1
            if status == TripState.READY_TO_DISPATCH.value and str(row.get("opsHandoffStatus") or "NOT_READY") != "HANDED_OVER":
                b["readyNotHandoff"] += 1
            if row.get("riskLevel") in {"HIGH", "CRITICAL"}:
                b["atRiskTripCount"] += 1
            if row.get("vehiclePlanningState") in {"SHORTAGE", "NO_VEHICLE", "CONFLICT"}:
                b["shortageTripCount"] += 1
            b["openExceptionCount"] += int(row.get("openExceptionCount") or 0)
            b["criticalExceptionCount"] += int(row.get("criticalOpenExceptionCount") or 0)

        if destination:
            did = str(destination.get("_id"))
            b = by_facility[did]
            b["facility"] = destination
            b["trips"] += 1
            if status in INBOUND_ACTIVE_STATES:
                b["inboundActive"] += 1
            if status == TripState.AWAITING_DOCK.value:
                b["awaitingDock"] += 1
            if status == TripState.UNLOADING.value:
                b["unloading"] += 1
            if row.get("riskLevel") in {"HIGH", "CRITICAL"}:
                b["atRiskTripCount"] += 1
            if bool(row.get("reconciliationDiscrepancy")):
                b["reconciliationDiscrepancyCount"] += 1
            b["openExceptionCount"] += int(row.get("openExceptionCount") or 0)
            b["criticalExceptionCount"] += int(row.get("criticalOpenExceptionCount") or 0)

    gate_stats = _load_gate_occupancy(db, list(by_facility.keys()))

    rows = []
    for key, item in by_facility.items():
        gate = gate_stats.get(key, {})
        total_gates = int(gate.get("totalGates") or 0)
        occupied = int(gate.get("occupiedGates") or 0)
        occupancy_ratio = float(occupied / total_gates) if total_gates > 0 else 0.0

        stress_level = _derive_facility_stress(item, occupancy_ratio)
        rows.append(
            {
                "facility": item["facility"],
                "inboundActive": item["inboundActive"],
                "outboundActive": item["outboundActive"],
                "awaitingDock": item["awaitingDock"],
                "unloading": item["unloading"],
                "readyNotHandoff": item["readyNotHandoff"],
                "openExceptionCount": item["openExceptionCount"],
                "criticalExceptionCount": item["criticalExceptionCount"],
                "reconciliationDiscrepancyCount": item["reconciliationDiscrepancyCount"],
                "shortageTripCount": item["shortageTripCount"],
                "atRiskTripCount": item["atRiskTripCount"],
                "totalGates": total_gates,
                "occupiedGates": occupied,
                "gateOccupancyRatio": occupancy_ratio,
                "stressLevel": stress_level,
                "openRecoveryActionCount": int((recovery_by_facility or {}).get(str((item.get("facility") or {}).get("_id"))) or 0),
            }
        )

    rows.sort(key=lambda r: (_stress_weight(r.get("stressLevel")), r.get("atRiskTripCount"), r.get("openExceptionCount")), reverse=True)
    return rows[:40]


def _build_lane_rows(trip_rows: list[dict], lane_feedback_by_lane: dict, recovery_by_lane: dict[str, int]) -> list[dict]:
    by_lane = defaultdict(
        lambda: {
            "lane": None,
            "origin": None,
            "destination": None,
            "activeTrips": 0,
            "atRiskTrips": 0,
            "shortageTrips": 0,
            "exceptionCount": 0,
            "discrepancyCount": 0,
        }
    )

    for row in trip_rows:
        lane = row.get("lane")
        if not lane:
            continue
        lane_key = str(lane.get("_id"))
        bucket = by_lane[lane_key]
        bucket["lane"] = lane
        bucket["origin"] = row.get("originFacility")
        bucket["destination"] = row.get("destinationFacility")
        bucket["activeTrips"] += 1
        bucket["exceptionCount"] += int(row.get("openExceptionCount") or 0)
        if bool(row.get("reconciliationDiscrepancy")):
            bucket["discrepancyCount"] += 1
        if row.get("riskLevel") in {"HIGH", "CRITICAL"}:
            bucket["atRiskTrips"] += 1
        if row.get("vehiclePlanningState") in {"SHORTAGE", "NO_VEHICLE", "CONFLICT"}:
            bucket["shortageTrips"] += 1

    rows = []
    for key, item in by_lane.items():
        lane_oid = item["lane"].get("_id")
        feedback_warning_count = int((lane_feedback_by_lane.get(lane_oid) or {}).get("warningCount") or 0)
        rows.append(
            {
                "lane": item["lane"],
                "origin": item["origin"],
                "destination": item["destination"],
                "activeTrips": item["activeTrips"],
                "atRiskTrips": item["atRiskTrips"],
                "shortageTrips": item["shortageTrips"],
                "exceptionCount": item["exceptionCount"],
                "discrepancyCount": item["discrepancyCount"],
                "feedbackWarningCount": feedback_warning_count,
                "openRecoveryActionCount": int((recovery_by_lane or {}).get(str(lane_oid)) or 0),
            }
        )

    rows.sort(
        key=lambda r: (
            r.get("atRiskTrips", 0),
            r.get("shortageTrips", 0),
            r.get("exceptionCount", 0),
            r.get("feedbackWarningCount", 0),
            r.get("activeTrips", 0),
        ),
        reverse=True,
    )
    return rows[:20]


def _load_gate_occupancy(db, facility_id_strs: list[str]) -> dict:
    valid_ids = [ObjectId(fid) for fid in facility_id_strs if ObjectId.is_valid(fid)]
    if not valid_ids:
        return {}
    rows = db.gates.aggregate(
        [
            {"$match": {"facilityId": {"$in": valid_ids}, "isActive": True}},
            {
                "$group": {
                    "_id": "$facilityId",
                    "totalGates": {"$sum": 1},
                    "occupiedGates": {
                        "$sum": {
                            "$cond": [{"$eq": ["$status", "OCCUPIED"]}, 1, 0]
                        }
                    },
                }
            },
        ]
    )
    return {str(r["_id"]): r for r in rows}


def _derive_facility_stress(item: dict, gate_occupancy_ratio: float) -> str:
    if (
        item["criticalExceptionCount"] >= 2
        or item["atRiskTripCount"] >= 4
        or (gate_occupancy_ratio >= 0.9 and item["awaitingDock"] >= 2)
    ):
        return "CRITICAL"
    if (
        item["atRiskTripCount"] >= 2
        or item["openExceptionCount"] >= 3
        or item["shortageTripCount"] >= 2
        or item["reconciliationDiscrepancyCount"] >= 2
        or item["readyNotHandoff"] >= 2
        or item["awaitingDock"] >= 3
    ):
        return "STRESSED"
    if (
        item["atRiskTripCount"] >= 1
        or item["openExceptionCount"] >= 1
        or item["readyNotHandoff"] >= 1
        or gate_occupancy_ratio >= 0.75
    ):
        return "WATCH"
    return "NORMAL"


def _normalize_filters(raw: dict) -> dict:
    return {
        "tripStatus": str(raw.get("tripStatus") or "").strip().upper(),
        "liveExecutionStatus": str(raw.get("liveExecutionStatus") or "").strip().upper(),
        "originFacilityId": str(raw.get("originFacilityId") or "").strip(),
        "destinationFacilityId": str(raw.get("destinationFacilityId") or "").strip(),
        "vehiclePlanningState": str(raw.get("vehiclePlanningState") or "").strip().upper(),
        "exceptionPresence": str(raw.get("exceptionPresence") or "").strip().lower(),
        "atRiskOnly": str(raw.get("atRiskOnly") or "").strip() in {"1", "true", "on", "yes"},
        "freezeSensitiveOnly": str(raw.get("freezeSensitiveOnly") or "").strip() in {"1", "true", "on", "yes"},
        "sortBy": str(raw.get("sortBy") or "riskSeverity").strip(),
        "sortDir": str(raw.get("sortDir") or "desc").strip().lower(),
    }


def _filter_trip_rows(rows: list[dict], filters: dict) -> list[dict]:
    output = rows

    if filters["tripStatus"]:
        output = [r for r in output if str(r.get("status") or "") == filters["tripStatus"]]
    if filters["liveExecutionStatus"]:
        output = [r for r in output if str(r.get("liveExecutionStatus") or "") == filters["liveExecutionStatus"]]
    if filters["originFacilityId"]:
        output = [
            r
            for r in output
            if str((r.get("originFacility") or {}).get("_id") or "") == filters["originFacilityId"]
        ]
    if filters["destinationFacilityId"]:
        output = [
            r
            for r in output
            if str((r.get("destinationFacility") or {}).get("_id") or "") == filters["destinationFacilityId"]
        ]
    if filters["vehiclePlanningState"]:
        output = [
            r
            for r in output
            if str(r.get("vehiclePlanningState") or "") == filters["vehiclePlanningState"]
        ]
    if filters["exceptionPresence"] == "with":
        output = [r for r in output if int(r.get("openExceptionCount") or 0) > 0]
    elif filters["exceptionPresence"] == "without":
        output = [r for r in output if int(r.get("openExceptionCount") or 0) == 0]

    if filters["atRiskOnly"]:
        output = [r for r in output if r.get("riskLevel") in {"HIGH", "CRITICAL"}]
    if filters["freezeSensitiveOnly"]:
        output = [r for r in output if bool(r.get("freezeSensitive"))]

    return output


def _sort_trip_rows(rows: list[dict], filters: dict) -> list[dict]:
    sort_by = filters.get("sortBy") or "riskSeverity"
    sort_dir = filters.get("sortDir") or "desc"
    reverse = sort_dir != "asc"

    def keyfunc(row: dict):
        if sort_by == "plannedDepartureAt":
            return row.get("plannedDepartureAt") or datetime.min
        if sort_by == "plannedArrivalAt":
            return row.get("plannedArrivalAt") or datetime.min
        if sort_by == "createdAt":
            return row.get("createdAt") or datetime.min
        if sort_by == "liveExecutionStatus":
            return str(row.get("liveExecutionStatus") or "")
        if sort_by == "riskSeverity":
            return int(row.get("riskSortWeight") or 0)
        return int(row.get("riskSortWeight") or 0)

    return sorted(rows, key=keyfunc, reverse=reverse)


def _build_filter_options(rows: list[dict]) -> dict:
    def uniq(vals):
        return sorted({v for v in vals if v})

    origins = {}
    destinations = {}
    for row in rows:
        o = row.get("originFacility")
        d = row.get("destinationFacility")
        if o and o.get("_id"):
            origins[str(o["_id"])] = o
        if d and d.get("_id"):
            destinations[str(d["_id"])] = d

    return {
        "tripStatuses": uniq([r.get("status") for r in rows]),
        "liveExecutionStatuses": uniq([r.get("liveExecutionStatus") for r in rows]),
        "vehiclePlanningStates": uniq([r.get("vehiclePlanningState") for r in rows]),
        "origins": sorted(origins.values(), key=lambda x: x.get("facilityCode") or ""),
        "destinations": sorted(destinations.values(), key=lambda x: x.get("facilityCode") or ""),
    }


def _index_by_oid(cursor, key_field: str):
    out = {}
    for item in cursor:
        key = item.get(key_field)
        if key is not None:
            out[key] = item
    return out


def _empty_summary() -> dict:
    return {
        "activeTrips": 0,
        "inTransitTrips": 0,
        "tripsAtRisk": 0,
        "delayedTrips": 0,
        "shortageOrConflictTrips": 0,
        "reconciliationDiscrepancyTrips": 0,
        "openCriticalExceptions": 0,
        "openRecoveryActions": 0,
        "recoveryEffectivenessRate": 0,
        "recoveryFollowUpNeeded": 0,
        "recoveryAvgResolutionMinutes": None,
        "freezeSensitiveUnresolvedTrips": 0,
        "stressedFacilities": 0,
        "tripCount": 0,
        "tripObjectCount": 0,
    }


def _build_recovery_insights(recovery_effectiveness: dict, facility_rows: list[dict], lane_rows: list[dict]) -> list[str]:
    insights: list[str] = []

    effectiveness_rate = int(recovery_effectiveness.get("effectivenessRate") or 0)
    follow_up_needed = int(recovery_effectiveness.get("followUpNeeded") or 0)
    failed = int(recovery_effectiveness.get("failed") or 0)
    partially_resolved = int(recovery_effectiveness.get("partiallyResolved") or 0)
    reopened = int(recovery_effectiveness.get("reopened") or 0)
    avg_resolution = recovery_effectiveness.get("avgResolutionMinutes")

    if effectiveness_rate < 60 and recovery_effectiveness.get("totalOutcomes", 0) >= 3:
        insights.append(f"Recovery effectiveness is low at {effectiveness_rate}%; prioritize intervention quality review.")
    elif effectiveness_rate >= 80 and recovery_effectiveness.get("totalOutcomes", 0) >= 3:
        insights.append(f"Recovery effectiveness is stable at {effectiveness_rate}% across recorded outcomes.")

    if follow_up_needed > 0:
        insights.append(f"{follow_up_needed} recovery outcomes still require follow-up actions.")
    if failed > 0:
        insights.append(f"{failed} recovery outcomes failed; inspect recurring failure contexts.")
    if partially_resolved > 0 or reopened > 0:
        insights.append(
            f"{partially_resolved + reopened} outcomes are partial/reopened; verify closure criteria and escalation paths."
        )
    if isinstance(avg_resolution, int):
        insights.append(f"Average recovery resolution time is {avg_resolution} minutes.")

    stressed_with_recovery = [
        r
        for r in facility_rows
        if r.get("stressLevel") in {"STRESSED", "CRITICAL"} and int(r.get("openRecoveryActionCount") or 0) >= 2
    ]
    if stressed_with_recovery:
        top = stressed_with_recovery[0]
        fac = ((top.get("facility") or {}).get("facilityCode") or "facility")
        insights.append(f"Facility {fac} remains stressed with multiple open recovery actions.")

    lane_with_pressure = [
        r
        for r in lane_rows
        if int(r.get("openRecoveryActionCount") or 0) >= 2 and int(r.get("atRiskTrips") or 0) >= 1
    ]
    if lane_with_pressure:
        top_lane = lane_with_pressure[0]
        lane_code = ((top_lane.get("lane") or {}).get("laneCode") or "lane")
        insights.append(f"Lane {lane_code} shows recurring risk with stacked recovery interventions.")

    return insights[:8]


def _stress_weight(level: str) -> int:
    return {
        "NORMAL": 0,
        "WATCH": 1,
        "STRESSED": 2,
        "CRITICAL": 3,
    }.get(str(level or "NORMAL").upper(), 0)

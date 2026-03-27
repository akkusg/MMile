from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.validators import ValidationError, require_fields
from app.common.utils import utcnow
from app.extensions import get_db
from app.recovery_actions import models
from app.dispatch import services as dispatch_svc
from app.network import services as network_svc
from app.network import lane_services as lane_svc
from app.exceptions import services as exc_svc
from app.hub_ops import services as hub_ops_svc
from app.planning import cycle_services as cycle_svc
from app.planning import trip_plan_services as trip_plan_svc
from app.planning import operations_services as planning_ops_svc


ACTION_TYPES = [
    "EXTRA_TRIP",
    "VEHICLE_REASSIGNMENT",
    "GATE_REASSIGNMENT",
    "HOLD_DELAY",
    "LOCAL_REPLAN",
    "OVERFLOW_MANUAL",
]

PRIORITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]

STATUSES = [
    "DRAFT",
    "TRIAGED",
    "APPROVED",
    "IN_PROGRESS",
    "BLOCKED",
    "MONITORING",
    "COMPLETED",
    "REJECTED",
    "CANCELLED",
]

ACTIVE_STATUSES = {"TRIAGED", "APPROVED", "IN_PROGRESS", "BLOCKED", "MONITORING"}

OUTCOME_STATUSES = [
    "NOT_EVALUATED",
    "STABILIZED",
    "PARTIALLY_RESOLVED",
    "RESOLVED",
    "FAILED",
    "REOPENED",
]
OUTCOME_QUALITIES = ["UNKNOWN", "EXCELLENT", "GOOD", "MIXED", "POOR"]

LEGACY_OUTCOME_STATUS_ALIASES = {
    "PENDING": "NOT_EVALUATED",
    "FOLLOW_UP": "PARTIALLY_RESOLVED",
}

OUTCOME_QUERY_ALIASES = {
    "NOT_EVALUATED": ["NOT_EVALUATED", "PENDING"],
    "STABILIZED": ["STABILIZED"],
    "PARTIALLY_RESOLVED": ["PARTIALLY_RESOLVED", "FOLLOW_UP"],
    "RESOLVED": ["RESOLVED"],
    "FAILED": ["FAILED"],
    "REOPENED": ["REOPENED"],
}

ACTIVE_EXCEPTION_STATUSES = {
    "OPEN",
    "ANALYZING",
    "RECOMMENDATION_READY",
    "APPROVED",
    "IN_PROGRESS",
    "ESCALATED",
}

AT_RISK_TRIP_LIVE_STATUSES = {
    "AT_RISK",
    "SEVERELY_DELAYED",
    "OFF_ROUTE",
    "STOPPED_UNEXPECTEDLY",
    "RECOVERY_IN_PROGRESS",
}

CLOSED_STATUSES = {"COMPLETED", "REJECTED", "CANCELLED"}

STATUS_TRANSITIONS = {
    "DRAFT": {"TRIAGED", "CANCELLED"},
    "TRIAGED": {"APPROVED", "REJECTED", "CANCELLED"},
    "APPROVED": {"IN_PROGRESS", "CANCELLED"},
    "IN_PROGRESS": {"MONITORING", "BLOCKED", "CANCELLED"},
    "BLOCKED": {"IN_PROGRESS", "CANCELLED"},
    "MONITORING": {"COMPLETED", "IN_PROGRESS", "CANCELLED"},
    "COMPLETED": set(),
    "REJECTED": set(),
    "CANCELLED": set(),
}


def list_recovery_actions(
    status: str | None = None,
    action_type: str | None = None,
    priority: str | None = None,
    trip_id: str | None = None,
    facility_id: str | None = None,
    lane_id: str | None = None,
    exception_case_id: str | None = None,
    open_only: bool = False,
    outcome_status: str | None = None,
    outcome_quality: str | None = None,
    follow_up_only: bool = False,
    sort_by: str = "createdAt",
    sort_dir: str = "desc",
    limit: int | None = None,
) -> list[dict]:
    db = get_db()
    _ensure_indexes(db)

    query: dict = {}
    if open_only:
        query["status"] = {"$in": list(ACTIVE_STATUSES)}
    elif status:
        query["status"] = _normalized_status(status)

    if action_type:
        query["actionType"] = _normalized_action_type(action_type)
    if priority:
        query["priority"] = _normalized_priority(priority)

    outcome_query: dict = {}
    if outcome_status:
        normalized = _normalized_outcome_status(outcome_status)
        values = _outcome_status_query_values(normalized)
        outcome_query["outcomeStatus"] = {"$in": values} if len(values) > 1 else values[0]
    if outcome_quality:
        outcome_query["outcomeQuality"] = _normalized_outcome_quality(outcome_quality)
    if follow_up_only:
        outcome_query["followUpNeeded"] = True

    if outcome_query:
        action_ids = [
            row.get("recoveryActionId")
            for row in db.recovery_outcomes.find(outcome_query, {"recoveryActionId": 1})
            if row.get("recoveryActionId")
        ]
        if not action_ids:
            return []
        query["_id"] = {"$in": action_ids}

    oid_fields = {
        "tripId": trip_id,
        "facilityId": facility_id,
        "laneId": lane_id,
        "exceptionCaseId": exception_case_id,
    }
    for key, value in oid_fields.items():
        if value:
            query[key] = _to_oid(value, f"{key} is invalid.")

    sort_whitelist = {
        "createdAt": "createdAt",
        "updatedAt": "updatedAt",
        "closedAt": "closedAt",
        "priority": "priority",
        "status": "status",
        "actionType": "actionType",
    }
    sort_field = sort_whitelist.get(sort_by, "createdAt")
    direction = 1 if str(sort_dir).lower() == "asc" else -1

    cursor = db.recovery_actions.find(query).sort(sort_field, direction)
    if limit and limit > 0:
        cursor = cursor.limit(int(limit))

    rows = list(cursor)
    _attach_refs(rows)
    return rows


def get_recovery_action(action_id: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    oid = _try_oid(action_id)
    if oid is None:
        return None
    row = db.recovery_actions.find_one({"_id": oid})
    if row:
        _attach_refs([row])
    return row


def create_recovery_action(data: dict, user_id=None) -> str:
    validated = _validate_recovery_action_data(data)
    db = get_db()
    _ensure_indexes(db)

    now = utcnow()
    code = _next_recovery_code(db, now)

    doc = {
        "recoveryActionCode": code,
        "title": validated["title"],
        "actionType": validated["actionType"],
        "priority": validated["priority"],
        "status": validated["status"],
        "sourceContext": validated["sourceContext"],
        "sourceRiskLevel": validated["sourceRiskLevel"],
        "sourceRiskReason": validated["sourceRiskReason"],
        "tripId": validated["tripId"],
        "facilityId": validated["facilityId"],
        "laneId": validated["laneId"],
        "exceptionCaseId": validated["exceptionCaseId"],
        "planningCycleId": validated["planningCycleId"],
        "tripPlanId": validated["tripPlanId"],
        "targetVehicleId": validated["targetVehicleId"],
        "targetGateId": validated["targetGateId"],
        "owner": validated["owner"],
        "decisionNotes": validated["decisionNotes"],
        "executionSummary": None,
        "executionArtifacts": {},
        "executedAt": None,
        "createdAt": now,
        "updatedAt": now,
        "closedAt": None,
        "history": [
            {
                "at": now,
                "from": None,
                "to": validated["status"],
                "note": "Created",
                "userId": user_id,
            }
        ],
    }

    result = db.recovery_actions.insert_one(doc)
    action_id = str(result.inserted_id)

    log_audit(
        action="recovery_action.created",
        entity_type="RecoveryAction",
        entity_id=action_id,
        user_id=user_id,
        details={
            "recoveryActionCode": code,
            "actionType": validated["actionType"],
            "priority": validated["priority"],
            "status": validated["status"],
            "tripId": str(validated["tripId"]) if validated["tripId"] else None,
            "facilityId": str(validated["facilityId"]) if validated["facilityId"] else None,
            "exceptionCaseId": str(validated["exceptionCaseId"]) if validated["exceptionCaseId"] else None,
        },
    )
    return action_id


def transition_recovery_action_status(action_id: str, target_status: str, note: str | None = None, user_id=None) -> None:
    action = get_recovery_action(action_id)
    if action is None:
        raise ValidationError("Recovery action not found.")

    current = str(action.get("status") or "").upper()
    target = _normalized_status(target_status)
    if target == current:
        return

    allowed = STATUS_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValidationError(f"Transition from {current} to {target} is not allowed.")

    now = utcnow()
    updates = {
        "status": target,
        "updatedAt": now,
    }
    if target in {"COMPLETED", "REJECTED", "CANCELLED"}:
        updates["closedAt"] = now

    history_entry = {
        "at": now,
        "from": current,
        "to": target,
        "note": (note or "").strip() or None,
        "userId": user_id,
    }

    db = get_db()
    _ensure_indexes(db)
    db.recovery_actions.update_one(
        {"_id": action["_id"]},
        {
            "$set": updates,
            "$push": {"history": history_entry},
        },
    )

    log_audit(
        action="recovery_action.status_changed",
        entity_type="RecoveryAction",
        entity_id=action_id,
        user_id=user_id,
        details={
            "recoveryActionCode": action.get("recoveryActionCode"),
            "fromStatus": current,
            "toStatus": target,
            "note": history_entry["note"],
        },
    )


def execute_recovery_action(
    action_id: str,
    execution_notes: str | None = None,
    override_vehicle_id: str | None = None,
    override_gate_id: str | None = None,
    user_id=None,
) -> dict:
    action = get_recovery_action(action_id)
    if action is None:
        raise ValidationError("Recovery action not found.")

    status = str(action.get("status") or "").upper()
    if status not in {"APPROVED", "IN_PROGRESS", "BLOCKED", "MONITORING"}:
        raise ValidationError("Action must be approved or in progress before execution.")

    action_type = str(action.get("actionType") or "").upper()
    now = utcnow()

    result = {"executionType": action_type, "status": "SUCCESS", "details": {}}

    if action_type == "VEHICLE_REASSIGNMENT":
        trip_id = _required_str_oid(action.get("tripId"), "Trip context is required for vehicle reassignment.")
        target_vehicle_id = (override_vehicle_id or str(action.get("targetVehicleId") or "").strip()) or None
        reservation_result = dispatch_svc.reserve_trip_vehicle(
            trip_id,
            vehicle_id=target_vehicle_id,
            use_suggested=not bool(target_vehicle_id),
            notes=execution_notes,
            user_id=user_id,
        )
        result["details"] = reservation_result

    elif action_type == "GATE_REASSIGNMENT":
        trip_id = _required_str_oid(action.get("tripId"), "Trip context is required for gate reassignment.")
        gate_id = _required_str_oid(override_gate_id or action.get("targetGateId"), "Target gate is required for gate reassignment.")
        assignment_id = hub_ops_svc.create_gate_assignment(
            {
                "tripId": trip_id,
                "gateId": gate_id,
                "assignmentType": "OUTBOUND",
                "status": "PLANNED",
                "plannedStartAt": now.isoformat(),
                "plannedEndAt": "",
                "actualStartAt": "",
                "actualEndAt": "",
                "notes": execution_notes or "Gate reassignment by recovery workflow.",
            },
            user_id=user_id,
        )
        result["details"] = {"gateAssignmentId": assignment_id}

    elif action_type == "EXTRA_TRIP":
        trip_plan_id = _required_str_oid(action.get("tripPlanId"), "Trip proposal is required for extra trip execution.")
        _, prefill = dispatch_svc.build_prefill_from_trip_plan(trip_plan_id)
        trip_id = dispatch_svc.create_trip_from_trip_plan(
            {
                "tripPlanId": trip_plan_id,
                "tripCode": prefill["tripCode"],
                "assignedVehicleCode": "",
                "assignedTrailerCode": "",
                "carrierName": "",
                "driverName": "",
                "driverPhone": "",
                "sealNo": "",
            },
            user_id=user_id,
        )
        new_trip = dispatch_svc.get_trip(trip_id)
        result["details"] = {
            "newTripId": trip_id,
            "newTripCode": (new_trip or {}).get("tripCode"),
        }

    elif action_type == "LOCAL_REPLAN":
        cycle_id = _required_str_oid(action.get("planningCycleId"), "Planning cycle is required for local replan.")
        replan_result = planning_ops_svc.run_plan_generation_with_execution(
            cycle_id,
            raw_generation_options={"executionType": "REPLAN"},
            execution_type="REPLAN",
            reason=(execution_notes or "Recovery action triggered local replan.").strip(),
            allow_freeze_override=False,
        )
        result["details"] = {
            "executionId": str(((replan_result.get("execution") or {}).get("executionId")) or ""),
            "changeSummary": replan_result.get("changeSummary") or {},
        }

    elif action_type in {"HOLD_DELAY", "OVERFLOW_MANUAL"}:
        result["details"] = {
            "recorded": True,
            "note": (execution_notes or "").strip() or "Execution decision recorded.",
        }

    else:
        raise ValidationError("Unsupported recovery action type.")

    db = get_db()
    _ensure_indexes(db)

    history_entry = {
        "at": now,
        "from": action.get("status"),
        "to": "IN_PROGRESS",
        "note": f"Executed {action_type}",
        "userId": user_id,
    }

    db.recovery_actions.update_one(
        {"_id": action["_id"]},
        {
            "$set": {
                "status": "IN_PROGRESS",
                "executionSummary": (execution_notes or "").strip() or None,
                "executionArtifacts": result["details"],
                "executedAt": now,
                "updatedAt": now,
            },
            "$push": {"history": history_entry},
        },
    )

    log_audit(
        action="recovery_action.executed",
        entity_type="RecoveryAction",
        entity_id=action_id,
        user_id=user_id,
        details={
            "recoveryActionCode": action.get("recoveryActionCode"),
            "actionType": action_type,
            "result": result,
        },
    )

    return result


def get_recovery_action_outcome(action_id: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    action_oid = _try_oid(action_id)
    if action_oid is None:
        return None
    outcome = db.recovery_outcomes.find_one({"recoveryActionId": action_oid})
    if not outcome:
        return None
    action = get_recovery_action(action_id)
    if action:
        _attach_outcome_metrics(action, outcome)
    return outcome


def upsert_recovery_outcome(action_id: str, data: dict | None = None, user_id=None) -> dict:
    action = get_recovery_action(action_id)
    if action is None:
        raise ValidationError("Recovery action not found.")

    payload = data or {}
    db = get_db()
    _ensure_indexes(db)

    existing = db.recovery_outcomes.find_one({"recoveryActionId": action["_id"]}) or {}
    signals = _collect_outcome_signals(db, action)
    derived = _derive_outcome_from_signals(action, signals)

    override_status = str(payload.get("outcomeStatus") or "").strip().upper()
    override_quality = str(payload.get("outcomeQuality") or "").strip().upper()

    outcome_status = derived["outcomeStatus"]
    outcome_quality = derived["outcomeQuality"]
    if override_status and override_status != "AUTO":
        outcome_status = _normalized_outcome_status(override_status)
    if override_quality and override_quality != "AUTO":
        outcome_quality = _normalized_outcome_quality(override_quality)

    follow_up_requested = _as_bool(payload.get("followUpNeeded"))
    follow_up_needed = bool(derived.get("followUpNeeded")) or follow_up_requested or outcome_status in {"PARTIALLY_RESOLVED", "REOPENED"}
    follow_up_reason = (payload.get("followUpReason") or "").strip() or derived.get("followUpReason")

    metrics = _build_outcome_timing_metrics(action, existing)
    now = utcnow()

    outcome_summary = (payload.get("outcomeSummary") or "").strip() or None
    observed_benefits = (payload.get("observedBenefits") or "").strip() or None
    observed_issues = (payload.get("observedIssues") or "").strip() or None
    evaluation_notes = (payload.get("evaluationNotes") or "").strip() or None
    if evaluation_notes and not outcome_summary:
        outcome_summary = evaluation_notes

    update_doc = {
        "outcomeStatus": outcome_status,
        "outcomeQuality": outcome_quality,
        "outcomeSummary": outcome_summary,
        "observedBenefits": observed_benefits,
        "observedIssues": observed_issues,
        "evaluationNotes": evaluation_notes,
        "evaluatedAt": now,
        "followUpNeeded": follow_up_needed,
        "followUpReason": follow_up_reason,
        "sourceSignals": signals,
        "responseTimeMinutes": metrics.get("responseTimeMinutes"),
        "resolutionTimeMinutes": metrics.get("resolutionTimeMinutes"),
        "executionToCloseMinutes": metrics.get("executionToCloseMinutes"),
        "responseMinutes": metrics.get("responseTimeMinutes"),
        "resolutionMinutes": metrics.get("resolutionTimeMinutes"),
        "updatedAt": now,
    }
    if not existing.get("recordedAt"):
        update_doc["recordedAt"] = now
    if not existing.get("firstObservedAt"):
        update_doc["firstObservedAt"] = now
    if outcome_status == "STABILIZED":
        update_doc["stabilizedAt"] = now
    if outcome_status == "REOPENED":
        update_doc["reopenedAt"] = now
    if outcome_status in {"STABILIZED", "PARTIALLY_RESOLVED", "RESOLVED", "FAILED"} and not existing.get("resolvedAt"):
        update_doc["resolvedAt"] = now

    db.recovery_outcomes.update_one(
        {"recoveryActionId": action["_id"]},
        {
            "$set": update_doc,
            "$setOnInsert": {
                "recoveryActionId": action["_id"],
                "recordedBy": user_id,
            },
        },
        upsert=True,
    )

    saved = db.recovery_outcomes.find_one({"recoveryActionId": action["_id"]})
    if saved is None:
        raise ValidationError("Failed to save recovery outcome.")

    log_audit(
        action="recovery_action.outcome_upserted",
        entity_type="RecoveryAction",
        entity_id=action_id,
        user_id=user_id,
        details={
            "recoveryActionCode": action.get("recoveryActionCode"),
            "outcomeStatus": outcome_status,
            "outcomeQuality": outcome_quality,
            "followUpNeeded": follow_up_needed,
            "responseTimeMinutes": metrics.get("responseTimeMinutes"),
            "resolutionTimeMinutes": metrics.get("resolutionTimeMinutes"),
        },
    )
    return saved


def reopen_recovery_action_for_follow_up(action_id: str, reason: str | None = None, user_id=None) -> None:
    action = get_recovery_action(action_id)
    if action is None:
        raise ValidationError("Recovery action not found.")

    current = str(action.get("status") or "").upper()
    if current not in CLOSED_STATUSES:
        raise ValidationError("Only closed recovery actions can be reopened for follow-up.")

    db = get_db()
    _ensure_indexes(db)

    outcome = db.recovery_outcomes.find_one({"recoveryActionId": action["_id"]}) or {}
    if not outcome:
        raise ValidationError("Outcome must be recorded before reopening.")
    if not bool(outcome.get("followUpNeeded")):
        raise ValidationError("Outcome is not marked for follow-up.")

    now = utcnow()
    history_entry = {
        "at": now,
        "from": current,
        "to": "IN_PROGRESS",
        "note": (reason or "Reopened for follow-up.").strip(),
        "userId": user_id,
    }

    db.recovery_actions.update_one(
        {"_id": action["_id"]},
        {
            "$set": {
                "status": "IN_PROGRESS",
                "closedAt": None,
                "updatedAt": now,
            },
            "$push": {"history": history_entry},
        },
    )

    db.recovery_outcomes.update_one(
        {"recoveryActionId": action["_id"]},
        {
            "$set": {
                "outcomeStatus": "REOPENED",
                "updatedAt": now,
                "reopenedAt": now,
                "evaluatedAt": now,
                "followUpNeeded": True,
                "followUpReason": (reason or outcome.get("followUpReason") or "Reopened for follow-up.").strip(),
            }
        },
    )

    log_audit(
        action="recovery_action.reopened_for_follow_up",
        entity_type="RecoveryAction",
        entity_id=action_id,
        user_id=user_id,
        details={
            "recoveryActionCode": action.get("recoveryActionCode"),
            "fromStatus": current,
            "toStatus": "IN_PROGRESS",
            "reason": history_entry["note"],
        },
    )


def get_recovery_effectiveness_snapshot(limit_patterns: int = 6) -> dict:
    db = get_db()
    _ensure_indexes(db)

    outcomes = list(db.recovery_outcomes.find({}).sort("updatedAt", -1))
    if not outcomes:
        return {
            "totalOutcomes": 0,
            "resolved": 0,
            "failed": 0,
            "followUp": 0,
            "pending": 0,
            "stabilized": 0,
            "partiallyResolved": 0,
            "reopened": 0,
            "notEvaluated": 0,
            "followUpNeeded": 0,
            "effectivenessRate": 0,
            "avgResponseMinutes": None,
            "avgResolutionMinutes": None,
            "byActionType": [],
            "byFacility": [],
            "byLane": [],
            "bySourceContext": [],
            "recurringPatterns": [],
        }

    action_ids = [o.get("recoveryActionId") for o in outcomes if isinstance(o.get("recoveryActionId"), ObjectId)]
    actions = {
        a["_id"]: a
        for a in db.recovery_actions.find(
            {"_id": {"$in": action_ids}},
            {
                "actionType": 1,
                "sourceContext": 1,
                "facilityId": 1,
                "laneId": 1,
                "recoveryActionCode": 1,
            },
        )
    }

    status_counts = {
        "NOT_EVALUATED": 0,
        "STABILIZED": 0,
        "PARTIALLY_RESOLVED": 0,
        "RESOLVED": 0,
        "FAILED": 0,
        "REOPENED": 0,
    }
    follow_up_needed = 0
    response_vals: list[int] = []
    resolution_vals: list[int] = []

    by_type: dict[str, dict] = {}
    by_facility: dict[str, dict] = {}
    by_lane: dict[str, dict] = {}
    by_source: dict[str, dict] = {}
    pattern_buckets: dict[tuple, dict] = {}

    for out in outcomes:
        action = actions.get(out.get("recoveryActionId")) or {}
        status = _safe_outcome_status(out.get("outcomeStatus"))
        status_counts[status] = status_counts.get(status, 0) + 1

        if bool(out.get("followUpNeeded")):
            follow_up_needed += 1

        response_val = out.get("responseTimeMinutes")
        if not isinstance(response_val, int):
            response_val = out.get("responseMinutes")
        if isinstance(response_val, int):
            response_vals.append(int(response_val))

        resolution_val = out.get("resolutionTimeMinutes")
        if not isinstance(resolution_val, int):
            resolution_val = out.get("resolutionMinutes")
        if isinstance(resolution_val, int):
            resolution_vals.append(int(resolution_val))

        _increment_effectiveness_bucket(by_type, action.get("actionType") or "UNSPECIFIED", status, out)
        _increment_effectiveness_bucket(by_source, action.get("sourceContext") or "UNSPECIFIED", status, out)

        fac_key = str(action.get("facilityId") or "")
        if fac_key:
            _increment_effectiveness_bucket(by_facility, fac_key, status, out)

        lane_key = str(action.get("laneId") or "")
        if lane_key:
            _increment_effectiveness_bucket(by_lane, lane_key, status, out)

        pattern_key = (
            action.get("actionType") or "UNSPECIFIED",
            action.get("sourceContext") or "UNSPECIFIED",
            fac_key,
            lane_key,
        )
        bucket = pattern_buckets.setdefault(
            pattern_key,
            {
                "actionType": pattern_key[0],
                "sourceContext": pattern_key[1],
                "facilityId": fac_key or None,
                "laneId": lane_key or None,
                "total": 0,
                "failed": 0,
                "followUp": 0,
            },
        )
        bucket["total"] += 1
        if status == "FAILED":
            bucket["failed"] += 1
        if status in {"PARTIALLY_RESOLVED", "REOPENED"} or bool(out.get("followUpNeeded")):
            bucket["followUp"] += 1

    recurring = [
        p
        for p in pattern_buckets.values()
        if p.get("total", 0) >= 2 and (p.get("failed", 0) + p.get("followUp", 0)) >= 2
    ]
    recurring.sort(key=lambda r: (r.get("failed", 0) + r.get("followUp", 0), r.get("total", 0)), reverse=True)

    evaluated_total = len(outcomes) - status_counts.get("NOT_EVALUATED", 0)
    successful_total = status_counts.get("RESOLVED", 0) + status_counts.get("STABILIZED", 0)

    return {
        "totalOutcomes": len(outcomes),
        "resolved": status_counts.get("RESOLVED", 0),
        "failed": status_counts.get("FAILED", 0),
        "followUp": status_counts.get("PARTIALLY_RESOLVED", 0) + status_counts.get("REOPENED", 0),
        "pending": status_counts.get("NOT_EVALUATED", 0),
        "stabilized": status_counts.get("STABILIZED", 0),
        "partiallyResolved": status_counts.get("PARTIALLY_RESOLVED", 0),
        "reopened": status_counts.get("REOPENED", 0),
        "notEvaluated": status_counts.get("NOT_EVALUATED", 0),
        "followUpNeeded": follow_up_needed,
        "effectivenessRate": _percent(successful_total, evaluated_total),
        "avgResponseMinutes": _avg_int(response_vals),
        "avgResolutionMinutes": _avg_int(resolution_vals),
        "byActionType": _finalize_bucket_rows(by_type, "actionType"),
        "byFacility": _finalize_bucket_rows(by_facility, "facilityId"),
        "byLane": _finalize_bucket_rows(by_lane, "laneId"),
        "bySourceContext": _finalize_bucket_rows(by_source, "sourceContext"),
        "recurringPatterns": recurring[: max(1, int(limit_patterns))],
    }


def get_recovery_summary() -> dict:
    db = get_db()
    _ensure_indexes(db)

    total = db.recovery_actions.count_documents({})
    open_total = db.recovery_actions.count_documents({"status": {"$in": list(ACTIVE_STATUSES)}})
    in_progress = db.recovery_actions.count_documents({"status": "IN_PROGRESS"})
    blocked = db.recovery_actions.count_documents({"status": "BLOCKED"})
    completed = db.recovery_actions.count_documents({"status": "COMPLETED"})
    effectiveness = get_recovery_effectiveness_snapshot(limit_patterns=4)

    return {
        "total": total,
        "open": open_total,
        "inProgress": in_progress,
        "blocked": blocked,
        "completed": completed,
        "resolvedOutcomes": effectiveness.get("resolved", 0),
        "failedOutcomes": effectiveness.get("failed", 0),
        "followUpOutcomes": effectiveness.get("partiallyResolved", 0) + effectiveness.get("reopened", 0),
        "effectivenessRate": effectiveness.get("effectivenessRate", 0),
        "avgResponseMinutes": effectiveness.get("avgResponseMinutes"),
        "avgResolutionMinutes": effectiveness.get("avgResolutionMinutes"),
    }


def get_open_counts_by_dimension(
    trip_ids: list,
    facility_ids: list,
    lane_ids: list,
) -> dict:
    db = get_db()
    _ensure_indexes(db)

    active_filter = {"status": {"$in": list(ACTIVE_STATUSES)}}

    trip_counts = _count_by_field(db, "tripId", trip_ids, active_filter)
    facility_counts = _count_by_field(db, "facilityId", facility_ids, active_filter)
    lane_counts = _count_by_field(db, "laneId", lane_ids, active_filter)

    total_open = db.recovery_actions.count_documents(active_filter)
    return {
        "trip": trip_counts,
        "facility": facility_counts,
        "lane": lane_counts,
        "totalOpen": total_open,
    }


def build_form_prefill(raw: dict | None = None) -> dict:
    raw = raw or {}
    return {
        "title": (raw.get("title") or "").strip(),
        "actionType": _safe_action_type(raw.get("actionType"), "HOLD_DELAY"),
        "priority": _safe_priority(raw.get("priority"), "MEDIUM"),
        "status": _safe_status(raw.get("status"), "DRAFT"),
        "sourceContext": (raw.get("source") or "MANUAL").strip().upper() or "MANUAL",
        "sourceRiskLevel": _safe_priority(raw.get("riskLevel"), "MEDIUM"),
        "sourceRiskReason": (raw.get("riskReason") or "").strip(),
        "tripId": (raw.get("tripId") or "").strip(),
        "facilityId": (raw.get("facilityId") or "").strip(),
        "laneId": (raw.get("laneId") or "").strip(),
        "exceptionCaseId": (raw.get("exceptionCaseId") or "").strip(),
        "planningCycleId": (raw.get("planningCycleId") or "").strip(),
        "tripPlanId": (raw.get("tripPlanId") or "").strip(),
        "targetVehicleId": (raw.get("targetVehicleId") or "").strip(),
        "targetGateId": (raw.get("targetGateId") or "").strip(),
        "owner": (raw.get("owner") or "").strip(),
        "decisionNotes": (raw.get("decisionNotes") or "").strip(),
    }


def _validate_recovery_action_data(data: dict) -> dict:
    require_fields(data, ["title", "actionType", "priority", "status"])

    title = (data.get("title") or "").strip()
    action_type = _normalized_action_type(data.get("actionType"))
    priority = _normalized_priority(data.get("priority"))
    status = _normalized_status(data.get("status"))

    if action_type == "EXTRA_TRIP" and not (data.get("tripPlanId") or "").strip():
        raise ValidationError("EXTRA_TRIP actions require a trip plan.")
    if action_type == "VEHICLE_REASSIGNMENT" and not (data.get("tripId") or "").strip():
        raise ValidationError("VEHICLE_REASSIGNMENT actions require a trip.")
    if action_type == "GATE_REASSIGNMENT":
        if not (data.get("tripId") or "").strip():
            raise ValidationError("GATE_REASSIGNMENT actions require a trip.")
        if not (data.get("targetGateId") or "").strip():
            raise ValidationError("GATE_REASSIGNMENT actions require a target gate.")
    if action_type == "LOCAL_REPLAN" and not (data.get("planningCycleId") or "").strip():
        raise ValidationError("LOCAL_REPLAN actions require a planning cycle.")

    trip_id = _optional_context_oid(data.get("tripId"), "Linked trip not found.", dispatch_svc.get_trip)
    facility_id = _optional_context_oid(data.get("facilityId"), "Linked facility not found.", network_svc.get_facility)
    lane_id = _optional_context_oid(data.get("laneId"), "Linked lane not found.", lane_svc.get_lane)
    exception_case_id = _optional_context_oid(data.get("exceptionCaseId"), "Linked exception case not found.", exc_svc.get_exception_case)
    planning_cycle_id = _optional_context_oid(data.get("planningCycleId"), "Linked planning cycle not found.", cycle_svc.get_cycle)
    trip_plan_id = _optional_context_oid(data.get("tripPlanId"), "Linked trip plan not found.", trip_plan_svc.get_trip_plan)
    target_vehicle_id = _optional_context_oid(data.get("targetVehicleId"), "Target vehicle not found.", _get_vehicle_by_oid_proxy)
    target_gate_id = _optional_context_oid(data.get("targetGateId"), "Target gate not found.", hub_ops_svc.get_gate)

    return {
        "title": title,
        "actionType": action_type,
        "priority": priority,
        "status": status,
        "sourceContext": (data.get("sourceContext") or "MANUAL").strip().upper() or "MANUAL",
        "sourceRiskLevel": _normalized_priority(data.get("sourceRiskLevel") or "MEDIUM"),
        "sourceRiskReason": (data.get("sourceRiskReason") or "").strip() or None,
        "tripId": trip_id,
        "facilityId": facility_id,
        "laneId": lane_id,
        "exceptionCaseId": exception_case_id,
        "planningCycleId": planning_cycle_id,
        "tripPlanId": trip_plan_id,
        "targetVehicleId": target_vehicle_id,
        "targetGateId": target_gate_id,
        "owner": (data.get("owner") or "").strip() or None,
        "decisionNotes": (data.get("decisionNotes") or "").strip() or None,
    }


def _attach_refs(rows: list[dict]) -> None:
    if not rows:
        return

    db = get_db()
    trip_ids = {r.get("tripId") for r in rows if r.get("tripId")}
    facility_ids = {r.get("facilityId") for r in rows if r.get("facilityId")}
    lane_ids = {r.get("laneId") for r in rows if r.get("laneId")}
    case_ids = {r.get("exceptionCaseId") for r in rows if r.get("exceptionCaseId")}
    plan_ids = {r.get("tripPlanId") for r in rows if r.get("tripPlanId")}

    trip_map = {
        t["_id"]: t
        for t in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1, "status": 1})
    } if trip_ids else {}

    facility_map = {
        f["_id"]: f
        for f in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
    } if facility_ids else {}

    lane_map = {
        l["_id"]: l
        for l in db.lanes.find({"_id": {"$in": list(lane_ids)}}, {"laneCode": 1})
    } if lane_ids else {}

    case_map = {
        c["_id"]: c
        for c in db.exception_cases.find({"_id": {"$in": list(case_ids)}}, {"caseCode": 1, "severity": 1, "status": 1})
    } if case_ids else {}

    plan_map = {
        p["_id"]: p
        for p in db.trip_plans.find({"_id": {"$in": list(plan_ids)}}, {"tripPlanCode": 1, "status": 1, "planningCycleId": 1})
    } if plan_ids else {}

    action_ids = [r.get("_id") for r in rows if r.get("_id")]
    outcome_map = {
        o.get("recoveryActionId"): o
        for o in db.recovery_outcomes.find({"recoveryActionId": {"$in": action_ids}})
    } if action_ids else {}

    for row in rows:
        row["_trip"] = trip_map.get(row.get("tripId"))
        row["_facility"] = facility_map.get(row.get("facilityId"))
        row["_lane"] = lane_map.get(row.get("laneId"))
        row["_exceptionCase"] = case_map.get(row.get("exceptionCaseId"))
        row["_tripPlan"] = plan_map.get(row.get("tripPlanId"))
        row["_outcome"] = outcome_map.get(row.get("_id"))
        _attach_outcome_metrics(row, row.get("_outcome"))


def _ensure_indexes(db):
    models.ensure_indexes(db)


def _count_by_field(db, field: str, ids: list, base_match: dict) -> dict[str, int]:
    valid_ids = [oid for oid in ids if isinstance(oid, ObjectId)]
    if not valid_ids:
        return {}

    rows = db.recovery_actions.aggregate(
        [
            {"$match": {**base_match, field: {"$in": valid_ids}}},
            {"$group": {"_id": f"${field}", "count": {"$sum": 1}}},
        ]
    )
    return {str(r["_id"]): int(r.get("count") or 0) for r in rows}


def _attach_outcome_metrics(action: dict, outcome: dict | None) -> None:
    outcome = outcome or {}
    response_minutes = outcome.get("responseTimeMinutes")
    if response_minutes is None:
        response_minutes = outcome.get("responseMinutes")

    resolution_minutes = outcome.get("resolutionTimeMinutes")
    if resolution_minutes is None:
        resolution_minutes = outcome.get("resolutionMinutes")

    if response_minutes is None:
        response_minutes = _compute_response_minutes(action)
    if resolution_minutes is None:
        resolution_minutes = _compute_resolution_minutes(action)

    action["_outcomeStatus"] = _safe_outcome_status(outcome.get("outcomeStatus") or "NOT_EVALUATED")
    action["_outcomeQuality"] = _safe_outcome_quality(outcome.get("outcomeQuality") or "UNKNOWN")
    action["_followUpNeeded"] = bool(outcome.get("followUpNeeded"))
    action["_responseMinutes"] = response_minutes
    action["_resolutionMinutes"] = resolution_minutes


def _collect_outcome_signals(db, action: dict) -> dict:
    exception_case_open = False
    if action.get("exceptionCaseId"):
        case = exc_svc.get_exception_case(str(action.get("exceptionCaseId")))
        exception_case_open = bool(case and str(case.get("status") or "").upper() in ACTIVE_EXCEPTION_STATUSES)

    trip = None
    trip_at_risk = False
    trip_open_exceptions = 0
    if action.get("tripId"):
        trip = dispatch_svc.get_trip(str(action.get("tripId")))
        if trip:
            trip_status = str(trip.get("status") or "").upper()
            trip_live = str(trip.get("liveExecutionStatus") or "").upper()
            trip_at_risk = trip_status == "EXCEPTION" or trip_live in AT_RISK_TRIP_LIVE_STATUSES
        trip_open_exceptions = db.exception_cases.count_documents(
            {
                "tripId": action.get("tripId"),
                "status": {"$in": list(ACTIVE_EXCEPTION_STATUSES)},
            }
        )

    recurring_issue = _has_recent_recurring_issue(db, action)

    return {
        "exceptionCaseOpen": exception_case_open,
        "tripAtRisk": trip_at_risk,
        "tripOpenExceptions": int(trip_open_exceptions),
        "recurringIssue": recurring_issue,
    }


def _derive_outcome_from_signals(action: dict, signals: dict) -> dict:
    status = str(action.get("status") or "").upper()

    if status in ACTIVE_STATUSES or status == "DRAFT":
        return {
            "outcomeStatus": "NOT_EVALUATED",
            "outcomeQuality": "UNKNOWN",
            "followUpNeeded": False,
            "followUpReason": None,
        }

    unresolved = bool(signals.get("exceptionCaseOpen")) or bool(signals.get("tripAtRisk")) or int(signals.get("tripOpenExceptions") or 0) > 0

    if status == "COMPLETED":
        if unresolved:
            return {
                "outcomeStatus": "PARTIALLY_RESOLVED",
                "outcomeQuality": "MIXED",
                "followUpNeeded": True,
                "followUpReason": "Underlying trip/exception risk remains active.",
            }
        if bool(signals.get("recurringIssue")):
            return {
                "outcomeStatus": "STABILIZED",
                "outcomeQuality": "MIXED",
                "followUpNeeded": True,
                "followUpReason": "Issue pattern repeated recently for same context.",
            }
        return {
            "outcomeStatus": "RESOLVED",
            "outcomeQuality": "GOOD",
            "followUpNeeded": False,
            "followUpReason": None,
        }

    if status in {"REJECTED", "CANCELLED"}:
        return {
            "outcomeStatus": "FAILED",
            "outcomeQuality": "POOR",
            "followUpNeeded": unresolved,
            "followUpReason": "Action closed without completed recovery execution." if unresolved else None,
        }

    return {
        "outcomeStatus": "NOT_EVALUATED",
        "outcomeQuality": "UNKNOWN",
        "followUpNeeded": False,
        "followUpReason": None,
    }


def _build_outcome_timing_metrics(action: dict, existing_outcome: dict) -> dict:
    response_minutes = existing_outcome.get("responseTimeMinutes")
    if response_minutes is None:
        response_minutes = existing_outcome.get("responseMinutes")

    resolution_minutes = existing_outcome.get("resolutionTimeMinutes")
    if resolution_minutes is None:
        resolution_minutes = existing_outcome.get("resolutionMinutes")

    execution_to_close_minutes = existing_outcome.get("executionToCloseMinutes")

    if response_minutes is None:
        response_minutes = _compute_response_minutes(action)
    if resolution_minutes is None:
        resolution_minutes = _compute_resolution_minutes(action)
    if execution_to_close_minutes is None:
        execution_to_close_minutes = _compute_execution_to_close_minutes(action)

    return {
        "responseTimeMinutes": response_minutes,
        "resolutionTimeMinutes": resolution_minutes,
        "executionToCloseMinutes": execution_to_close_minutes,
    }


def _compute_response_minutes(action: dict) -> int | None:
    created_at = _normalize_dt_for_math(action.get("createdAt"))
    if not isinstance(created_at, datetime):
        return None

    first_active_at = None
    history = list(action.get("history") or [])
    for row in history:
        to_status = str(row.get("to") or "").upper()
        at = _normalize_dt_for_math(row.get("at"))
        if to_status in {"APPROVED", "IN_PROGRESS", "BLOCKED", "MONITORING"} and isinstance(at, datetime):
            if first_active_at is None or at < first_active_at:
                first_active_at = at

    executed_at = _normalize_dt_for_math(action.get("executedAt"))
    if isinstance(executed_at, datetime):
        if first_active_at is None or executed_at < first_active_at:
            first_active_at = executed_at

    if not isinstance(first_active_at, datetime):
        return None
    return max(0, int((first_active_at - created_at).total_seconds() // 60))


def _compute_resolution_minutes(action: dict) -> int | None:
    created_at = _normalize_dt_for_math(action.get("createdAt"))
    if not isinstance(created_at, datetime):
        return None
    closed_at = _normalize_dt_for_math(action.get("closedAt") or action.get("updatedAt"))
    if not isinstance(closed_at, datetime):
        return None
    if str(action.get("status") or "").upper() not in CLOSED_STATUSES:
        return None
    return max(0, int((closed_at - created_at).total_seconds() // 60))


def _compute_execution_to_close_minutes(action: dict) -> int | None:
    executed_at = _normalize_dt_for_math(action.get("executedAt"))
    closed_at = _normalize_dt_for_math(action.get("closedAt"))
    if not isinstance(executed_at, datetime) or not isinstance(closed_at, datetime):
        return None
    return max(0, int((closed_at - executed_at).total_seconds() // 60))


def _has_recent_recurring_issue(db, action: dict, lookback_days: int = 14) -> bool:
    threshold = _normalize_dt_for_math(utcnow()) - timedelta(days=int(lookback_days))

    match = {
        "updatedAt": {"$gte": threshold},
        "outcomeStatus": {"$in": ["FAILED", "PARTIALLY_RESOLVED", "REOPENED", "FOLLOW_UP"]},
    }
    prev = list(db.recovery_outcomes.find(match, {"recoveryActionId": 1}))
    if not prev:
        return False

    prev_ids = [r.get("recoveryActionId") for r in prev if isinstance(r.get("recoveryActionId"), ObjectId)]
    if not prev_ids:
        return False

    action_match = {
        "_id": {"$in": prev_ids},
        "actionType": action.get("actionType"),
    }
    if action.get("_id"):
        action_match["_id"]["$ne"] = action.get("_id")
    if action.get("facilityId"):
        action_match["facilityId"] = action.get("facilityId")
    if action.get("laneId"):
        action_match["laneId"] = action.get("laneId")
    if action.get("sourceContext"):
        action_match["sourceContext"] = action.get("sourceContext")

    return db.recovery_actions.count_documents(action_match) > 0


def _increment_effectiveness_bucket(store: dict, key: str, status: str, outcome: dict) -> None:
    bucket = store.setdefault(
        key,
        {
            "total": 0,
            "resolved": 0,
            "stabilized": 0,
            "failed": 0,
            "partiallyResolved": 0,
            "reopened": 0,
            "followUp": 0,
            "notEvaluated": 0,
            "pending": 0,
            "followUpNeeded": 0,
            "resolutionMinutes": [],
        },
    )
    bucket["total"] += 1
    if status == "RESOLVED":
        bucket["resolved"] += 1
    elif status == "STABILIZED":
        bucket["stabilized"] += 1
    elif status == "FAILED":
        bucket["failed"] += 1
    elif status == "PARTIALLY_RESOLVED":
        bucket["partiallyResolved"] += 1
        bucket["followUp"] += 1
    elif status == "REOPENED":
        bucket["reopened"] += 1
        bucket["followUp"] += 1
    else:
        bucket["notEvaluated"] += 1
        bucket["pending"] += 1

    if bool(outcome.get("followUpNeeded")):
        bucket["followUpNeeded"] += 1
    resolution_val = outcome.get("resolutionTimeMinutes")
    if not isinstance(resolution_val, int):
        resolution_val = outcome.get("resolutionMinutes")
    if isinstance(resolution_val, int):
        bucket["resolutionMinutes"].append(int(resolution_val))


def _finalize_bucket_rows(store: dict, key_name: str) -> list[dict]:
    rows = []
    for key, bucket in store.items():
        total = int(bucket.get("total") or 0)
        resolved = int(bucket.get("resolved") or 0)
        rows.append(
            {
                key_name: key,
                "total": total,
                "resolved": resolved,
                "stabilized": int(bucket.get("stabilized") or 0),
                "failed": int(bucket.get("failed") or 0),
                "partiallyResolved": int(bucket.get("partiallyResolved") or 0),
                "reopened": int(bucket.get("reopened") or 0),
                "followUp": int(bucket.get("followUp") or 0),
                "notEvaluated": int(bucket.get("notEvaluated") or 0),
                "pending": int(bucket.get("pending") or 0),
                "followUpNeeded": int(bucket.get("followUpNeeded") or 0),
                "effectivenessRate": _percent(
                    resolved + int(bucket.get("stabilized") or 0),
                    max(0, total - int(bucket.get("notEvaluated") or 0)),
                ),
                "avgResolutionMinutes": _avg_int(bucket.get("resolutionMinutes") or []),
            }
        )

    rows.sort(key=lambda r: (r.get("total", 0), r.get("followUp", 0) + r.get("failed", 0)), reverse=True)
    return rows[:12]


def _avg_int(values: list[int]) -> int | None:
    clean = [int(v) for v in values if isinstance(v, int)]
    if not clean:
        return None
    return int(round(sum(clean) / len(clean)))


def _percent(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        return 0
    return int(round((float(numerator) / float(denominator)) * 100))


def _as_bool(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "on", "yes"}


def _normalize_dt_for_math(value) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _optional_context_oid(raw_val, not_found_error: str, getter):
    value = (raw_val or "").strip()
    if not value:
        return None
    if getter(value) is None:
        raise ValidationError(not_found_error)
    return _to_oid(value, "Invalid linked identifier.")


def _to_oid(value: str, err_msg: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise ValidationError(err_msg)


def _try_oid(value: str) -> ObjectId | None:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        return None


def _required_str_oid(value, err: str) -> str:
    if not value:
        raise ValidationError(err)
    return str(value)


def _normalized_action_type(value: str) -> str:
    v = str(value or "").strip().upper()
    if v not in ACTION_TYPES:
        raise ValidationError("Invalid recovery action type.")
    return v


def _normalized_priority(value: str) -> str:
    v = str(value or "").strip().upper()
    if v not in PRIORITIES:
        raise ValidationError("Invalid recovery priority.")
    return v


def _normalized_status(value: str) -> str:
    v = str(value or "").strip().upper()
    if v not in STATUSES:
        raise ValidationError("Invalid recovery status.")
    return v


def _normalized_outcome_status(value: str) -> str:
    v = str(value or "").strip().upper()
    v = LEGACY_OUTCOME_STATUS_ALIASES.get(v, v)
    if v not in OUTCOME_STATUSES:
        raise ValidationError("Invalid recovery outcome status.")
    return v


def _normalized_outcome_quality(value: str) -> str:
    v = str(value or "").strip().upper()
    if v not in OUTCOME_QUALITIES:
        raise ValidationError("Invalid recovery outcome quality.")
    return v


def _safe_outcome_status(value: str | None) -> str:
    try:
        return _normalized_outcome_status(value or "NOT_EVALUATED")
    except ValidationError:
        return "NOT_EVALUATED"


def _outcome_status_query_values(status: str) -> list[str]:
    normalized = _normalized_outcome_status(status)
    return OUTCOME_QUERY_ALIASES.get(normalized, [normalized])


def _safe_outcome_quality(value: str | None) -> str:
    try:
        return _normalized_outcome_quality(value or "UNKNOWN")
    except ValidationError:
        return "UNKNOWN"


def _safe_action_type(value: str | None, fallback: str) -> str:
    try:
        return _normalized_action_type(value or fallback)
    except ValidationError:
        return fallback


def _safe_priority(value: str | None, fallback: str) -> str:
    try:
        return _normalized_priority(value or fallback)
    except ValidationError:
        return fallback


def _safe_status(value: str | None, fallback: str) -> str:
    try:
        return _normalized_status(value or fallback)
    except ValidationError:
        return fallback


def _next_recovery_code(db, now: datetime) -> str:
    day_prefix = now.strftime("RA%Y%m%d")
    pattern = f"^{day_prefix}-"
    latest = db.recovery_actions.find_one(
        {"recoveryActionCode": {"$regex": pattern}},
        sort=[("recoveryActionCode", -1)],
        projection={"recoveryActionCode": 1},
    )
    if not latest:
        return f"{day_prefix}-001"
    prev = str(latest.get("recoveryActionCode") or "")
    try:
        seq = int(prev.split("-")[-1]) + 1
    except ValueError:
        seq = 1
    return f"{day_prefix}-{seq:03d}"


# Adapter helper to validate a vehicle id through dispatch layer without exposing raw db calls.
def _get_vehicle_by_oid_proxy(vehicle_id: str):
    oid = _try_oid(vehicle_id)
    if oid is None:
        return None
    return dispatch_svc._get_vehicle_by_oid(oid)

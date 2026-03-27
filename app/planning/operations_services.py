"""Operational cadence services for recurring planning and controlled replanning."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.validators import ValidationError, require_fields
from app.common.utils import utcnow
from app.extensions import get_db
from app.planning import cycle_services as cycle_svc
from app.planning import services as planning_svc


_SCOPE_TYPES = {"NETWORK", "FACILITY", "LANE_GROUP"}
_EXECUTION_TYPES = {"SCHEDULED", "MANUAL", "REPLAN", "RECOVERY"}
_EXECUTION_STATUSES = {"PENDING", "RUNNING", "COMPLETED", "FAILED", "CANCELLED"}
_CHANGE_TYPES = {
    "REGENERATED",
    "PROPOSAL_ADDED",
    "PROPOSAL_CANCELLED",
    "PROPOSAL_SPLIT",
    "PROPOSAL_MERGED",
    "VEHICLE_SUGGESTION_CHANGED",
    "FREEZE_OVERRIDE",
    "PLANNER_OVERRIDE",
}
_FREEZE_STATES = {"OPEN", "APPROACHING_FREEZE", "FROZEN", "OVERRIDDEN"}


def ensure_planning_operations_indexes() -> None:
    db = get_db()

    templates = db.plan_run_templates
    templates.create_index("templateCode", unique=True, name="ux_plan_run_template_code")
    templates.create_index("isActive", name="ix_plan_run_template_active")
    templates.create_index("scopeType", name="ix_plan_run_template_scope_type")
    templates.create_index("runTime", name="ix_plan_run_template_run_time")

    executions = db.plan_run_executions
    executions.create_index("planRunId", name="ix_plan_run_execution_plan_run")
    executions.create_index("templateId", name="ix_plan_run_execution_template")
    executions.create_index("executionType", name="ix_plan_run_execution_type")
    executions.create_index("triggeredAt", name="ix_plan_run_execution_triggered_at")
    executions.create_index("status", name="ix_plan_run_execution_status")

    changes = db.plan_run_change_logs
    changes.create_index("planRunId", name="ix_plan_run_change_log_plan_run")
    changes.create_index("changeType", name="ix_plan_run_change_log_type")
    changes.create_index("changedEntityType", name="ix_plan_run_change_log_entity_type")
    changes.create_index("changedAt", name="ix_plan_run_change_log_changed_at")


def list_plan_run_templates(active_only: bool = False) -> list[dict]:
    ensure_planning_operations_indexes()
    db = get_db()
    query = {"isActive": True} if active_only else {}
    templates = list(db.plan_run_templates.find(query).sort([("isActive", -1), ("templateCode", 1)]))
    _attach_template_facilities(templates)
    return templates


def get_plan_run_template(template_id: str) -> dict | None:
    ensure_planning_operations_indexes()
    db = get_db()
    try:
        oid = ObjectId(template_id)
    except (InvalidId, TypeError):
        return None
    template = db.plan_run_templates.find_one({"_id": oid})
    if template:
        _attach_template_facilities([template])
    return template


def create_plan_run_template(data: dict, user_id=None) -> str:
    ensure_planning_operations_indexes()
    doc = _build_template_doc(data)
    db = get_db()

    if db.plan_run_templates.find_one({"templateCode": doc["templateCode"]}, {"_id": 1}):
        raise ValidationError(f"Template code '{doc['templateCode']}' is already in use.")

    now = utcnow()
    doc["createdAt"] = now
    doc["updatedAt"] = now

    result = db.plan_run_templates.insert_one(doc)
    template_id = str(result.inserted_id)
    log_audit(
        action="plan_run_template.created",
        entity_type="PlanRunTemplate",
        entity_id=template_id,
        user_id=user_id,
        details={
            "templateCode": doc["templateCode"],
            "scopeType": doc["scopeType"],
            "cycleType": doc["cycleType"],
            "runTime": doc["runTime"],
        },
    )
    return template_id


def update_plan_run_template(template_id: str, data: dict, user_id=None) -> None:
    ensure_planning_operations_indexes()
    db = get_db()
    template = get_plan_run_template(template_id)
    if template is None:
        raise ValidationError("Plan run template not found.")

    doc = _build_template_doc(data)
    existing = db.plan_run_templates.find_one({"templateCode": doc["templateCode"]}, {"_id": 1})
    if existing and str(existing["_id"]) != str(template["_id"]):
        raise ValidationError(f"Template code '{doc['templateCode']}' is already in use.")

    doc["updatedAt"] = utcnow()
    db.plan_run_templates.update_one({"_id": template["_id"]}, {"$set": doc})

    log_audit(
        action="plan_run_template.updated",
        entity_type="PlanRunTemplate",
        entity_id=template_id,
        user_id=user_id,
        details={
            "templateCode": doc["templateCode"],
            "scopeType": doc["scopeType"],
            "cycleType": doc["cycleType"],
            "runTime": doc["runTime"],
        },
    )


def create_plan_run_from_template(
    template_id: str,
    user_id=None,
    for_date: datetime | None = None,
    next_matching: bool = False,
) -> dict:
    ensure_planning_operations_indexes()
    db = get_db()

    template = get_plan_run_template(template_id)
    if template is None:
        raise ValidationError("Plan run template not found.")
    if not bool(template.get("isActive", True)):
        raise ValidationError("Plan run template is inactive.")

    planning_date = _resolve_template_planning_date(template, for_date=for_date, next_matching=next_matching)
    cycle_code = _next_cycle_code_from_template(db, template, planning_date)

    scope_facility_id = template.get("scopeFacilityId")
    cycle_doc = {
        "cycleCode": cycle_code,
        "cycleType": template.get("cycleType"),
        "planningDate": planning_date,
        "scopeFacilityId": scope_facility_id,
        "status": "DRAFT",
        "startedAt": None,
        "publishedAt": None,
        "createdBy": user_id,
        "approvedBy": None,
        "notes": f"Generated from template {template.get('templateCode')}",
        "sourceTemplateId": template["_id"],
        "cadenceScopeType": template.get("scopeType"),
        "laneTypeFilter": template.get("laneTypeFilter"),
        "freezeMinutesBeforeDeparture": int(template.get("freezeMinutesBeforeDeparture") or 0),
        "defaultGenerationOptions": {
            "includeForecastUplift": bool(template.get("includeForecastByDefault", False)),
            "autoSuggestVehicles": bool(template.get("autoSuggestVehiclesByDefault", True)),
            "splitDedicatedHandlingSeparately": bool(template.get("splitPremiumByDefault", True)),
            "allowAdrMixingWarnings": bool(template.get("adrStrictModeByDefault", False)),
        },
        "createdAt": utcnow(),
        "updatedAt": utcnow(),
    }

    insert = db.planning_cycles.insert_one(cycle_doc)
    plan_run_id = str(insert.inserted_id)

    log_plan_change(
        plan_run_id=plan_run_id,
        change_type="REGENERATED",
        changed_entity_type="PlanningCycle",
        changed_entity_id=plan_run_id,
        old_value_summary=None,
        new_value_summary={
            "cycleCode": cycle_code,
            "sourceTemplateCode": template.get("templateCode"),
            "planningDate": planning_date.isoformat(),
        },
        reason="Created from cadence template",
        changed_by=user_id,
    )

    log_audit(
        action="plan_run.created_from_template",
        entity_type="PlanningCycle",
        entity_id=plan_run_id,
        user_id=user_id,
        details={
            "cycleCode": cycle_code,
            "templateId": str(template["_id"]),
            "templateCode": template.get("templateCode"),
            "planningDate": planning_date.isoformat(),
        },
    )

    return {"planRunId": plan_run_id, "cycleCode": cycle_code, "planningDate": planning_date}


def run_plan_generation_with_execution(
    cycle_id: str,
    raw_generation_options: dict,
    execution_type: str,
    user_id=None,
    reason: str | None = None,
    template_id: str | None = None,
    allow_freeze_override: bool = False,
) -> dict:
    ensure_planning_operations_indexes()
    normalized_type = str(execution_type or "MANUAL").strip().upper()
    if normalized_type not in _EXECUTION_TYPES:
        raise ValidationError("Invalid executionType.")

    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    freeze_state = get_plan_run_freeze_state(cycle_id)
    if freeze_state["state"] == "FROZEN" and not allow_freeze_override:
        raise ValidationError("Plan Run is frozen. Override reason is required.")

    options = dict(raw_generation_options or {})
    options["executionType"] = normalized_type

    if normalized_type == "REPLAN":
        options["markReplanGenerated"] = True

    if freeze_state["state"] == "FROZEN" and allow_freeze_override:
        override_reason = (reason or "").strip()
        if not override_reason:
            raise ValidationError("Freeze override requires a reason.")
        options["freezeOverride"] = True
        options["freezeOverrideReason"] = override_reason

    execution = _create_execution_record(
        cycle=cycle,
        template_id=template_id,
        execution_type=normalized_type,
        triggered_by=user_id,
        generation_options=options,
        reason=reason,
    )

    db = get_db()
    before = list(db.trip_plans.find({"planningCycleId": cycle["_id"]}))
    before_map = {_proposal_key(doc): doc for doc in before}

    try:
        summary = planning_svc.generate_trip_plan_proposals(
            cycle_id,
            raw_options=options,
            user_id=user_id,
        )
        after = list(db.trip_plans.find({"planningCycleId": cycle["_id"]}))
        after_map = {_proposal_key(doc): doc for doc in after}

        change_summary = _summarize_regeneration_changes(before_map, after_map, summary)

        _complete_execution_record(
            execution_id=execution["executionId"],
            status="COMPLETED",
            summary={
                **summary,
                "changeSummary": change_summary,
            },
        )

        _log_regeneration_changes(
            cycle_id=cycle_id,
            summary=change_summary,
            changed_by=user_id,
            reason=reason,
            freeze_override=bool(options.get("freezeOverride")),
        )

        if normalized_type == "REPLAN":
            db.planning_cycles.update_one(
                {"_id": cycle["_id"]},
                {
                    "$set": {
                        "status": "UNDER_REVIEW",
                        "lastReplanAt": utcnow(),
                        "updatedAt": utcnow(),
                    },
                    "$inc": {"replanCount": 1},
                },
            )

        return {
            "execution": {"executionId": execution["executionId"], "status": "COMPLETED", "executionType": normalized_type},
            "summary": summary,
            "changeSummary": change_summary,
        }
    except Exception as ex:
        _complete_execution_record(
            execution_id=execution["executionId"],
            status="FAILED",
            summary={"error": str(ex)},
        )
        raise


def list_plan_run_executions(plan_run_id: str, limit: int = 20) -> list[dict]:
    ensure_planning_operations_indexes()
    db = get_db()
    try:
        cycle_oid = ObjectId(plan_run_id)
    except (InvalidId, TypeError):
        return []
    return list(
        db.plan_run_executions.find({"planRunId": cycle_oid}).sort("triggeredAt", -1).limit(max(1, int(limit)))
    )


def log_plan_change(
    plan_run_id: str,
    change_type: str,
    changed_entity_type: str,
    changed_entity_id,
    old_value_summary,
    new_value_summary,
    reason: str | None,
    changed_by=None,
) -> None:
    ensure_planning_operations_indexes()

    normalized_change = str(change_type or "").strip().upper()
    if normalized_change not in _CHANGE_TYPES:
        raise ValidationError("Invalid changeType.")

    try:
        plan_oid = ObjectId(plan_run_id)
    except (InvalidId, TypeError):
        raise ValidationError("Invalid Plan Run id.")

    now = utcnow()
    db = get_db()
    db.plan_run_change_logs.insert_one(
        {
            "planRunId": plan_oid,
            "changeType": normalized_change,
            "changedEntityType": changed_entity_type,
            "changedEntityId": str(changed_entity_id) if changed_entity_id is not None else None,
            "oldValueSummary": old_value_summary,
            "newValueSummary": new_value_summary,
            "reason": (reason or "").strip() or None,
            "changedBy": changed_by,
            "changedAt": now,
            "createdAt": now,
            "updatedAt": now,
        }
    )


def list_plan_run_change_logs(plan_run_id: str, limit: int = 120) -> list[dict]:
    ensure_planning_operations_indexes()
    db = get_db()
    try:
        plan_oid = ObjectId(plan_run_id)
    except (InvalidId, TypeError):
        return []
    return list(
        db.plan_run_change_logs.find({"planRunId": plan_oid}).sort("changedAt", -1).limit(max(1, int(limit)))
    )


def get_plan_run_intervention_summary(plan_run_id: str) -> dict:
    ensure_planning_operations_indexes()
    db = get_db()
    try:
        plan_oid = ObjectId(plan_run_id)
    except (InvalidId, TypeError):
        return {
            "manualAdjustedProposalCount": 0,
            "replanGeneratedProposalCount": 0,
            "freezeOverrideCount": 0,
            "vehicleSuggestionOverrideCount": 0,
            "plannerOverrideCount": 0,
        }

    manual_adjusted = db.trip_plans.count_documents(
        {
            "planningCycleId": plan_oid,
            "$or": [
                {"status": "PLANNER_ADJUSTED"},
                {"plannerAdjustedFlag": True},
            ],
        }
    )
    replan_generated = db.trip_plans.count_documents(
        {
            "planningCycleId": plan_oid,
            "generationExecutionType": "REPLAN",
        }
    )

    freeze_override_count = db.plan_run_change_logs.count_documents(
        {"planRunId": plan_oid, "changeType": "FREEZE_OVERRIDE"}
    )
    vehicle_override_count = db.plan_run_change_logs.count_documents(
        {"planRunId": plan_oid, "changeType": "VEHICLE_SUGGESTION_CHANGED"}
    )
    planner_override_count = db.plan_run_change_logs.count_documents(
        {"planRunId": plan_oid, "changeType": "PLANNER_OVERRIDE"}
    )

    return {
        "manualAdjustedProposalCount": int(manual_adjusted),
        "replanGeneratedProposalCount": int(replan_generated),
        "freezeOverrideCount": int(freeze_override_count),
        "vehicleSuggestionOverrideCount": int(vehicle_override_count),
        "plannerOverrideCount": int(planner_override_count),
    }


def get_plan_run_freeze_state(plan_run_id: str) -> dict:
    cycle = cycle_svc.get_cycle(plan_run_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    ensure_planning_operations_indexes()
    db = get_db()

    freeze_minutes = int(cycle.get("freezeMinutesBeforeDeparture") or 0)
    if freeze_minutes <= 0 and cycle.get("sourceTemplateId"):
        template = db.plan_run_templates.find_one({"_id": cycle.get("sourceTemplateId")}, {"freezeMinutesBeforeDeparture": 1})
        if template and template.get("freezeMinutesBeforeDeparture") is not None:
            freeze_minutes = int(template.get("freezeMinutesBeforeDeparture") or 0)

    departures = list(
        db.trip_plans.find(
            {
                "planningCycleId": cycle["_id"],
                "status": {"$nin": ["CANCELLED", "REJECTED"]},
                "plannedDepartureAt": {"$ne": None},
            },
            {"plannedDepartureAt": 1},
        ).sort("plannedDepartureAt", 1).limit(1)
    )

    if not departures:
        return {
            "state": "OPEN",
            "freezeMinutesBeforeDeparture": freeze_minutes,
            "freezeAt": None,
            "earliestDepartureAt": None,
            "minutesToFreeze": None,
            "message": "No departure schedule yet; freeze window not started.",
        }

    earliest_departure = _normalize_dt_for_math(departures[0].get("plannedDepartureAt"))
    freeze_at = earliest_departure - timedelta(minutes=freeze_minutes)
    now = _normalize_dt_for_math(utcnow())
    minutes_to_freeze = int((freeze_at - now).total_seconds() // 60)

    override_until = _normalize_dt_for_math(cycle.get("freezeOverrideUntil"))
    override_active = bool(override_until and isinstance(override_until, datetime) and override_until > now)

    if override_active:
        state = "OVERRIDDEN"
    elif minutes_to_freeze <= 0:
        state = "FROZEN"
    elif minutes_to_freeze <= 120:
        state = "APPROACHING_FREEZE"
    else:
        state = "OPEN"

    message = {
        "OPEN": "Changes are fully open.",
        "APPROACHING_FREEZE": "Freeze window is approaching; prefer controlled changes.",
        "FROZEN": "Freeze window active. Change controls require override reason.",
        "OVERRIDDEN": "Freeze override is active for this Plan Run.",
    }[state]

    return {
        "state": state,
        "freezeMinutesBeforeDeparture": freeze_minutes,
        "freezeAt": freeze_at,
        "earliestDepartureAt": earliest_departure,
        "minutesToFreeze": minutes_to_freeze,
        "overrideUntil": override_until,
        "message": message,
    }


def apply_freeze_override(plan_run_id: str, reason: str, user_id=None, minutes: int = 45) -> dict:
    cycle = cycle_svc.get_cycle(plan_run_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    override_reason = (reason or "").strip()
    if not override_reason:
        raise ValidationError("Freeze override reason is required.")

    now = utcnow()
    override_until = now + timedelta(minutes=max(5, int(minutes)))

    db = get_db()
    db.planning_cycles.update_one(
        {"_id": cycle["_id"]},
        {
            "$set": {
                "freezeOverrideActive": True,
                "freezeOverrideReason": override_reason,
                "freezeOverrideBy": user_id,
                "freezeOverrideAt": now,
                "freezeOverrideUntil": override_until,
                "updatedAt": now,
            }
        },
    )

    log_plan_change(
        plan_run_id=plan_run_id,
        change_type="FREEZE_OVERRIDE",
        changed_entity_type="PlanningCycle",
        changed_entity_id=plan_run_id,
        old_value_summary={"freezeOverrideActive": bool(cycle.get("freezeOverrideActive"))},
        new_value_summary={"freezeOverrideActive": True, "freezeOverrideUntil": override_until.isoformat()},
        reason=override_reason,
        changed_by=user_id,
    )

    log_audit(
        action="plan_run.freeze_override_applied",
        entity_type="PlanningCycle",
        entity_id=plan_run_id,
        user_id=user_id,
        details={
            "reason": override_reason,
            "overrideUntil": override_until.isoformat(),
        },
    )

    return {
        "overrideUntil": override_until,
        "reason": override_reason,
    }


def list_planning_calendar_rows(hours_ahead: int = 48) -> list[dict]:
    ensure_planning_operations_indexes()
    db = get_db()

    now = utcnow()
    horizon = now + timedelta(hours=max(1, int(hours_ahead)))

    cycles = list(
        db.planning_cycles.find(
            {
                "planningDate": {
                    "$gte": (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0),
                    "$lte": horizon + timedelta(days=2),
                }
            }
        ).sort([("planningDate", 1), ("cycleCode", 1)])
    )

    template_map = {
        t["_id"]: t
        for t in db.plan_run_templates.find({}, {"templateCode": 1, "name": 1})
    }

    rows = []
    for cycle in cycles:
        freeze = get_plan_run_freeze_state(str(cycle["_id"]))
        template = template_map.get(cycle.get("sourceTemplateId"))
        executions = list_plan_run_executions(str(cycle["_id"]), limit=1)
        latest_execution = executions[0] if executions else None
        rows.append(
            {
                "cycle": cycle,
                "template": template,
                "freeze": freeze,
                "latestExecution": latest_execution,
                "isOverdue": _is_cycle_overdue(cycle, now),
            }
        )

    return rows


def list_upcoming_template_slots(hours_ahead: int = 48) -> list[dict]:
    ensure_planning_operations_indexes()
    now = utcnow()
    end = now + timedelta(hours=max(1, int(hours_ahead)))

    slots = []
    for template in list_plan_run_templates(active_only=True):
        run_time = _parse_run_time(template.get("runTime"))
        for day_delta in range(0, 4):
            day = (now + timedelta(days=day_delta)).replace(hour=0, minute=0, second=0, microsecond=0)
            if int(day.weekday()) not in set(template.get("dayOfWeekMask") or []):
                continue
            slot_dt = day + timedelta(hours=run_time.hour, minutes=run_time.minute)
            if now <= slot_dt <= end:
                slots.append(
                    {
                        "templateId": str(template["_id"]),
                        "templateCode": template.get("templateCode"),
                        "templateName": template.get("name"),
                        "scopeType": template.get("scopeType"),
                        "slotAt": slot_dt,
                    }
                )
    return sorted(slots, key=lambda item: item["slotAt"])[:40]


def _build_template_doc(data: dict) -> dict:
    require_fields(
        data,
        [
            "templateCode",
            "name",
            "scopeType",
            "cycleType",
            "runTime",
        ],
    )

    scope_type = str(data.get("scopeType") or "").strip().upper()
    if scope_type not in _SCOPE_TYPES:
        raise ValidationError("Invalid scopeType.")

    from app.common.enums import PlanningCycleType

    cycle_type = str(data.get("cycleType") or "").strip().upper()
    if cycle_type not in {c.value for c in PlanningCycleType}:
        raise ValidationError("Invalid cycleType.")

    run_time = _normalize_run_time(data.get("runTime"))
    day_mask = _normalize_day_mask(data.get("dayOfWeekMask"))

    scope_facility_id = None
    if scope_type == "FACILITY":
        raw_facility_id = str(data.get("scopeFacilityId") or "").strip()
        if not raw_facility_id:
            raise ValidationError("scopeFacilityId is required for FACILITY scope.")
        try:
            scope_facility_id = ObjectId(raw_facility_id)
        except (InvalidId, TypeError):
            raise ValidationError("Invalid scopeFacilityId.")

    lane_type_filter = (str(data.get("laneTypeFilter") or "").strip().upper() or None)
    if lane_type_filter == "ALL":
        lane_type_filter = None

    freeze_minutes = _safe_int(data.get("freezeMinutesBeforeDeparture"), default=0)
    if freeze_minutes < 0:
        raise ValidationError("freezeMinutesBeforeDeparture cannot be negative.")

    return {
        "templateCode": str(data.get("templateCode") or "").strip().upper(),
        "name": str(data.get("name") or "").strip(),
        "scopeType": scope_type,
        "scopeFacilityId": scope_facility_id,
        "laneTypeFilter": lane_type_filter,
        "cycleType": cycle_type,
        "runTime": run_time,
        "dayOfWeekMask": day_mask,
        "freezeMinutesBeforeDeparture": int(freeze_minutes),
        "includeForecastByDefault": _to_bool(data.get("includeForecastByDefault"), default=True),
        "autoSuggestVehiclesByDefault": _to_bool(data.get("autoSuggestVehiclesByDefault"), default=True),
        "splitPremiumByDefault": _to_bool(data.get("splitPremiumByDefault"), default=True),
        "adrStrictModeByDefault": _to_bool(data.get("adrStrictModeByDefault"), default=False),
        "isActive": _to_bool(data.get("isActive"), default=True),
    }


def _normalize_run_time(raw) -> str:
    value = str(raw or "").strip()
    if len(value) != 5 or ":" not in value:
        raise ValidationError("runTime must be in HH:MM format.")
    hour_s, minute_s = value.split(":", 1)
    try:
        hour = int(hour_s)
        minute = int(minute_s)
    except ValueError:
        raise ValidationError("runTime must be in HH:MM format.")
    if hour < 0 or hour > 23 or minute < 0 or minute > 59:
        raise ValidationError("runTime must be in HH:MM format.")
    return f"{hour:02d}:{minute:02d}"


def _normalize_day_mask(raw) -> list[int]:
    if isinstance(raw, list):
        values = raw
    elif isinstance(raw, str):
        values = [v.strip() for v in raw.split(",") if v.strip() != ""]
    else:
        values = []

    parsed = []
    for value in values:
        try:
            parsed.append(int(value))
        except (TypeError, ValueError):
            continue
    parsed = sorted({v for v in parsed if 0 <= v <= 6})
    if not parsed:
        return [0, 1, 2, 3, 4, 5, 6]
    return parsed


def _resolve_template_planning_date(template: dict, for_date: datetime | None, next_matching: bool) -> datetime:
    if for_date is None:
        base = utcnow()
    else:
        base = for_date if isinstance(for_date, datetime) else utcnow()

    base = base.astimezone(timezone.utc)
    day = base.replace(hour=0, minute=0, second=0, microsecond=0)

    day_mask = set(template.get("dayOfWeekMask") or [0, 1, 2, 3, 4, 5, 6])

    if not next_matching and int(day.weekday()) in day_mask:
        return day

    for step in range(0, 14):
        candidate = day + timedelta(days=step)
        if int(candidate.weekday()) in day_mask:
            return candidate

    raise ValidationError("Unable to find next matching planning date for template.")


def _next_cycle_code_from_template(db, template: dict, planning_date: datetime) -> str:
    prefix = str(template.get("templateCode") or "PLAN").strip().upper()
    date_part = planning_date.strftime("%Y%m%d")
    base = f"{prefix}-{date_part}"

    existing = db.planning_cycles.find_one({"cycleCode": base}, {"_id": 1})
    if not existing:
        return base

    for idx in range(2, 100):
        code = f"{base}-{idx:02d}"
        if db.planning_cycles.find_one({"cycleCode": code}, {"_id": 1}) is None:
            return code

    raise ValidationError("Unable to derive unique cycleCode from template.")


def _create_execution_record(cycle: dict, template_id: str | None, execution_type: str, triggered_by, generation_options: dict, reason: str | None) -> dict:
    db = get_db()
    now = utcnow()

    template_oid = None
    if template_id:
        try:
            template_oid = ObjectId(template_id)
        except (InvalidId, TypeError):
            template_oid = None

    doc = {
        "planRunId": cycle["_id"],
        "templateId": template_oid,
        "executionType": execution_type,
        "triggeredBy": triggered_by,
        "triggeredAt": now,
        "generationOptions": generation_options,
        "status": "RUNNING",
        "summary": {"reason": (reason or "").strip() or None},
        "createdAt": now,
        "updatedAt": now,
    }
    insert = db.plan_run_executions.insert_one(doc)
    return {"executionId": str(insert.inserted_id)}


def _complete_execution_record(execution_id: str, status: str, summary: dict) -> None:
    normalized_status = str(status or "").strip().upper()
    if normalized_status not in _EXECUTION_STATUSES:
        raise ValidationError("Invalid execution status.")

    db = get_db()
    try:
        oid = ObjectId(execution_id)
    except (InvalidId, TypeError):
        return

    db.plan_run_executions.update_one(
        {"_id": oid},
        {
            "$set": {
                "status": normalized_status,
                "summary": summary,
                "updatedAt": utcnow(),
            }
        },
    )


def _proposal_key(plan: dict) -> str:
    return "|".join(
        [
            str(plan.get("originFacilityId") or ""),
            str(plan.get("destinationFacilityId") or ""),
            str(plan.get("serviceStrategy") or ""),
            str(plan.get("proposalSequenceNo") or "1"),
            str(plan.get("estimatedTripCountForDemandGroup") or "1"),
        ]
    )


def _summarize_regeneration_changes(before_map: dict, after_map: dict, generation_summary: dict) -> dict:
    before_keys = set(before_map.keys())
    after_keys = set(after_map.keys())

    added_keys = after_keys - before_keys
    removed_keys = before_keys - after_keys
    common_keys = before_keys & after_keys

    vehicle_changed = 0
    for key in common_keys:
        if (before_map[key].get("suggestedVehicleId") or "") != (after_map[key].get("suggestedVehicleId") or ""):
            vehicle_changed += 1

    split_delta = int(generation_summary.get("splitDemandGroupCount") or 0) - int(
        len(
            {
                str(doc.get("proposalGroupCode"))
                for doc in before_map.values()
                if (doc.get("estimatedTripCountForDemandGroup") or 1) > 1 and doc.get("proposalGroupCode")
            }
        )
    )

    return {
        "proposalAddedCount": int(max(0, len(added_keys))),
        "proposalCancelledCount": int(max(0, len(removed_keys))),
        "proposalSplitCount": int(max(0, split_delta)),
        "proposalMergedCount": int(0),
        "vehicleSuggestionChangedCount": int(max(0, vehicle_changed)),
        "regeneratedCount": int(generation_summary.get("createdProposalCount") or 0),
    }


def _log_regeneration_changes(
    cycle_id: str,
    summary: dict,
    changed_by,
    reason: str | None,
    freeze_override: bool,
) -> None:
    if int(summary.get("regeneratedCount") or 0) > 0:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="REGENERATED",
            changed_entity_type="PlanningCycle",
            changed_entity_id=cycle_id,
            old_value_summary=None,
            new_value_summary={"regeneratedCount": int(summary.get("regeneratedCount") or 0)},
            reason=reason,
            changed_by=changed_by,
        )

    if int(summary.get("proposalAddedCount") or 0) > 0:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="PROPOSAL_ADDED",
            changed_entity_type="TripPlan",
            changed_entity_id=None,
            old_value_summary=None,
            new_value_summary={"count": int(summary.get("proposalAddedCount") or 0)},
            reason=reason,
            changed_by=changed_by,
        )

    if int(summary.get("proposalCancelledCount") or 0) > 0:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="PROPOSAL_CANCELLED",
            changed_entity_type="TripPlan",
            changed_entity_id=None,
            old_value_summary={"count": int(summary.get("proposalCancelledCount") or 0)},
            new_value_summary=None,
            reason=reason,
            changed_by=changed_by,
        )

    if int(summary.get("proposalSplitCount") or 0) > 0:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="PROPOSAL_SPLIT",
            changed_entity_type="TripPlan",
            changed_entity_id=None,
            old_value_summary=None,
            new_value_summary={"count": int(summary.get("proposalSplitCount") or 0)},
            reason=reason,
            changed_by=changed_by,
        )

    if int(summary.get("vehicleSuggestionChangedCount") or 0) > 0:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="VEHICLE_SUGGESTION_CHANGED",
            changed_entity_type="TripPlan",
            changed_entity_id=None,
            old_value_summary=None,
            new_value_summary={"count": int(summary.get("vehicleSuggestionChangedCount") or 0)},
            reason=reason,
            changed_by=changed_by,
        )

    if freeze_override:
        log_plan_change(
            plan_run_id=cycle_id,
            change_type="FREEZE_OVERRIDE",
            changed_entity_type="PlanningCycle",
            changed_entity_id=cycle_id,
            old_value_summary=None,
            new_value_summary={"freezeOverrideUsed": True},
            reason=reason,
            changed_by=changed_by,
        )


def _attach_template_facilities(templates: list[dict]) -> None:
    facility_ids = {t.get("scopeFacilityId") for t in templates if t.get("scopeFacilityId")}
    if not facility_ids:
        return
    db = get_db()
    facilities = {
        facility["_id"]: facility
        for facility in db.facilities.find(
            {"_id": {"$in": list(facility_ids)}},
            {"facilityCode": 1, "name": 1},
        )
    }
    for template in templates:
        template["_scopeFacility"] = facilities.get(template.get("scopeFacilityId"))


def _parse_run_time(value: str) -> datetime:
    time_str = _normalize_run_time(value)
    hour, minute = [int(p) for p in time_str.split(":", 1)]
    return datetime.now(timezone.utc).replace(hour=hour, minute=minute, second=0, microsecond=0)


def _is_cycle_overdue(cycle: dict, now: datetime) -> bool:
    status = str(cycle.get("status") or "")
    if status in {"RELEASED", "CLOSED", "CANCELLED"}:
        return False
    planning_date = cycle.get("planningDate")
    if not isinstance(planning_date, datetime):
        return False
    return planning_date < (now - timedelta(days=1))


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_bool(value, default: bool = False) -> bool:
    if value in (None, ""):
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    value_s = str(value).strip().lower()
    return value_s in {"1", "true", "yes", "on", "y"}


def _normalize_dt_for_math(value) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)

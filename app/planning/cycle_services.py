"""Service layer for PlanningCycle operations."""
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import PlanningCycleType, PlanningCycleStatus
from app.common.utils import make_timestamps, update_timestamp
from app.common.validators import ValidationError, require_fields
from app.network import services as facility_svc


# ──────────────────────────────────────────────────────────────
# Queries
# ──────────────────────────────────────────────────────────────

def list_cycles(status_filter: str | None = None) -> list:
    db = get_db()
    query = {}
    if status_filter:
        query["status"] = status_filter
    cycles = list(db.planning_cycles.find(query).sort("planningDate", -1))
    _attach_scope_facilities(cycles)
    return cycles


def get_cycle(cycle_id: str) -> dict | None:
    db = get_db()
    try:
        oid = ObjectId(cycle_id)
    except (InvalidId, TypeError):
        return None
    cycle = db.planning_cycles.find_one({"_id": oid})
    if cycle:
        _attach_scope_facilities([cycle])
    return cycle


def get_cycle_by_code(code: str) -> dict | None:
    db = get_db()
    return db.planning_cycles.find_one({"cycleCode": code})


# ──────────────────────────────────────────────────────────────
# Mutations
# ──────────────────────────────────────────────────────────────

def create_cycle(data: dict, user_id=None) -> str:
    _validate_cycle_data(data)

    normalized = data["cycleCode"].strip().upper()
    if get_cycle_by_code(normalized):
        raise ValidationError(f"Cycle code '{normalized}' is already in use.")

    doc = _build_cycle_doc(data)
    doc.update(make_timestamps())

    db = get_db()
    result = db.planning_cycles.insert_one(doc)
    inserted_id = str(result.inserted_id)

    log_audit(
        action="planning_cycle.created",
        entity_type="PlanningCycle",
        entity_id=inserted_id,
        user_id=user_id,
        details={"cycleCode": doc["cycleCode"]},
    )
    return inserted_id


def update_cycle(cycle_id: str, data: dict, user_id=None) -> None:
    cycle = get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Planning cycle not found.")

    _validate_cycle_data(data)

    normalized = data["cycleCode"].strip().upper()
    existing = get_cycle_by_code(normalized)
    if existing and str(existing["_id"]) != cycle_id:
        raise ValidationError(f"Cycle code '{normalized}' is already in use.")

    update_fields = _build_cycle_doc(data)
    update_fields.update(update_timestamp())

    db = get_db()
    db.planning_cycles.update_one({"_id": cycle["_id"]}, {"$set": update_fields})

    log_audit(
        action="planning_cycle.updated",
        entity_type="PlanningCycle",
        entity_id=cycle_id,
        user_id=user_id,
        details={"cycleCode": normalized},
    )


# ──────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────

def _validate_cycle_data(data: dict) -> None:
    require_fields(data, ["cycleCode", "cycleType", "planningDate", "status"])

    cycle_types = {t.value for t in PlanningCycleType}
    if data.get("cycleType") not in cycle_types:
        raise ValidationError(f"Invalid cycle type: {data.get('cycleType')}")

    statuses = {s.value for s in PlanningCycleStatus}
    if data.get("status") not in statuses:
        raise ValidationError(f"Invalid status: {data.get('status')}")

    scope_id = data.get("scopeFacilityId", "").strip()
    if scope_id:
        fac = facility_svc.get_facility(scope_id)
        if fac is None:
            raise ValidationError("Scope facility not found.")


def _build_cycle_doc(data: dict) -> dict:
    scope_id = data.get("scopeFacilityId", "").strip()

    def _parse_dt(val):
        if not val:
            return None
        if isinstance(val, datetime):
            return val
        try:
            return datetime.fromisoformat(str(val).replace("Z", "+00:00"))
        except ValueError:
            return None

    planning_date = _parse_dt(data.get("planningDate"))

    return {
        "cycleCode":        data["cycleCode"].strip().upper(),
        "cycleType":        data["cycleType"],
        "planningDate":     planning_date,
        "scopeFacilityId":  ObjectId(scope_id) if scope_id else None,
        "status":           data["status"],
        "startedAt":        _parse_dt(data.get("startedAt")),
        "publishedAt":      _parse_dt(data.get("publishedAt")),
        "createdBy":        data.get("createdBy", "").strip() or None,
        "approvedBy":       data.get("approvedBy", "").strip() or None,
        "notes":            data.get("notes", "").strip() or None,
    }


def _attach_scope_facilities(cycles: list) -> None:
    ids = {c.get("scopeFacilityId") for c in cycles if c.get("scopeFacilityId")}
    if not ids:
        return
    db = get_db()
    facilities = {
        f["_id"]: f
        for f in db.facilities.find(
            {"_id": {"$in": list(ids)}},
            {"facilityCode": 1, "name": 1, "city": 1},
        )
    }
    for cycle in cycles:
        fid = cycle.get("scopeFacilityId")
        cycle["_scopeFacility"] = facilities.get(fid)

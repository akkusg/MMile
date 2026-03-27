"""Service layer for TripPlan operations."""
from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import TripPlanStatus, ServiceStrategy
from app.common.utils import make_timestamps, update_timestamp
from app.common.validators import ValidationError, require_fields
from app.network import services as facility_svc
from app.planning import cycle_services as cycle_svc


_PRE_APPROVAL_EDITABLE_STATUSES = {
    TripPlanStatus.DRAFT.value,
    TripPlanStatus.SYSTEM_PROPOSED.value,
    TripPlanStatus.PLANNER_ADJUSTED.value,
}

_REVIEWABLE_STATUSES = set(_PRE_APPROVAL_EDITABLE_STATUSES)

_TERMINAL_STATUSES = {
    TripPlanStatus.REJECTED.value,
    TripPlanStatus.CONVERTED.value,
    TripPlanStatus.PUBLISHED.value,
    TripPlanStatus.CANCELLED.value,
}


# ──────────────────────────────────────────────────────────────
# Queries
# ──────────────────────────────────────────────────────────────

def list_trip_plans(cycle_id: str) -> list:
    db = get_db()
    try:
        oid = ObjectId(cycle_id)
    except (InvalidId, TypeError):
        return []
    plans = list(db.trip_plans.find({"planningCycleId": oid}).sort("tripPlanCode", 1))
    _attach_refs(plans)
    return plans


def list_trip_plans_for_board(
    cycle_id: str,
    origin_facility_id: str | None = None,
    destination_facility_id: str | None = None,
    status: str | None = None,
    service_strategy: str | None = None,
    sort_by: str = "plannedDepartureAt",
    sort_dir: str = "asc",
) -> list:
    """Filtered/sorted query for the Nightly Planning Board view."""
    db = get_db()
    try:
        cycle_oid = ObjectId(cycle_id)
    except (InvalidId, TypeError):
        return []

    query = {"planningCycleId": cycle_oid}

    if origin_facility_id:
        try:
            query["originFacilityId"] = ObjectId(origin_facility_id)
        except (InvalidId, TypeError):
            return []

    if destination_facility_id:
        try:
            query["destinationFacilityId"] = ObjectId(destination_facility_id)
        except (InvalidId, TypeError):
            return []

    if status:
        query["status"] = status

    if service_strategy:
        query["serviceStrategy"] = service_strategy

    sort_whitelist = {
        "plannedDepartureAt": "plannedDepartureAt",
        "plannedArrivalAt": "plannedArrivalAt",
        "targetLoadFactor": "targetLoadFactor",
        "plannedParcelCount": "plannedParcelCount",
    }
    sort_field = sort_whitelist.get(sort_by, "plannedDepartureAt")
    direction = 1 if str(sort_dir).lower() != "desc" else -1

    plans = list(db.trip_plans.find(query).sort(sort_field, direction))
    _attach_refs(plans)
    return plans


def get_trip_plan(plan_id: str) -> dict | None:
    db = get_db()
    try:
        oid = ObjectId(plan_id)
    except (InvalidId, TypeError):
        return None
    plan = db.trip_plans.find_one({"_id": oid})
    if plan:
        _attach_refs([plan])
    return plan


def get_trip_plan_by_code(code: str) -> dict | None:
    db = get_db()
    return db.trip_plans.find_one({"tripPlanCode": code})


# ──────────────────────────────────────────────────────────────
# Mutations
# ──────────────────────────────────────────────────────────────

def create_trip_plan(data: dict, user_id=None) -> str:
    _validate_trip_plan_data(data)

    normalized = data["tripPlanCode"].strip().upper()
    if get_trip_plan_by_code(normalized):
        raise ValidationError(f"Trip plan code '{normalized}' is already in use.")

    doc = _build_trip_plan_doc(data)
    doc.update(make_timestamps())

    db = get_db()
    result = db.trip_plans.insert_one(doc)
    inserted_id = str(result.inserted_id)

    log_audit(
        action="trip_plan.created",
        entity_type="TripPlan",
        entity_id=inserted_id,
        user_id=user_id,
        details={"tripPlanCode": doc["tripPlanCode"]},
    )
    return inserted_id


def update_trip_plan(plan_id: str, data: dict, user_id=None) -> None:
    plan = get_trip_plan(plan_id)
    if plan is None:
        raise ValidationError("Trip plan not found.")

    current_status = str(plan.get("status") or "")
    if current_status not in _PRE_APPROVAL_EDITABLE_STATUSES:
        raise ValidationError(
            "This trip proposal is locked. Only pre-approval proposals can be edited directly."
        )

    requested_status = str(data.get("status") or "")
    if requested_status and requested_status not in _PRE_APPROVAL_EDITABLE_STATUSES:
        raise ValidationError(
            "Use review actions to approve, reject, or convert this trip proposal."
        )

    _validate_trip_plan_data(data)

    normalized = data["tripPlanCode"].strip().upper()
    existing = get_trip_plan_by_code(normalized)
    if existing and str(existing["_id"]) != plan_id:
        raise ValidationError(f"Trip plan code '{normalized}' is already in use.")

    update_fields = _build_trip_plan_doc(data)
    if current_status == TripPlanStatus.SYSTEM_PROPOSED.value:
        update_fields["status"] = TripPlanStatus.PLANNER_ADJUSTED.value
    update_fields.update(update_timestamp())
    update_fields["plannerAdjustedFlag"] = True
    update_fields["plannerAdjustedBy"] = user_id
    update_fields["plannerAdjustedAt"] = datetime.utcnow()
    update_fields["plannerInterventionState"] = "PLANNER_ADJUSTED"

    db = get_db()
    db.trip_plans.update_one({"_id": plan["_id"]}, {"$set": update_fields})

    log_audit(
        action="trip_plan.updated",
        entity_type="TripPlan",
        entity_id=plan_id,
        user_id=user_id,
        details={"tripPlanCode": normalized},
    )


def is_trip_plan_editable(plan: dict | None) -> bool:
    if not plan:
        return False
    return str(plan.get("status") or "") in _PRE_APPROVAL_EDITABLE_STATUSES


def get_review_action_state(plan: dict | None) -> dict:
    if not plan:
        return {
            "canEdit": False,
            "canApprove": False,
            "canReject": False,
            "canSendBack": False,
            "canConvert": False,
            "blockers": ["Trip proposal not found."],
        }

    status = str(plan.get("status") or "")
    blockers = []
    if plan.get("compatibilityStatus") == "BLOCKED":
        blockers.append("Compatibility is blocked; review split and handling constraints.")
    if plan.get("laneResolvedFlag") is False:
        blockers.append("Lane is unresolved.")

    return {
        "canEdit": status in _PRE_APPROVAL_EDITABLE_STATUSES,
        "canApprove": status in _REVIEWABLE_STATUSES and not blockers,
        "canReject": status not in _TERMINAL_STATUSES,
        "canSendBack": status not in _TERMINAL_STATUSES,
        "canConvert": status == TripPlanStatus.APPROVED.value,
        "blockers": blockers,
    }


def apply_review_action(plan_id: str, action: str, note: str | None = None, user_id=None) -> dict:
    plan = get_trip_plan(plan_id)
    if plan is None:
        raise ValidationError("Trip plan not found.")

    normalized_action = str(action or "").strip().lower()
    if normalized_action not in {"approve", "reject", "send_back"}:
        raise ValidationError("Invalid review action.")

    state = get_review_action_state(plan)
    if normalized_action == "approve" and not state["canApprove"]:
        blockers = "; ".join(state["blockers"]) if state["blockers"] else "Not in approvable status."
        raise ValidationError(f"Trip proposal cannot be approved. {blockers}")
    if normalized_action == "reject" and not state["canReject"]:
        raise ValidationError("Trip proposal cannot be rejected from its current status.")
    if normalized_action == "send_back" and not state["canSendBack"]:
        raise ValidationError("Trip proposal cannot be sent back from its current status.")

    now = datetime.utcnow()
    current_status = str(plan.get("status") or "")

    if normalized_action == "approve":
        target_status = TripPlanStatus.APPROVED.value
    elif normalized_action == "reject":
        target_status = TripPlanStatus.REJECTED.value
    else:
        target_status = TripPlanStatus.PLANNER_ADJUSTED.value

    event = {
        "action": normalized_action,
        "fromStatus": current_status,
        "toStatus": target_status,
        "note": (note or "").strip() or None,
        "at": now,
        "by": user_id,
    }

    set_fields = {
        "status": target_status,
        "updatedAt": now,
        "latestReviewAction": normalized_action,
        "latestReviewNote": event["note"],
        "latestReviewAt": now,
    }
    if normalized_action == "approve":
        set_fields["approvedAt"] = now
        set_fields["approvedBy"] = user_id
    if normalized_action == "reject":
        set_fields["rejectedAt"] = now
        set_fields["rejectedBy"] = user_id

    db = get_db()
    db.trip_plans.update_one(
        {"_id": plan["_id"]},
        {
            "$set": set_fields,
            "$push": {"reviewHistory": event},
        },
    )

    log_audit(
        action=f"trip_plan.review_{normalized_action}",
        entity_type="TripPlan",
        entity_id=plan_id,
        user_id=user_id,
        details={
            "tripPlanCode": plan.get("tripPlanCode"),
            "fromStatus": current_status,
            "toStatus": target_status,
            "note": event["note"],
        },
    )
    return get_trip_plan(plan_id) or {}


def convert_trip_plan_to_trip(plan_id: str, trip_code: str | None = None, user_id=None) -> dict:
    plan = get_trip_plan(plan_id)
    if plan is None:
        raise ValidationError("Trip plan not found.")

    if str(plan.get("status") or "") != TripPlanStatus.APPROVED.value:
        raise ValidationError("Only approved trip proposals can be converted to trips.")

    if plan.get("compatibilityStatus") == "BLOCKED":
        raise ValidationError("Blocked compatibility proposals cannot be converted until corrected.")

    from app.dispatch import services as dispatch_svc

    existing_trip = dispatch_svc.get_trip_by_trip_plan_id(plan_id)
    trip_id = None
    trip_code_used = None
    already_existed = False

    if existing_trip:
        already_existed = True
        trip_id = str(existing_trip["_id"])
        trip_code_used = existing_trip.get("tripCode")
    else:
        requested_trip_code = (trip_code or "").strip().upper() or _suggest_trip_code(plan)
        trip_id = dispatch_svc.create_trip_from_trip_plan(
            {
                "tripPlanId": plan_id,
                "tripCode": requested_trip_code,
            },
            user_id=user_id,
        )
        created_trip = dispatch_svc.get_trip(trip_id)
        trip_code_used = (created_trip or {}).get("tripCode") or requested_trip_code

    now = datetime.utcnow()
    event = {
        "action": "convert",
        "fromStatus": plan.get("status"),
        "toStatus": TripPlanStatus.CONVERTED.value,
        "at": now,
        "by": user_id,
        "tripId": ObjectId(trip_id),
        "tripCode": trip_code_used,
        "alreadyExisted": already_existed,
    }

    db = get_db()
    db.trip_plans.update_one(
        {"_id": plan["_id"]},
        {
            "$set": {
                "status": TripPlanStatus.CONVERTED.value,
                "convertedTripId": ObjectId(trip_id),
                "convertedTripCode": trip_code_used,
                "convertedAt": now,
                "updatedAt": now,
                "latestReviewAction": "convert",
                "latestReviewAt": now,
            },
            "$push": {"reviewHistory": event},
        },
    )

    log_audit(
        action="trip_plan.converted",
        entity_type="TripPlan",
        entity_id=plan_id,
        user_id=user_id,
        details={
            "tripPlanCode": plan.get("tripPlanCode"),
            "tripId": trip_id,
            "tripCode": trip_code_used,
            "alreadyExisted": already_existed,
        },
    )

    return {
        "tripId": trip_id,
        "tripCode": trip_code_used,
        "alreadyExisted": already_existed,
    }


def _suggest_trip_code(plan: dict) -> str:
    from app.dispatch import services as dispatch_svc

    raw_plan_code = (plan.get("tripPlanCode") or "TRIP").strip().upper()
    if raw_plan_code.startswith("TP-"):
        base = f"TR-{raw_plan_code[3:]}"
    else:
        base = f"TR-{raw_plan_code}"
    base = base[:40]

    if not dispatch_svc.get_trip_by_code(base):
        return base

    for idx in range(2, 500):
        suffix = f"-{idx}"
        candidate = f"{base[:40 - len(suffix)]}{suffix}"
        if not dispatch_svc.get_trip_by_code(candidate):
            return candidate

    raise ValidationError("Unable to find an available trip code for conversion.")


# ──────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────

def _validate_trip_plan_data(data: dict) -> None:
    require_fields(data, [
        "tripPlanCode", "planningCycleId", "laneId",
        "originFacilityId", "destinationFacilityId",
        "plannedDepartureAt", "plannedArrivalAt",
        "serviceStrategy", "status",
    ])

    # Status
    statuses = {s.value for s in TripPlanStatus}
    if data.get("status") not in statuses:
        raise ValidationError(f"Invalid status: {data.get('status')}")

    # Service strategy
    strategies = {s.value for s in ServiceStrategy}
    if data.get("serviceStrategy") not in strategies:
        raise ValidationError(f"Invalid service strategy: {data.get('serviceStrategy')}")

    # Planning cycle exists
    cycle = cycle_svc.get_cycle(data["planningCycleId"])
    if cycle is None:
        raise ValidationError("Planning cycle not found.")

    # Lane exists
    db = get_db()
    try:
        lane_oid = ObjectId(data["laneId"])
    except (InvalidId, TypeError):
        raise ValidationError("Invalid lane ID.")
    lane = db.lanes.find_one({"_id": lane_oid})
    if lane is None:
        raise ValidationError("Lane not found.")

    # Facilities exist
    orig = facility_svc.get_facility(data["originFacilityId"])
    if orig is None:
        raise ValidationError("Origin facility not found.")
    dest = facility_svc.get_facility(data["destinationFacilityId"])
    if dest is None:
        raise ValidationError("Destination facility not found.")

    # Origin ≠ destination
    if data["originFacilityId"] == data["destinationFacilityId"]:
        raise ValidationError("Origin and destination facilities must be different.")

    # Lane consistency — origin and destination must match the lane's facilities
    if str(lane.get("originFacilityId")) != str(ObjectId(data["originFacilityId"])):
        raise ValidationError("Origin facility does not match the selected lane's origin.")
    if str(lane.get("destinationFacilityId")) != str(ObjectId(data["destinationFacilityId"])):
        raise ValidationError("Destination facility does not match the selected lane's destination.")

    # Departure before arrival
    dep = _parse_dt(data.get("plannedDepartureAt"))
    arr = _parse_dt(data.get("plannedArrivalAt"))
    if dep and arr and arr <= dep:
        raise ValidationError("Planned arrival must be later than planned departure.")

    # Non-negative numeric fields
    for field in ("plannedWeightKg", "plannedVolumeM3", "plannedLoadUnits", "plannedParcelCount"):
        val = data.get(field, "")
        if val != "" and val is not None:
            try:
                if float(val) < 0:
                    raise ValidationError(f"{field} cannot be negative.")
            except (ValueError, TypeError):
                raise ValidationError(f"{field} must be a number.")

    # Target load factor 0-1
    tlf = data.get("targetLoadFactor", "")
    if tlf != "" and tlf is not None:
        try:
            v = float(tlf)
            if not (0.0 <= v <= 1.0):
                raise ValidationError("targetLoadFactor must be between 0.0 and 1.0.")
        except (ValueError, TypeError):
            raise ValidationError("targetLoadFactor must be a number.")


def _build_trip_plan_doc(data: dict) -> dict:
    def _oid(val):
        try:
            return ObjectId(val)
        except (InvalidId, TypeError):
            return None

    def _float(val):
        if val is None or val == "":
            return None
        try:
            return float(val)
        except (ValueError, TypeError):
            return None

    def _int(val):
        if val is None or val == "":
            return None
        try:
            return int(val)
        except (ValueError, TypeError):
            return None

    return {
        "tripPlanCode":           data["tripPlanCode"].strip().upper(),
        "planningCycleId":        _oid(data["planningCycleId"]),
        "laneId":                 _oid(data["laneId"]),
        "originFacilityId":       _oid(data["originFacilityId"]),
        "destinationFacilityId":  _oid(data["destinationFacilityId"]),
        "plannedDepartureAt":     _parse_dt(data.get("plannedDepartureAt")),
        "plannedArrivalAt":       _parse_dt(data.get("plannedArrivalAt")),
        "requiredArrivalWaveCode": data.get("requiredArrivalWaveCode", "").strip() or None,
        "vehicleTypeName":        data.get("vehicleTypeName", "").strip() or None,
        "serviceStrategy":        data["serviceStrategy"],
        "plannedWeightKg":        _float(data.get("plannedWeightKg")),
        "plannedVolumeM3":        _float(data.get("plannedVolumeM3")),
        "plannedLoadUnits":       _int(data.get("plannedLoadUnits")),
        "plannedParcelCount":     _int(data.get("plannedParcelCount")),
        "targetLoadFactor":       _float(data.get("targetLoadFactor")),
        "status":                 data["status"],
        "planningNotes":          data.get("planningNotes", "").strip() or None,
    }


def _parse_dt(val) -> datetime | None:
    if not val:
        return None
    if isinstance(val, datetime):
        return val
    try:
        return datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    except ValueError:
        return None


def _attach_refs(plans: list) -> None:
    """Hydrate _lane, _originFacility, _destinationFacility, _cycle display objects."""
    if not plans:
        return
    db = get_db()

    lane_ids = {p["laneId"] for p in plans if p.get("laneId")}
    fac_ids = set()
    for p in plans:
        if p.get("originFacilityId"):
            fac_ids.add(p["originFacilityId"])
        if p.get("destinationFacilityId"):
            fac_ids.add(p["destinationFacilityId"])
    cycle_ids = {p["planningCycleId"] for p in plans if p.get("planningCycleId")}

    lanes = {
        l["_id"]: l for l in db.lanes.find(
            {"_id": {"$in": list(lane_ids)}},
            {"laneCode": 1, "laneType": 1},
        )
    } if lane_ids else {}

    facilities = {
        f["_id"]: f for f in db.facilities.find(
            {"_id": {"$in": list(fac_ids)}},
            {"facilityCode": 1, "name": 1, "city": 1},
        )
    } if fac_ids else {}

    cycles = {
        c["_id"]: c for c in db.planning_cycles.find(
            {"_id": {"$in": list(cycle_ids)}},
            {"cycleCode": 1, "cycleType": 1, "planningDate": 1},
        )
    } if cycle_ids else {}

    for plan in plans:
        plan["_lane"] = lanes.get(plan.get("laneId"))
        plan["_originFacility"] = facilities.get(plan.get("originFacilityId"))
        plan["_destinationFacility"] = facilities.get(plan.get("destinationFacilityId"))
        plan["_cycle"] = cycles.get(plan.get("planningCycleId"))

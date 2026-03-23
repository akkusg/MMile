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

    _validate_trip_plan_data(data)

    normalized = data["tripPlanCode"].strip().upper()
    existing = get_trip_plan_by_code(normalized)
    if existing and str(existing["_id"]) != plan_id:
        raise ValidationError(f"Trip plan code '{normalized}' is already in use.")

    update_fields = _build_trip_plan_doc(data)
    update_fields.update(update_timestamp())

    db = get_db()
    db.trip_plans.update_one({"_id": plan["_id"]}, {"$set": update_fields})

    log_audit(
        action="trip_plan.updated",
        entity_type="TripPlan",
        entity_id=plan_id,
        user_id=user_id,
        details={"tripPlanCode": normalized},
    )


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

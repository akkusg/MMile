from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import LaneType
from app.common.utils import make_timestamps, update_timestamp
from app.common.validators import ValidationError, require_fields
from app.network import services as facility_svc


# ──────────────────────────────────────────────────────────────
# Queries
# ──────────────────────────────────────────────────────────────

def list_lanes(show_inactive: bool = False) -> list:
    db = get_db()
    query = {} if show_inactive else {"isActive": True}
    lanes = list(db.lanes.find(query).sort("laneCode", 1))
    _attach_facilities(lanes)
    return lanes


def get_lane(lane_id: str) -> dict | None:
    db = get_db()
    try:
        oid = ObjectId(lane_id)
    except (InvalidId, TypeError):
        return None
    lane = db.lanes.find_one({"_id": oid})
    if lane:
        _attach_facilities([lane])
    return lane


def get_lane_by_code(code: str) -> dict | None:
    db = get_db()
    return db.lanes.find_one({"laneCode": code})


# ──────────────────────────────────────────────────────────────
# Mutations
# ──────────────────────────────────────────────────────────────

def create_lane(data: dict, user_id=None) -> str:
    _validate_lane_data(data)

    normalized_code = data["laneCode"].strip().upper()
    if get_lane_by_code(normalized_code):
        raise ValidationError(f"Lane code '{normalized_code}' is already in use.")

    doc = _build_lane_doc(data)
    doc.update(make_timestamps())

    db = get_db()
    result = db.lanes.insert_one(doc)
    inserted_id = str(result.inserted_id)

    log_audit(
        action="lane.created",
        entity_type="Lane",
        entity_id=inserted_id,
        user_id=user_id,
        details={"laneCode": doc["laneCode"]},
    )
    return inserted_id


def update_lane(lane_id: str, data: dict, user_id=None) -> None:
    lane = get_lane(lane_id)
    if lane is None:
        raise ValidationError("Lane not found.")

    _validate_lane_data(data)

    normalized_code = data["laneCode"].strip().upper()
    existing = get_lane_by_code(normalized_code)
    if existing and str(existing["_id"]) != lane_id:
        raise ValidationError(f"Lane code '{normalized_code}' is already in use.")

    updates = _build_lane_doc(data)
    updates.update(update_timestamp())

    db = get_db()
    db.lanes.update_one({"_id": lane["_id"]}, {"$set": updates})

    log_audit(
        action="lane.updated",
        entity_type="Lane",
        entity_id=lane_id,
        user_id=user_id,
        details={"laneCode": normalized_code},
    )


# ──────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────

def _validate_lane_data(data: dict) -> None:
    require_fields(data, ["laneCode", "originFacilityId", "destinationFacilityId", "laneType"])

    valid_types = {t.value for t in LaneType}
    if data["laneType"] not in valid_types:
        raise ValidationError(f"Invalid lane type: '{data['laneType']}'.")

    origin_id = (data.get("originFacilityId") or "").strip()
    dest_id   = (data.get("destinationFacilityId") or "").strip()

    if origin_id == dest_id:
        raise ValidationError("Origin and destination cannot be the same facility.")

    if not facility_svc.get_facility(origin_id):
        raise ValidationError("Origin facility does not exist.")
    if not facility_svc.get_facility(dest_id):
        raise ValidationError("Destination facility does not exist.")

    for field in ("defaultDistanceKm", "defaultDurationMin", "defaultMaxWaitMin"):
        val = data.get(field)
        if val not in (None, ""):
            try:
                if float(val) < 0:
                    raise ValidationError(f"'{field}' cannot be negative.")
            except (ValueError, TypeError):
                raise ValidationError(f"'{field}' must be a valid number.")

    load_factor = data.get("defaultMinLoadFactor")
    if load_factor not in (None, ""):
        try:
            lf = float(load_factor)
            if not (0.0 <= lf <= 1.0):
                raise ValidationError("'defaultMinLoadFactor' must be between 0.0 and 1.0.")
        except (ValueError, TypeError):
            raise ValidationError("'defaultMinLoadFactor' must be a valid number.")

    priority = data.get("priorityRank")
    if priority not in (None, ""):
        try:
            int(priority)
        except (ValueError, TypeError):
            raise ValidationError("'priorityRank' must be a whole number.")


def _build_lane_doc(data: dict) -> dict:
    def _float_or_none(val):
        if val in (None, ""):
            return None
        return float(val)

    def _int_or_none(val):
        if val in (None, ""):
            return None
        return int(val)

    return {
        "laneCode":                  data["laneCode"].strip().upper(),
        "originFacilityId":          ObjectId(data["originFacilityId"].strip()),
        "destinationFacilityId":     ObjectId(data["destinationFacilityId"].strip()),
        "laneType":                  data["laneType"],
        "isActive":                  bool(data.get("isActive")),
        "defaultDistanceKm":         _float_or_none(data.get("defaultDistanceKm")),
        "defaultDurationMin":        _int_or_none(data.get("defaultDurationMin")),
        "defaultMinLoadFactor":      _float_or_none(data.get("defaultMinLoadFactor")),
        "defaultMaxWaitMin":         _int_or_none(data.get("defaultMaxWaitMin")),
        "supportsPremiumProtection": bool(data.get("supportsPremiumProtection")),
        "supportsReroute":           bool(data.get("supportsReroute")),
        "priorityRank":              _int_or_none(data.get("priorityRank")),
    }


def _attach_facilities(lanes: list) -> None:
    """
    Enrich a list of lane documents in-place with _originFacility and
    _destinationFacility display objects (facilityCode, name, city).
    Uses a single DB round-trip per batch via $in.
    """
    if not lanes:
        return

    ids = set()
    for lane in lanes:
        ids.add(lane.get("originFacilityId"))
        ids.add(lane.get("destinationFacilityId"))
    ids.discard(None)

    db = get_db()
    facility_map = {
        doc["_id"]: doc
        for doc in db.facilities.find(
            {"_id": {"$in": list(ids)}},
            {"facilityCode": 1, "name": 1, "city": 1, "facilityType": 1},
        )
    }

    for lane in lanes:
        lane["_originFacility"]      = facility_map.get(lane.get("originFacilityId"))
        lane["_destinationFacility"] = facility_map.get(lane.get("destinationFacilityId"))

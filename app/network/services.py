from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import FacilityType
from app.common.utils import make_timestamps, update_timestamp
from app.common.validators import ValidationError, require_fields


# ──────────────────────────────────────────────────────────────
# Queries
# ──────────────────────────────────────────────────────────────

def list_facilities(show_inactive: bool = False) -> list:
    db = get_db()
    query = {} if show_inactive else {"isActive": True}
    return list(db.facilities.find(query).sort("facilityCode", 1))


def get_facility(facility_id: str) -> dict | None:
    db = get_db()
    try:
        oid = ObjectId(facility_id)
    except (InvalidId, TypeError):
        return None
    return db.facilities.find_one({"_id": oid})


def get_facility_by_code(code: str) -> dict | None:
    db = get_db()
    return db.facilities.find_one({"facilityCode": code})


# ──────────────────────────────────────────────────────────────
# Mutations
# ──────────────────────────────────────────────────────────────

def create_facility(data: dict, user_id=None) -> str:
    _validate_facility_data(data)

    normalized_code = data["facilityCode"].strip().upper()
    if get_facility_by_code(normalized_code):
        raise ValidationError(f"Facility code '{normalized_code}' is already in use.")

    doc = _build_facility_doc(data)
    doc.update(make_timestamps())

    db = get_db()
    result = db.facilities.insert_one(doc)
    inserted_id = str(result.inserted_id)

    log_audit(
        action="facility.created",
        entity_type="Facility",
        entity_id=inserted_id,
        user_id=user_id,
        details={"facilityCode": doc["facilityCode"], "name": doc["name"]},
    )
    return inserted_id


def update_facility(facility_id: str, data: dict, user_id=None) -> None:
    facility = get_facility(facility_id)
    if facility is None:
        raise ValidationError("Facility not found.")

    _validate_facility_data(data)

    normalized_code = data["facilityCode"].strip().upper()
    existing = get_facility_by_code(normalized_code)
    if existing and str(existing["_id"]) != facility_id:
        raise ValidationError(f"Facility code '{normalized_code}' is already in use.")

    updates = _build_facility_doc(data)
    updates.update(update_timestamp())

    db = get_db()
    db.facilities.update_one({"_id": facility["_id"]}, {"$set": updates})

    log_audit(
        action="facility.updated",
        entity_type="Facility",
        entity_id=facility_id,
        user_id=user_id,
        details={"facilityCode": normalized_code, "name": data.get("name", "")},
    )


# ──────────────────────────────────────────────────────────────
# Internal helpers
# ──────────────────────────────────────────────────────────────

def _validate_facility_data(data: dict) -> None:
    require_fields(data, ["facilityCode", "name", "facilityType", "countryCode", "city"])

    valid_types = {t.value for t in FacilityType}
    if data["facilityType"] not in valid_types:
        raise ValidationError(f"Invalid facility type: '{data['facilityType']}'.")

    for field in ("latitude", "longitude"):
        val = data.get(field)
        if val not in (None, ""):
            try:
                float(val)
            except (ValueError, TypeError):
                raise ValidationError(f"'{field}' must be a valid number.")


def _build_facility_doc(data: dict) -> dict:
    def _float_or_none(val):
        if val in (None, ""):
            return None
        return float(val)

    def _str_or_none(val):
        v = (val or "").strip()
        return v if v else None

    return {
        "facilityCode":              data["facilityCode"].strip().upper(),
        "name":                      data["name"].strip(),
        "facilityType":              data["facilityType"],
        "countryCode":               data["countryCode"].strip().upper(),
        "city":                      data["city"].strip(),
        "address":                   _str_or_none(data.get("address")),
        "latitude":                  _float_or_none(data.get("latitude")),
        "longitude":                 _float_or_none(data.get("longitude")),
        "timezone":                  _str_or_none(data.get("timezone")),
        "isActive":                  bool(data.get("isActive")),
        "defaultInboundCutoffTime":  _str_or_none(data.get("defaultInboundCutoffTime")),
        "defaultOutboundCutoffTime": _str_or_none(data.get("defaultOutboundCutoffTime")),
        "defaultSortWindowStart":    _str_or_none(data.get("defaultSortWindowStart")),
        "defaultSortWindowEnd":      _str_or_none(data.get("defaultSortWindowEnd")),
    }


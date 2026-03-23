from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import FacilityType, SorterScanningMode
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

    sorter_fields = [
        "hasAutomatedSorter",
        "sorterName",
        "sorterType",
        "sorterCapacityPerHour",
        "sorterMaxChuteCount",
        "sorterInductionLineCount",
        "sorterSupportsBarcode",
        "sorterSupportsQrCode",
        "sorterScanningMode",
        "sorterRulesNotes",
        "sorterIsActive",
    ]
    sorter_config_changed = any(facility.get(field) != updates.get(field) for field in sorter_fields)

    db = get_db()
    db.facilities.update_one({"_id": facility["_id"]}, {"$set": updates})

    log_audit(
        action="facility.updated",
        entity_type="Facility",
        entity_id=facility_id,
        user_id=user_id,
        details={
            "facilityCode": normalized_code,
            "name": data.get("name", ""),
            "hasAutomatedSorter": updates.get("hasAutomatedSorter", False),
            "sorterIsActive": updates.get("sorterIsActive", False),
        },
    )

    if sorter_config_changed:
        log_audit(
            action="facility.sorter_config_updated",
            entity_type="Facility",
            entity_id=facility_id,
            user_id=user_id,
            details={
                "facilityCode": normalized_code,
                "hasAutomatedSorter": updates.get("hasAutomatedSorter", False),
                "sorterName": updates.get("sorterName"),
                "sorterType": updates.get("sorterType"),
                "sorterScanningMode": updates.get("sorterScanningMode"),
                "sorterCapacityPerHour": updates.get("sorterCapacityPerHour"),
                "sorterIsActive": updates.get("sorterIsActive", False),
            },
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

    has_sorter = bool(data.get("hasAutomatedSorter"))
    sorter_is_active = bool(data.get("sorterIsActive"))
    scanning_mode = (data.get("sorterScanningMode") or "").strip().upper()

    for field in ("sorterCapacityPerHour", "sorterMaxChuteCount", "sorterInductionLineCount"):
        val = data.get(field)
        if val in (None, ""):
            continue
        try:
            parsed = int(val)
        except (ValueError, TypeError):
            raise ValidationError(f"'{field}' must be a whole number.")
        if parsed < 0:
            raise ValidationError(f"'{field}' cannot be negative.")

    if scanning_mode:
        valid_modes = {mode.value for mode in SorterScanningMode}
        if scanning_mode not in valid_modes:
            raise ValidationError("Invalid sorterScanningMode.")

    if not has_sorter and sorter_is_active:
        raise ValidationError("sorterIsActive cannot be true when hasAutomatedSorter is false.")

    if has_sorter:
        if data.get("sorterCapacityPerHour") in (None, ""):
            raise ValidationError("sorterCapacityPerHour is required when hasAutomatedSorter is true.")
        if not scanning_mode:
            raise ValidationError("sorterScanningMode is required when hasAutomatedSorter is true.")


def _build_facility_doc(data: dict) -> dict:
    def _float_or_none(val):
        if val in (None, ""):
            return None
        return float(val)

    def _str_or_none(val):
        v = (val or "").strip()
        return v if v else None

    def _int_or_none(val):
        if val in (None, ""):
            return None
        return int(val)

    has_sorter = bool(data.get("hasAutomatedSorter"))
    sorter_scanning_mode = _str_or_none((data.get("sorterScanningMode") or "").strip().upper())

    sorter_doc = {
        "hasAutomatedSorter": has_sorter,
        "sorterName": _str_or_none(data.get("sorterName")),
        "sorterType": _str_or_none(data.get("sorterType")),
        "sorterCapacityPerHour": _int_or_none(data.get("sorterCapacityPerHour")),
        "sorterMaxChuteCount": _int_or_none(data.get("sorterMaxChuteCount")),
        "sorterInductionLineCount": _int_or_none(data.get("sorterInductionLineCount")),
        "sorterSupportsBarcode": bool(data.get("sorterSupportsBarcode")),
        "sorterSupportsQrCode": bool(data.get("sorterSupportsQrCode")),
        "sorterScanningMode": sorter_scanning_mode,
        "sorterRulesNotes": _str_or_none(data.get("sorterRulesNotes")),
        "sorterIsActive": bool(data.get("sorterIsActive")),
    }

    if not has_sorter:
        sorter_doc.update(
            {
                "sorterName": None,
                "sorterType": None,
                "sorterCapacityPerHour": None,
                "sorterMaxChuteCount": None,
                "sorterInductionLineCount": None,
                "sorterSupportsBarcode": False,
                "sorterSupportsQrCode": False,
                "sorterScanningMode": None,
                "sorterRulesNotes": None,
                "sorterIsActive": False,
            }
        )

    doc = {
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
    doc.update(sorter_doc)
    return doc


"""Service layer for vehicle master data."""

from __future__ import annotations

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError

from app.common.audit import log_audit
from app.common.enums import VehicleOwnershipType, VehicleStatus, VehicleType
from app.common.utils import utcnow
from app.common.validators import ValidationError, require_fields
from app.extensions import get_db
from app.network import services as facility_svc
from app.vehicles import models


def list_vehicles(
    vehicle_type: str | None = None,
    status: str | None = None,
    ownership_type: str | None = None,
    current_facility_id: str | None = None,
    supports_linehaul: bool | None = None,
    supports_feeder: bool | None = None,
    adr_certified: bool | None = None,
    is_active: bool | None = None,
    sort_by: str = "vehicleCode",
    sort_dir: str = "asc",
) -> list:
    db = get_db()
    _ensure_indexes(db)

    query = {}
    if vehicle_type:
        query["vehicleType"] = vehicle_type
    if status:
        query["status"] = status
    if ownership_type:
        query["ownershipType"] = ownership_type
    if current_facility_id:
        try:
            query["currentFacilityId"] = ObjectId(current_facility_id)
        except (InvalidId, TypeError):
            return []
    if supports_linehaul is not None:
        query["supportsLinehaul"] = bool(supports_linehaul)
    if supports_feeder is not None:
        query["supportsFeeder"] = bool(supports_feeder)
    if adr_certified is not None:
        query["adrCertified"] = bool(adr_certified)
    if is_active is not None:
        query["isActive"] = bool(is_active)

    sort_fields = {
        "vehicleCode": "vehicleCode",
        "createdAt": "createdAt",
        "status": "status",
        "currentFacility": "currentFacilityId",
        "vehicleType": "vehicleType",
    }
    sort_field = sort_fields.get(sort_by, "vehicleCode")
    direction = 1 if (sort_dir or "asc").lower() != "desc" else -1

    vehicles = list(db.vehicles.find(query).sort(sort_field, direction))
    _attach_facilities(vehicles)
    _attach_active_reservations(vehicles)
    for v in vehicles:
        v["_isOperationallyAvailable"] = bool(v.get("isActive") and v.get("status") == VehicleStatus.AVAILABLE.value)
    return vehicles


def get_vehicle(vehicle_id: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    try:
        oid = ObjectId(vehicle_id)
    except (InvalidId, TypeError):
        return None
    vehicle = db.vehicles.find_one({"_id": oid})
    if vehicle:
        _attach_facilities([vehicle])
        _attach_active_reservations([vehicle])
        vehicle["_isOperationallyAvailable"] = bool(
            vehicle.get("isActive") and vehicle.get("status") == VehicleStatus.AVAILABLE.value
        )
    return vehicle


def get_vehicle_by_code(vehicle_code: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    return db.vehicles.find_one({"vehicleCode": vehicle_code})


def get_vehicle_by_plate(plate_number: str) -> dict | None:
    if not plate_number:
        return None
    db = get_db()
    _ensure_indexes(db)
    return db.vehicles.find_one({"plateNumber": plate_number})


def create_vehicle(data: dict, user_id=None) -> str:
    _validate_vehicle_data(data)

    vehicle_code = (data.get("vehicleCode") or "").strip().upper()
    if get_vehicle_by_code(vehicle_code):
        raise ValidationError(f"Vehicle code '{vehicle_code}' is already in use.")

    plate_number = _normalized_plate(data.get("plateNumber"))
    if plate_number and get_vehicle_by_plate(plate_number):
        raise ValidationError(f"Plate number '{plate_number}' is already in use.")

    doc = _build_vehicle_doc(data)
    now = utcnow()
    doc["createdAt"] = now
    doc["updatedAt"] = now

    db = get_db()
    _ensure_indexes(db)
    try:
        result = db.vehicles.insert_one(doc)
    except DuplicateKeyError:
        raise ValidationError("Vehicle code or plate number is already in use.") from None

    vehicle_id = str(result.inserted_id)
    log_audit(
        action="vehicle.created",
        entity_type="Vehicle",
        entity_id=vehicle_id,
        user_id=user_id,
        details={
            "vehicleCode": doc["vehicleCode"],
            "status": doc["status"],
            "ownershipType": doc["ownershipType"],
            "homeFacilityId": str(doc["homeFacilityId"]),
        },
    )
    return vehicle_id


def update_vehicle(vehicle_id: str, data: dict, user_id=None) -> None:
    existing = get_vehicle(vehicle_id)
    if existing is None:
        raise ValidationError("Vehicle not found.")

    _validate_vehicle_data(data)

    vehicle_code = (data.get("vehicleCode") or "").strip().upper()
    by_code = get_vehicle_by_code(vehicle_code)
    if by_code and str(by_code.get("_id")) != str(existing.get("_id")):
        raise ValidationError(f"Vehicle code '{vehicle_code}' is already in use.")

    plate_number = _normalized_plate(data.get("plateNumber"))
    if plate_number:
        by_plate = get_vehicle_by_plate(plate_number)
        if by_plate and str(by_plate.get("_id")) != str(existing.get("_id")):
            raise ValidationError(f"Plate number '{plate_number}' is already in use.")

    updates = _build_vehicle_doc(data)
    updates["updatedAt"] = utcnow()

    db = get_db()
    _ensure_indexes(db)
    try:
        db.vehicles.update_one({"_id": existing["_id"]}, {"$set": updates})
    except DuplicateKeyError:
        raise ValidationError("Vehicle code or plate number is already in use.") from None

    log_audit(
        action="vehicle.updated",
        entity_type="Vehicle",
        entity_id=vehicle_id,
        user_id=user_id,
        details={
            "vehicleCode": updates["vehicleCode"],
            "status": updates["status"],
            "ownershipType": updates["ownershipType"],
            "isActive": updates["isActive"],
        },
    )


def get_vehicle_summary() -> dict:
    db = get_db()
    _ensure_indexes(db)

    total = db.vehicles.count_documents({})
    available = db.vehicles.count_documents(
        {"status": VehicleStatus.AVAILABLE.value, "isActive": True}
    )
    assigned_in_transit = db.vehicles.count_documents(
        {"status": {"$in": [VehicleStatus.ASSIGNED.value, VehicleStatus.IN_TRANSIT.value]}}
    )
    adr = db.vehicles.count_documents({"adrCertified": True})
    reserved = db.vehicle_reservations.count_documents({"reservationStatus": "RESERVED"})
    confirmed = db.vehicle_reservations.count_documents({"reservationStatus": "CONFIRMED"})
    conflict = db.vehicle_reservations.count_documents({"reservationStatus": "CONFLICT"})

    return {
        "total": total,
        "available": available,
        "assigned_in_transit": assigned_in_transit,
        "adr_certified": adr,
        "reserved": reserved,
        "confirmed": confirmed,
        "conflict": conflict,
    }


def list_linked_trips(vehicle_code: str, limit: int = 20) -> list:
    if not vehicle_code:
        return []

    db = get_db()
    trips = list(
        db.trips.find(
            {"assignedVehicleCode": vehicle_code},
            {
                "tripCode": 1,
                "status": 1,
                "liveExecutionStatus": 1,
                "plannedDepartureAt": 1,
                "plannedArrivalAt": 1,
                "originFacilityId": 1,
                "destinationFacilityId": 1,
            },
        )
        .sort("plannedDepartureAt", -1)
        .limit(max(1, int(limit)))
    )

    if not trips:
        return []

    fac_ids = set()
    for t in trips:
        if t.get("originFacilityId"):
            fac_ids.add(t["originFacilityId"])
        if t.get("destinationFacilityId"):
            fac_ids.add(t["destinationFacilityId"])

    fac_map = {
        f["_id"]: f
        for f in db.facilities.find(
            {"_id": {"$in": list(fac_ids)}},
            {"facilityCode": 1, "name": 1},
        )
    } if fac_ids else {}

    for t in trips:
        t["_originFacility"] = fac_map.get(t.get("originFacilityId"))
        t["_destinationFacility"] = fac_map.get(t.get("destinationFacilityId"))

    return trips


def _validate_vehicle_data(data: dict) -> None:
    require_fields(data, ["vehicleCode", "vehicleType", "homeFacilityId", "status", "ownershipType"])

    vehicle_types = {x.value for x in VehicleType}
    statuses = {x.value for x in VehicleStatus}
    ownership_types = {x.value for x in VehicleOwnershipType}

    vehicle_type = data.get("vehicleType")
    status = data.get("status")
    ownership_type = data.get("ownershipType")

    if vehicle_type not in vehicle_types:
        raise ValidationError(f"Invalid vehicleType: {vehicle_type}")
    if status not in statuses:
        raise ValidationError(f"Invalid status: {status}")
    if ownership_type not in ownership_types:
        raise ValidationError(f"Invalid ownershipType: {ownership_type}")

    home_facility_id = (data.get("homeFacilityId") or "").strip()
    if not facility_svc.get_facility(home_facility_id):
        raise ValidationError("Home facility not found.")

    current_facility_id = (data.get("currentFacilityId") or "").strip()
    if current_facility_id and not facility_svc.get_facility(current_facility_id):
        raise ValidationError("Current facility not found.")

    for field in ("capacityWeightKg", "capacityVolumeM3", "capacityLoadUnits"):
        raw = data.get(field)
        if raw in (None, ""):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValidationError(f"{field} must be a number.")
        if value < 0:
            raise ValidationError(f"{field} cannot be negative.")

    is_active = bool(data.get("isActive"))
    if status == VehicleStatus.AVAILABLE.value and not is_active:
        raise ValidationError("AVAILABLE vehicles must be active.")


def _build_vehicle_doc(data: dict) -> dict:
    def _oid_or_none(raw):
        if not raw:
            return None
        try:
            return ObjectId(raw)
        except (InvalidId, TypeError):
            return None

    def _float_or_none(raw):
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _int_or_none(raw):
        if raw in (None, ""):
            return None
        try:
            return int(raw)
        except (TypeError, ValueError):
            return None

    adr_certified = bool(data.get("adrCertified"))
    allowed_adr = _normalize_adr_classes(data.get("allowedAdrClasses")) if adr_certified else []

    return {
        "vehicleCode": (data.get("vehicleCode") or "").strip().upper(),
        "vehicleType": data.get("vehicleType"),
        "plateNumber": _normalized_plate(data.get("plateNumber")),
        "homeFacilityId": _oid_or_none((data.get("homeFacilityId") or "").strip()),
        "currentFacilityId": _oid_or_none((data.get("currentFacilityId") or "").strip()),
        "capacityWeightKg": _float_or_none(data.get("capacityWeightKg")),
        "capacityVolumeM3": _float_or_none(data.get("capacityVolumeM3")),
        "capacityLoadUnits": _int_or_none(data.get("capacityLoadUnits")),
        "status": data.get("status"),
        "ownershipType": data.get("ownershipType"),
        "carrierName": (data.get("carrierName") or "").strip() or None,
        "adrCertified": adr_certified,
        "allowedAdrClasses": allowed_adr,
        "supportsLinehaul": bool(data.get("supportsLinehaul")),
        "supportsFeeder": bool(data.get("supportsFeeder")),
        "isActive": bool(data.get("isActive")),
        "notes": (data.get("notes") or "").strip() or None,
    }


def _attach_facilities(vehicles: list) -> None:
    if not vehicles:
        return

    ids = set()
    for v in vehicles:
        if v.get("homeFacilityId"):
            ids.add(v["homeFacilityId"])
        if v.get("currentFacilityId"):
            ids.add(v["currentFacilityId"])

    if not ids:
        return

    db = get_db()
    fac_map = {
        f["_id"]: f
        for f in db.facilities.find(
            {"_id": {"$in": list(ids)}},
            {"facilityCode": 1, "name": 1, "city": 1},
        )
    }

    for v in vehicles:
        v["_homeFacility"] = fac_map.get(v.get("homeFacilityId"))
        v["_currentFacility"] = fac_map.get(v.get("currentFacilityId"))


def _attach_active_reservations(vehicles: list) -> None:
    if not vehicles:
        return

    db = get_db()
    vehicle_ids = [v.get("_id") for v in vehicles if v.get("_id")]
    if not vehicle_ids:
        return

    reservations = list(
        db.vehicle_reservations.find(
            {
                "vehicleId": {"$in": vehicle_ids},
                "reservationStatus": {"$in": ["RESERVED", "CONFIRMED", "CONFLICT"]},
            },
            {
                "vehicleId": 1,
                "tripId": 1,
                "reservationCode": 1,
                "reservationStatus": 1,
                "updatedAt": 1,
                "notes": 1,
            },
        )
    )

    latest_by_vehicle = {}
    for reservation in reservations:
        vehicle_id = reservation.get("vehicleId")
        if not vehicle_id:
            continue
        existing = latest_by_vehicle.get(vehicle_id)
        if existing is None or (reservation.get("updatedAt") or utcnow()) > (existing.get("updatedAt") or utcnow()):
            latest_by_vehicle[vehicle_id] = reservation

    trip_ids = {r.get("tripId") for r in latest_by_vehicle.values() if r.get("tripId")}
    trip_map = {
        t["_id"]: t
        for t in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1, "status": 1, "opsHandoffStatus": 1})
    } if trip_ids else {}

    for vehicle in vehicles:
        reservation = latest_by_vehicle.get(vehicle.get("_id"))
        if reservation:
            reservation["_trip"] = trip_map.get(reservation.get("tripId"))
        vehicle["_activeReservation"] = reservation


def _normalized_plate(raw) -> str | None:
    val = (raw or "").strip().upper()
    return val or None


def _normalize_adr_classes(raw) -> list[str]:
    if not raw:
        return []
    parts = [p.strip().upper() for p in str(raw).split(",")]
    out = []
    seen = set()
    for p in parts:
        if not p:
            continue
        if p in seen:
            continue
        seen.add(p)
        out.append(p)
    return out


def _ensure_indexes(db):
    models.ensure_indexes(db)

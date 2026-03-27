"""Service layer for shipment CRUD and transport profile validation."""

from __future__ import annotations

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError

from app.common.audit import log_audit
from app.common.enums import (
    ShipmentPackingGroup,
    ShipmentServicePriority,
    ShipmentTransportProfileStatus,
)
from app.common.utils import utcnow
from app.common.validators import ValidationError, require_fields
from app.extensions import get_db
from app.network import services as facility_svc
from app.shipments import models


def list_shipments(
    service_priority: str | None = None,
    is_adr: bool | None = None,
    transport_profile_status: str | None = None,
    requires_dedicated: bool | None = None,
    origin_facility_id: str | None = None,
    destination_facility_id: str | None = None,
    sort_by: str = "shipmentNo",
    sort_dir: str = "asc",
) -> list:
    db = get_db()
    _ensure_indexes(db)

    query = {}
    if service_priority:
        query["servicePriority"] = service_priority
    if is_adr is not None:
        query["isAdr"] = bool(is_adr)
    if transport_profile_status:
        query["transportProfileStatus"] = transport_profile_status
    if requires_dedicated is not None:
        query["requiresDedicatedVehicle"] = bool(requires_dedicated)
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

    sort_fields = {
        "shipmentNo": "shipmentNo",
        "createdAt": "createdAt",
        "servicePriority": "servicePriority",
        "isAdr": "isAdr",
    }
    sort_field = sort_fields.get(sort_by, "shipmentNo")
    direction = 1 if str(sort_dir).lower() != "desc" else -1

    shipments = list(db.shipments.find(query).sort(sort_field, direction))
    _attach_facilities(shipments)
    _normalize_shipment_docs(shipments)
    return shipments


def get_shipment(shipment_id: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    try:
        oid = ObjectId(shipment_id)
    except (InvalidId, TypeError):
        return None

    shipment = db.shipments.find_one({"_id": oid})
    if shipment:
        _attach_facilities([shipment])
        _normalize_shipment_docs([shipment])
    return shipment


def get_shipment_by_no(shipment_no: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    return db.shipments.find_one({"shipmentNo": shipment_no})


def create_shipment(data: dict, user_id=None) -> str:
    _validate_shipment_data(data)

    shipment_no = (data.get("shipmentNo") or "").strip().upper()
    if get_shipment_by_no(shipment_no):
        raise ValidationError(f"Shipment number '{shipment_no}' is already in use.")

    doc = _build_shipment_doc(data)
    now = utcnow()
    doc["createdAt"] = now
    doc["updatedAt"] = now

    db = get_db()
    _ensure_indexes(db)
    try:
        result = db.shipments.insert_one(doc)
    except DuplicateKeyError:
        raise ValidationError("Shipment number already exists.") from None

    shipment_id = str(result.inserted_id)
    log_audit(
        action="shipment.created",
        entity_type="Shipment",
        entity_id=shipment_id,
        user_id=user_id,
        details={
            "shipmentNo": doc["shipmentNo"],
            "servicePriority": doc["servicePriority"],
            "isAdr": doc["isAdr"],
            "transportProfileStatus": doc["transportProfileStatus"],
        },
    )
    return shipment_id


def update_shipment(shipment_id: str, data: dict, user_id=None) -> None:
    existing = get_shipment(shipment_id)
    if existing is None:
        raise ValidationError("Shipment not found.")

    _validate_shipment_data(data)

    shipment_no = (data.get("shipmentNo") or "").strip().upper()
    other = get_shipment_by_no(shipment_no)
    if other and str(other.get("_id")) != str(existing.get("_id")):
        raise ValidationError(f"Shipment number '{shipment_no}' is already in use.")

    updates = _build_shipment_doc(data)
    updates["updatedAt"] = utcnow()

    db = get_db()
    _ensure_indexes(db)
    try:
        db.shipments.update_one({"_id": existing["_id"]}, {"$set": updates})
    except DuplicateKeyError:
        raise ValidationError("Shipment number already exists.") from None

    log_audit(
        action="shipment.updated",
        entity_type="Shipment",
        entity_id=shipment_id,
        user_id=user_id,
        details={
            "shipmentNo": updates["shipmentNo"],
            "servicePriority": updates["servicePriority"],
            "isAdr": updates["isAdr"],
            "transportProfileStatus": updates["transportProfileStatus"],
            "requiresDedicatedVehicle": updates["requiresDedicatedVehicle"],
        },
    )


def get_shipment_summary() -> dict:
    db = get_db()
    _ensure_indexes(db)
    return {
        "total": db.shipments.count_documents({}),
        "adr": db.shipments.count_documents({"isAdr": True}),
        "dedicated": db.shipments.count_documents({"requiresDedicatedVehicle": True}),
        "premium": db.shipments.count_documents({"servicePriority": ShipmentServicePriority.PREMIUM.value}),
    }


def _validate_shipment_data(data: dict) -> None:
    require_fields(
        data,
        ["shipmentNo", "originFacilityId", "destinationFacilityId", "servicePriority", "transportProfileStatus"],
    )

    service_priority_values = {x.value for x in ShipmentServicePriority}
    transport_status_values = {x.value for x in ShipmentTransportProfileStatus}
    packing_groups = {x.value for x in ShipmentPackingGroup}

    service_priority = (data.get("servicePriority") or "").strip().upper()
    transport_status = (data.get("transportProfileStatus") or "").strip().upper()
    packing_group = (data.get("packingGroup") or "").strip().upper()

    if service_priority not in service_priority_values:
        raise ValidationError(f"Invalid servicePriority: {service_priority}")
    if transport_status not in transport_status_values:
        raise ValidationError(f"Invalid transportProfileStatus: {transport_status}")
    if packing_group and packing_group not in packing_groups:
        raise ValidationError("packingGroup must be one of: I, II, III.")

    origin_facility = (data.get("originFacilityId") or "").strip()
    destination_facility = (data.get("destinationFacilityId") or "").strip()

    if not facility_svc.get_facility(origin_facility):
        raise ValidationError("Origin facility not found.")
    if not facility_svc.get_facility(destination_facility):
        raise ValidationError("Destination facility not found.")
    if origin_facility == destination_facility:
        raise ValidationError("Origin and destination cannot be the same.")

    for field in ("declaredWeightKg", "declaredVolumeM3", "declaredParcelCount"):
        raw = data.get(field)
        if raw in (None, ""):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            raise ValidationError(f"{field} must be a number.")
        if value < 0:
            raise ValidationError(f"{field} cannot be negative.")

    is_adr = bool(data.get("isAdr"))
    requires_dedicated = bool(data.get("requiresDedicatedVehicle"))

    un_number = (data.get("unNumber") or "").strip()
    proper_shipping_name = (data.get("properShippingName") or "").strip()
    adr_class = (data.get("adrClass") or "").strip().upper()

    if is_adr:
        if not (un_number or proper_shipping_name or adr_class):
            raise ValidationError("ADR shipments require at least UN number, ADR class, or proper shipping name.")
        if transport_status == ShipmentTransportProfileStatus.NORMAL.value:
            raise ValidationError("ADR shipments cannot have transportProfileStatus=NORMAL.")

    if requires_dedicated and transport_status not in {
        ShipmentTransportProfileStatus.DEDICATED_HANDLING.value,
        ShipmentTransportProfileStatus.RESTRICTED.value,
    }:
        raise ValidationError(
            "requiresDedicatedVehicle=true requires transportProfileStatus DEDICATED_HANDLING or RESTRICTED."
        )


def _build_shipment_doc(data: dict) -> dict:
    def _oid(raw):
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

    is_adr = bool(data.get("isAdr"))
    subsidiary = _normalize_csv_list(data.get("subsidiaryRiskClasses")) if is_adr else []

    service_priority = (data.get("servicePriority") or "STANDARD").strip().upper()

    return {
        "shipmentNo": (data.get("shipmentNo") or "").strip().upper(),
        "originFacilityId": _oid((data.get("originFacilityId") or "").strip()),
        "destinationFacilityId": _oid((data.get("destinationFacilityId") or "").strip()),
        "declaredWeightKg": _float_or_none(data.get("declaredWeightKg")),
        "declaredVolumeM3": _float_or_none(data.get("declaredVolumeM3")),
        "declaredParcelCount": _int_or_none(data.get("declaredParcelCount")),
        "status": (data.get("status") or "IN_NETWORK").strip().upper(),
        "servicePriority": service_priority,
        # Backward compatibility for existing planning logic and seeded docs.
        "serviceClass": service_priority,
        "isAdr": is_adr,
        "unNumber": (data.get("unNumber") or "").strip() or None,
        "properShippingName": (data.get("properShippingName") or "").strip() or None,
        "adrClass": (data.get("adrClass") or "").strip().upper() or None,
        "subsidiaryRiskClasses": subsidiary,
        "packingGroup": (data.get("packingGroup") or "").strip().upper() or None,
        "limitedQuantityFlag": bool(data.get("limitedQuantityFlag")),
        "exceptedQuantityFlag": bool(data.get("exceptedQuantityFlag")),
        "requiresSegregation": bool(data.get("requiresSegregation")),
        "requiresDedicatedVehicle": bool(data.get("requiresDedicatedVehicle")),
        "specialHandlingNotes": (data.get("specialHandlingNotes") or "").strip() or None,
        "transportProfileStatus": (data.get("transportProfileStatus") or "NORMAL").strip().upper(),
    }


def _attach_facilities(shipments: list) -> None:
    if not shipments:
        return

    ids = set()
    for s in shipments:
        if s.get("originFacilityId"):
            ids.add(s["originFacilityId"])
        if s.get("destinationFacilityId"):
            ids.add(s["destinationFacilityId"])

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

    for s in shipments:
        s["_originFacility"] = fac_map.get(s.get("originFacilityId"))
        s["_destinationFacility"] = fac_map.get(s.get("destinationFacilityId"))


def _normalize_shipment_docs(shipments: list) -> None:
    for s in shipments:
        s["servicePriority"] = (s.get("servicePriority") or s.get("serviceClass") or "STANDARD").upper()
        s["transportProfileStatus"] = (s.get("transportProfileStatus") or "NORMAL").upper()
        s["isAdr"] = bool(s.get("isAdr"))
        s["requiresDedicatedVehicle"] = bool(s.get("requiresDedicatedVehicle"))
        s["requiresSegregation"] = bool(s.get("requiresSegregation"))
        s["limitedQuantityFlag"] = bool(s.get("limitedQuantityFlag"))
        s["exceptedQuantityFlag"] = bool(s.get("exceptedQuantityFlag"))
        s["subsidiaryRiskClasses"] = _normalize_csv_list(s.get("subsidiaryRiskClasses"))


def _normalize_csv_list(raw) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        candidates = [str(x).strip().upper() for x in raw]
    else:
        candidates = [x.strip().upper() for x in str(raw).split(",")]

    out = []
    seen = set()
    for item in candidates:
        if not item or item in seen:
            continue
        seen.add(item)
        out.append(item)
    return out


def _ensure_indexes(db):
    models.ensure_indexes(db)

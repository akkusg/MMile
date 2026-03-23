"""Monitoring service layer for trip position history and simple operational views."""

from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import TripPositionSourceType
from app.common.utils import utcnow
from app.common.validators import ValidationError, require_fields
from app.dispatch import services as dispatch_svc
from app.monitoring import models


AT_RISK_LIVE_STATUSES = {
	"AT_RISK",
	"SEVERELY_DELAYED",
	"OFF_ROUTE",
	"STOPPED_UNEXPECTEDLY",
	"RECOVERY_IN_PROGRESS",
}


def list_trips_for_monitoring(
	origin_facility_id: str | None = None,
	destination_facility_id: str | None = None,
	status: str | None = None,
	live_execution_status: str | None = None,
	sort_by: str = "plannedDepartureAt",
	sort_dir: str = "asc",
) -> list:
	trips = dispatch_svc.list_trips_for_board(
		origin_facility_id=origin_facility_id,
		destination_facility_id=destination_facility_id,
		status=status,
		live_execution_status=live_execution_status,
		sort_by=(sort_by if sort_by in {"plannedDepartureAt", "plannedArrivalAt", "createdAt", "status"} else "plannedDepartureAt"),
		sort_dir=sort_dir,
	)
	_attach_latest_positions(trips)

	# Optional latest position sorting in-memory.
	if sort_by == "latestPositionAt":
		reverse = str(sort_dir).lower() == "desc"
		trips.sort(key=lambda t: t.get("_latestPosition", {}).get("recordedAt") or datetime.min, reverse=reverse)

	return trips


def list_at_risk_trips() -> list:
	db = get_db()
	_ensure_indexes(db)
	trips = list(
		db.trips.find({"liveExecutionStatus": {"$in": list(AT_RISK_LIVE_STATUSES)}})
		.sort("plannedDepartureAt", 1)
	)
	dispatch_svc._attach_refs(trips)
	_attach_latest_positions(trips)
	return trips


def get_trip_monitoring_detail(trip_id: str) -> dict | None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	positions = list_trip_positions(trip_id)
	latest = positions[0] if positions else None
	return {
		"trip": trip,
		"latest_position": latest,
		"positions": positions,
	}


def list_trip_positions(trip_id: str, limit: int = 100) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return []
	return list(
		db.trip_positions.find({"tripId": trip_oid})
		.sort("recordedAt", -1)
		.limit(limit)
	)


def create_trip_position(data: dict, user_id=None) -> str:
	require_fields(data, ["tripId", "recordedAt", "latitude", "longitude", "sourceType"])

	trip_id = (data.get("tripId") or "").strip()
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	recorded_at = _parse_dt(data.get("recordedAt"))
	if recorded_at is None:
		raise ValidationError("recordedAt must be a valid datetime.")

	lat = _parse_float(data.get("latitude"), "latitude")
	lon = _parse_float(data.get("longitude"), "longitude")
	if lat < -90 or lat > 90:
		raise ValidationError("latitude must be between -90 and 90.")
	if lon < -180 or lon > 180:
		raise ValidationError("longitude must be between -180 and 180.")

	speed = _parse_optional_float(data.get("speedKmh") or data.get("speedKph"), "speedKmh")
	if speed is not None and speed < 0:
		raise ValidationError("speedKmh cannot be negative.")

	heading = _parse_optional_float(data.get("heading") or data.get("headingDeg"), "heading")
	if heading is not None and not (0 <= heading <= 360):
		raise ValidationError("heading must be between 0 and 360.")

	source_type = (data.get("sourceType") or "").strip().upper()
	if source_type not in {x.value for x in TripPositionSourceType}:
		raise ValidationError("Invalid sourceType.")

	now = utcnow()
	doc = {
		"tripId": ObjectId(trip_id),
		"recordedAt": recorded_at,
		"latitude": lat,
		"longitude": lon,
		"speedKmh": speed,
		"heading": heading,
		"sourceType": source_type,
		"notes": (data.get("notes") or "").strip() or None,
		"createdAt": now,
		"updatedAt": now,
	}

	db = get_db()
	_ensure_indexes(db)
	result = db.trip_positions.insert_one(doc)
	pos_id = str(result.inserted_id)

	log_audit(
		action="trip_position.created",
		entity_type="TripPosition",
		entity_id=pos_id,
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"recordedAt": recorded_at.isoformat(),
			"sourceType": source_type,
		},
	)
	return pos_id


def _attach_latest_positions(trips: list) -> None:
	if not trips:
		return
	db = get_db()
	_ensure_indexes(db)

	trip_ids = [t.get("_id") for t in trips if t.get("_id")]
	latest_map = {}
	if trip_ids:
		for pos in db.trip_positions.find({"tripId": {"$in": trip_ids}}).sort([("tripId", 1), ("recordedAt", -1)]):
			tid = pos.get("tripId")
			if tid not in latest_map:
				latest_map[tid] = pos

	for t in trips:
		t["_latestPosition"] = latest_map.get(t.get("_id"))


def _parse_dt(val):
	if not val:
		return None
	if isinstance(val, datetime):
		return val
	raw = str(val).strip()
	try:
		return datetime.fromisoformat(raw.replace("Z", "+00:00"))
	except ValueError:
		pass
	try:
		return datetime.strptime(raw, "%Y-%m-%dT%H:%M")
	except ValueError:
		return None


def _parse_float(val, field_name: str) -> float:
	try:
		return float(val)
	except (TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a valid number.")


def _parse_optional_float(val, field_name: str):
	if val in (None, ""):
		return None
	return _parse_float(val, field_name)


def _ensure_indexes(db):
	models.ensure_indexes(db)

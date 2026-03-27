"""Monitoring service layer for trip position history and simple operational views."""

from datetime import datetime, timezone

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
	_attach_trip_progress(trips)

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
	_attach_trip_progress(trips)
	return trips


def get_trip_monitoring_detail(trip_id: str) -> dict | None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	positions = list_trip_positions(trip_id)
	latest = positions[0] if positions else None
	trip["_latestPosition"] = latest
	trip["_progress"] = get_trip_progress_snapshot(trip)
	return {
		"trip": trip,
		"latest_position": latest,
		"positions": positions,
	}


def build_live_trip_map_payload(trips: list) -> dict:
	if not trips:
		return {
			"center": {"lat": 45.9432, "lon": 24.9668},
			"trips": [],
		}

	db = get_db()
	facility_ids = set()
	for trip in trips:
		if trip.get("originFacilityId"):
			facility_ids.add(trip.get("originFacilityId"))
		if trip.get("destinationFacilityId"):
			facility_ids.add(trip.get("destinationFacilityId"))

	facility_map = {}
	if facility_ids:
		for item in db.facilities.find(
			{"_id": {"$in": list(facility_ids)}},
			{"facilityCode": 1, "name": 1, "latitude": 1, "longitude": 1},
		):
			facility_map[item["_id"]] = item

	rows = []
	for trip in trips:
		origin = facility_map.get(trip.get("originFacilityId"))
		destination = facility_map.get(trip.get("destinationFacilityId"))
		origin_lat = _safe_float((origin or {}).get("latitude"))
		origin_lon = _safe_float((origin or {}).get("longitude"))
		destination_lat = _safe_float((destination or {}).get("latitude"))
		destination_lon = _safe_float((destination or {}).get("longitude"))

		latest = trip.get("_latestPosition") or {}
		progress = trip.get("_progress") or get_trip_progress_snapshot(trip)
		latest_lat = _safe_float(latest.get("latitude"))
		latest_lon = _safe_float(latest.get("longitude"))

		has_live = latest_lat is not None and latest_lon is not None
		marker_lat = latest_lat
		marker_lon = latest_lon
		marker_source = "LIVE"

		if not has_live and None not in (origin_lat, origin_lon, destination_lat, destination_lon):
			ratio = float(progress.get("progressPercent") or 0) / 100.0
			ratio = max(0.0, min(1.0, ratio))
			marker_lat = origin_lat + (destination_lat - origin_lat) * ratio
			marker_lon = origin_lon + (destination_lon - origin_lon) * ratio
			marker_source = "ESTIMATED"

		if marker_lat is None or marker_lon is None:
			continue

		rows.append(
			{
				"tripId": str(trip.get("_id") or ""),
				"tripCode": trip.get("tripCode") or "-",
				"status": trip.get("status") or "-",
				"liveExecutionStatus": trip.get("liveExecutionStatus") or "-",
				"progressPercent": int(progress.get("progressPercent") or 0),
				"progressLabel": progress.get("progressLabel") or "-",
				"markerLat": marker_lat,
				"markerLon": marker_lon,
				"markerSource": marker_source,
				"latestRecordedAt": _fmt_dt(latest.get("recordedAt")),
				"origin": {
					"facilityCode": (origin or {}).get("facilityCode") or "-",
					"name": (origin or {}).get("name") or "",
					"lat": origin_lat,
					"lon": origin_lon,
				},
				"destination": {
					"facilityCode": (destination or {}).get("facilityCode") or "-",
					"name": (destination or {}).get("name") or "",
					"lat": destination_lat,
					"lon": destination_lon,
				},
			}
		)

	if rows:
		center_lat = sum(item["markerLat"] for item in rows) / len(rows)
		center_lon = sum(item["markerLon"] for item in rows) / len(rows)
	else:
		center_lat = 45.9432
		center_lon = 24.9668

	return {
		"center": {"lat": center_lat, "lon": center_lon},
		"trips": rows,
	}


def build_trip_detail_map_payload(trip: dict, latest_position: dict | None) -> dict:
	db = get_db()
	origin = db.facilities.find_one(
		{"_id": trip.get("originFacilityId")},
		{"facilityCode": 1, "name": 1, "latitude": 1, "longitude": 1},
	) if trip.get("originFacilityId") else None
	destination = db.facilities.find_one(
		{"_id": trip.get("destinationFacilityId")},
		{"facilityCode": 1, "name": 1, "latitude": 1, "longitude": 1},
	) if trip.get("destinationFacilityId") else None

	origin_lat = _safe_float((origin or {}).get("latitude"))
	origin_lon = _safe_float((origin or {}).get("longitude"))
	destination_lat = _safe_float((destination or {}).get("latitude"))
	destination_lon = _safe_float((destination or {}).get("longitude"))

	progress = trip.get("_progress") or get_trip_progress_snapshot(trip)
	latest_lat = _safe_float((latest_position or {}).get("latitude"))
	latest_lon = _safe_float((latest_position or {}).get("longitude"))

	marker_source = "LIVE"
	marker_lat = latest_lat
	marker_lon = latest_lon

	if marker_lat is None or marker_lon is None:
		if None not in (origin_lat, origin_lon, destination_lat, destination_lon):
			ratio = float(progress.get("progressPercent") or 0) / 100.0
			ratio = max(0.0, min(1.0, ratio))
			marker_lat = origin_lat + (destination_lat - origin_lat) * ratio
			marker_lon = origin_lon + (destination_lon - origin_lon) * ratio
			marker_source = "ESTIMATED"

	if marker_lat is not None and marker_lon is not None:
		center = {"lat": marker_lat, "lon": marker_lon}
	elif origin_lat is not None and origin_lon is not None:
		center = {"lat": origin_lat, "lon": origin_lon}
	elif destination_lat is not None and destination_lon is not None:
		center = {"lat": destination_lat, "lon": destination_lon}
	else:
		center = {"lat": 45.9432, "lon": 24.9668}

	return {
		"center": center,
		"tripId": str(trip.get("_id") or ""),
		"tripCode": trip.get("tripCode") or "-",
		"progressPercent": int(progress.get("progressPercent") or 0),
		"progressLabel": progress.get("progressLabel") or "-",
		"marker": {
			"lat": marker_lat,
			"lon": marker_lon,
			"source": marker_source,
			"recordedAt": _fmt_dt((latest_position or {}).get("recordedAt")),
		},
		"origin": {
			"facilityCode": (origin or {}).get("facilityCode") or "-",
			"name": (origin or {}).get("name") or "",
			"lat": origin_lat,
			"lon": origin_lon,
		},
		"destination": {
			"facilityCode": (destination or {}).get("facilityCode") or "-",
			"name": (destination or {}).get("name") or "",
			"lat": destination_lat,
			"lon": destination_lon,
		},
	}


def get_trip_progress_snapshot(trip: dict) -> dict:
	now = datetime.now(timezone.utc)
	status = str(trip.get("status") or "").upper()
	planned_dep = _to_utc_dt(trip.get("plannedDepartureAt"))
	planned_arr = _to_utc_dt(trip.get("plannedArrivalAt"))
	actual_dep = _to_utc_dt(trip.get("actualDepartureAt"))
	actual_arr = _to_utc_dt(trip.get("actualArrivalAt"))

	if actual_arr or status in {"ARRIVED", "AWAITING_DOCK", "UNLOADING", "COMPLETED"}:
		return {"progressPercent": 100, "progressLabel": "Arrived", "etaText": "Arrived"}

	if status in {"PLANNED", "ASSIGNED", "LOADING", "LOADED", "READY_TO_DISPATCH"}:
		if planned_dep and now < planned_dep:
			minutes = int((planned_dep - now).total_seconds() // 60)
			return {
				"progressPercent": 0,
				"progressLabel": "Pre-departure",
				"etaText": f"Departs in {max(0, minutes)}m",
			}
		return {"progressPercent": 5, "progressLabel": "Preparing", "etaText": _fmt_dt(planned_arr)}

	if status in {"DISPATCHED", "IN_TRANSIT", "EXCEPTION"}:
		start = actual_dep or planned_dep
		end = planned_arr
		if start and end and end > start:
			raw = (now - start).total_seconds() / (end - start).total_seconds()
			pct = int(max(10, min(95, round(raw * 100))))
		else:
			pct = 50
		eta = "ETA unknown"
		if end:
			eta = f"ETA {_fmt_dt(end)}"
		return {"progressPercent": pct, "progressLabel": "In transit", "etaText": eta}

	return {"progressPercent": 0, "progressLabel": "Not started", "etaText": _fmt_dt(planned_arr) or "-"}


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


def _attach_trip_progress(trips: list) -> None:
	for trip in trips:
		trip["_progress"] = get_trip_progress_snapshot(trip)


def _to_utc_dt(value):
	if value is None:
		return None
	if isinstance(value, datetime):
		dt = value
	else:
		return None
	if dt.tzinfo is None:
		return dt.replace(tzinfo=timezone.utc)
	return dt.astimezone(timezone.utc)


def _safe_float(value):
	try:
		if value in (None, ""):
			return None
		return float(value)
	except (TypeError, ValueError):
		return None


def _fmt_dt(value) -> str | None:
	dt = _to_utc_dt(value)
	if dt is None:
		return None
	return dt.strftime("%Y-%m-%d %H:%M UTC")

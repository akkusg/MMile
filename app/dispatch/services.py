"""Service layer for Dispatch Trip operations."""

from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId
from pymongo.errors import DuplicateKeyError

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import (
	GroupLabelStatus,
	LoadUnitHandlingMode,
	LoadUnitItemType,
	LoadUnitStatus,
	LoadUnitType,
	LiveExecutionStatus,
	TripPlanStatus,
	TripState,
	VehicleStatus,
)
from app.common.utils import utcnow
from app.common.validators import ValidationError, require_fields
from app.planning import trip_plan_services as tp_svc


TRIP_TRANSITIONS: dict[str, set[str]] = {
	"PLANNED": {"ASSIGNED", "CANCELLED"},
	"ASSIGNED": {"LOADING", "CANCELLED"},
	"LOADING": {"LOADED", "EXCEPTION"},
	"LOADED": {"READY_TO_DISPATCH", "EXCEPTION"},
	"READY_TO_DISPATCH": {"DISPATCHED", "EXCEPTION"},
	"DISPATCHED": {"IN_TRANSIT", "EXCEPTION"},
	"IN_TRANSIT": {"ARRIVED", "EXCEPTION"},
	"ARRIVED": {"AWAITING_DOCK", "EXCEPTION"},
	"AWAITING_DOCK": {"UNLOADING", "EXCEPTION"},
	"UNLOADING": {"COMPLETED", "EXCEPTION"},
	"COMPLETED": set(),
	"CANCELLED": set(),
	"EXCEPTION": set(),
}


ACTIVE_RESERVATION_STATUSES = {"RESERVED", "CONFIRMED", "CONFLICT"}
RESERVATION_STATUS_VALUES = {"RESERVED", "CONFIRMED", "RELEASED", "CANCELLED", "CONFLICT"}
OPS_HANDOFF_STATUS_VALUES = {"NOT_READY", "READY_FOR_OPS", "HANDED_OVER"}


def attach_trip_vehicle_context(trips: list[dict]) -> None:
	if not trips:
		return

	db = get_db()
	trip_ids = [t.get("_id") for t in trips if t.get("_id")]
	if not trip_ids:
		return

	reservations = list(
		db.vehicle_reservations.find(
			{"tripId": {"$in": trip_ids}},
			{
				"tripId": 1,
				"vehicleId": 1,
				"reservationCode": 1,
				"reservationStatus": 1,
				"notes": 1,
				"updatedAt": 1,
				"releasedAt": 1,
				"vehicleCode": 1,
			},
		)
	)

	latest_by_trip: dict[ObjectId, dict] = {}
	for reservation in reservations:
		trip_id = reservation.get("tripId")
		if not trip_id:
			continue
		existing = latest_by_trip.get(trip_id)
		if existing is None or (reservation.get("updatedAt") or datetime.min) > (existing.get("updatedAt") or datetime.min):
			latest_by_trip[trip_id] = reservation

	vehicle_ids = {r.get("vehicleId") for r in latest_by_trip.values() if r.get("vehicleId")}
	vehicle_map = {
		v["_id"]: v
		for v in db.vehicles.find(
			{"_id": {"$in": list(vehicle_ids)}},
			{"vehicleCode": 1, "vehicleType": 1, "status": 1, "isActive": 1},
		)
	} if vehicle_ids else {}

	for trip in trips:
		reservation = latest_by_trip.get(trip.get("_id"))
		if reservation:
			reservation["_vehicle"] = vehicle_map.get(reservation.get("vehicleId"))
		trip["_vehicleReservation"] = reservation
		trip["_vehicleCommitmentState"] = _derive_vehicle_commitment_state(trip, reservation)


def get_trip_vehicle_context(trip_id: str) -> dict:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	attach_trip_vehicle_context([trip])
	return {
		"trip": trip,
		"reservation": trip.get("_vehicleReservation"),
		"commitmentState": trip.get("_vehicleCommitmentState"),
	}


def reserve_trip_vehicle(trip_id: str, vehicle_id: str | None = None, use_suggested: bool = False, notes: str | None = None, user_id=None) -> dict:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	if trip.get("status") in {TripState.CANCELLED.value, TripState.COMPLETED.value}:
		raise ValidationError("Cannot reserve vehicle for cancelled or completed trip.")

	selected_vehicle = _resolve_vehicle_for_reservation(trip, vehicle_id=vehicle_id, use_suggested=use_suggested)
	_suitability = _validate_vehicle_suitability_for_trip(trip, selected_vehicle)

	db = get_db()
	trip_oid = trip["_id"]
	vehicle_oid = selected_vehicle["_id"]

	conflict = db.vehicle_reservations.find_one(
		{
			"vehicleId": vehicle_oid,
			"reservationStatus": {"$in": ["RESERVED", "CONFIRMED"]},
			"tripId": {"$ne": trip_oid},
		},
		sort=[("updatedAt", -1)],
	)

	now = utcnow()
	if conflict:
		conflict_trip = get_trip(str(conflict.get("tripId"))) if conflict.get("tripId") else None
		conflict_msg = (
			f"Vehicle {selected_vehicle.get('vehicleCode')} is already reserved for "
			f"{(conflict_trip or {}).get('tripCode') or str(conflict.get('tripId'))}."
		)
		reservation = _upsert_vehicle_reservation(
			trip=trip,
			vehicle=selected_vehicle,
			status="CONFLICT",
			notes=_merge_notes(notes, conflict_msg),
			user_id=user_id,
			now=now,
		)
		_update_trip_vehicle_fields(
			trip,
			reservation=reservation,
			commitment_state="CONFLICT",
			now=now,
		)
		log_audit(
			action="trip.vehicle_reservation_conflict",
			entity_type="Trip",
			entity_id=trip_id,
			user_id=user_id,
			details={
				"tripCode": trip.get("tripCode"),
				"vehicleCode": selected_vehicle.get("vehicleCode"),
				"conflictTripId": str(conflict.get("tripId")) if conflict.get("tripId") else None,
				"reason": conflict_msg,
			},
		)
		raise ValidationError(conflict_msg)

	reservation = _upsert_vehicle_reservation(
		trip=trip,
		vehicle=selected_vehicle,
		status="RESERVED",
		notes=notes,
		user_id=user_id,
		now=now,
	)
	_update_trip_vehicle_fields(
		trip,
		reservation=reservation,
		commitment_state="RESERVED",
		now=now,
	)

	log_audit(
		action="trip.vehicle_reserved",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"vehicleCode": selected_vehicle.get("vehicleCode"),
			"reservationStatus": "RESERVED",
		},
	)

	return {"reservationStatus": "RESERVED", "vehicleCode": selected_vehicle.get("vehicleCode")}


def confirm_trip_vehicle_reservation(trip_id: str, notes: str | None = None, user_id=None) -> dict:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	db = get_db()
	reservation = db.vehicle_reservations.find_one(
		{"tripId": trip["_id"], "reservationStatus": {"$in": ["RESERVED", "CONFLICT", "CONFIRMED"]}},
		sort=[("updatedAt", -1)],
	)
	if reservation is None:
		raise ValidationError("No active reservation exists for this trip.")
	if reservation.get("reservationStatus") == "CONFLICT":
		raise ValidationError("Cannot confirm while reservation is in CONFLICT state.")

	vehicle = _get_vehicle_by_oid(reservation.get("vehicleId"))
	if vehicle is None:
		raise ValidationError("Reserved vehicle no longer exists.")
	_validate_vehicle_suitability_for_trip(trip, vehicle)

	now = utcnow()
	db.vehicle_reservations.update_one(
		{"_id": reservation["_id"]},
		{"$set": {"reservationStatus": "CONFIRMED", "notes": _merge_notes(notes, reservation.get("notes")), "updatedAt": now}},
	)

	updates = {
		"assignedVehicleCode": vehicle.get("vehicleCode"),
		"vehicleReservationStatus": "CONFIRMED",
		"vehicleCommitmentState": "CONFIRMED",
		"updatedAt": now,
	}
	db.trips.update_one({"_id": trip["_id"]}, {"$set": updates})

	log_audit(
		action="trip.vehicle_reservation_confirmed",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"vehicleCode": vehicle.get("vehicleCode"),
			"reservationStatus": "CONFIRMED",
		},
	)

	return {"reservationStatus": "CONFIRMED", "vehicleCode": vehicle.get("vehicleCode")}


def release_trip_vehicle_reservation(trip_id: str, notes: str | None = None, cancelled: bool = False, user_id=None) -> dict:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	db = get_db()
	reservation = db.vehicle_reservations.find_one(
		{"tripId": trip["_id"], "reservationStatus": {"$in": list(ACTIVE_RESERVATION_STATUSES)}},
		sort=[("updatedAt", -1)],
	)
	if reservation is None:
		raise ValidationError("No active reservation exists for this trip.")

	new_status = "CANCELLED" if cancelled else "RELEASED"
	now = utcnow()
	db.vehicle_reservations.update_one(
		{"_id": reservation["_id"]},
		{"$set": {"reservationStatus": new_status, "releasedAt": now, "notes": _merge_notes(notes, reservation.get("notes")), "updatedAt": now}},
	)

	db.trips.update_one(
		{"_id": trip["_id"]},
		{
			"$set": {
				"vehicleReservationStatus": new_status,
				"vehicleCommitmentState": _derive_vehicle_commitment_state(trip, None),
				"updatedAt": now,
			},
			"$unset": {
				"vehicleReservationId": "",
				"reservedVehicleId": "",
				"reservedVehicleCode": "",
			},
		},
	)

	log_audit(
		action="trip.vehicle_reservation_released",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={"tripCode": trip.get("tripCode"), "reservationStatus": new_status},
	)

	return {"reservationStatus": new_status}


def set_trip_ops_handoff_status(trip_id: str, handoff_status: str, notes: str | None = None, allow_blocked_override: bool = False, user_id=None) -> None:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	target = (handoff_status or "").strip().upper()
	if target not in OPS_HANDOFF_STATUS_VALUES:
		raise ValidationError("Invalid ops handoff status.")

	attach_trip_vehicle_context([trip])
	commitment = trip.get("_vehicleCommitmentState")
	compatibility_status = _trip_compatibility_status(trip)

	if target in {"READY_FOR_OPS", "HANDED_OVER"}:
		if compatibility_status == "BLOCKED" and not allow_blocked_override:
			raise ValidationError("Blocked compatibility trips cannot be marked ready for ops handoff.")
		if commitment in {"NO_VEHICLE", "SUGGESTED", "CONFLICT"}:
			raise ValidationError("Trip requires a valid reserved or confirmed vehicle before ops handoff.")

	now = utcnow()
	db = get_db()
	db.trips.update_one(
		{"_id": trip["_id"]},
		{"$set": {
			"opsHandoffStatus": target,
			"opsHandoffNotes": _str_or_none(notes),
			"opsHandoffAt": now,
			"updatedAt": now,
		}},
	)

	log_audit(
		action="trip.ops_handoff_status_updated",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"toStatus": target,
			"allowBlockedOverride": bool(allow_blocked_override),
			"notes": _str_or_none(notes),
		},
	)


def list_trips() -> list:
	db = get_db()
	_ensure_trip_indexes(db)
	trips = list(db.trips.find({}).sort("plannedDepartureAt", 1))
	_attach_refs(trips)
	attach_trip_vehicle_context(trips)
	return trips


def list_trips_for_board(
	origin_facility_id: str | None = None,
	destination_facility_id: str | None = None,
	status: str | None = None,
	live_execution_status: str | None = None,
	sort_by: str = "plannedDepartureAt",
	sort_dir: str = "asc",
) -> list:
	db = get_db()
	_ensure_trip_indexes(db)

	query = {}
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
	if live_execution_status:
		query["liveExecutionStatus"] = live_execution_status

	sort_whitelist = {
		"plannedDepartureAt": "plannedDepartureAt",
		"plannedArrivalAt": "plannedArrivalAt",
		"createdAt": "createdAt",
		"status": "status",
	}
	sort_field = sort_whitelist.get(sort_by, "plannedDepartureAt")
	direction = 1 if str(sort_dir).lower() != "desc" else -1

	trips = list(db.trips.find(query).sort(sort_field, direction))
	_attach_refs(trips)
	attach_trip_vehicle_context(trips)
	return trips


def get_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_trip_indexes(db)
	try:
		oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	trip = db.trips.find_one({"_id": oid})
	if trip:
		_attach_refs([trip])
		attach_trip_vehicle_context([trip])
	return trip


def get_trip_by_code(trip_code: str) -> dict | None:
	db = get_db()
	_ensure_trip_indexes(db)
	return db.trips.find_one({"tripCode": trip_code})


def get_trip_by_trip_plan_id(trip_plan_id: str) -> dict | None:
	db = get_db()
	_ensure_trip_indexes(db)
	try:
		oid = ObjectId(trip_plan_id)
	except (InvalidId, TypeError):
		return None
	trip = db.trips.find_one({"tripPlanId": oid})
	if trip:
		_attach_refs([trip])
	return trip


def get_trips_by_trip_plan_ids(trip_plan_ids: list[str]) -> dict[str, dict]:
	db = get_db()
	_ensure_trip_indexes(db)
	oids = []
	for plan_id in trip_plan_ids:
		try:
			oids.append(ObjectId(plan_id))
		except (InvalidId, TypeError):
			continue
	if not oids:
		return {}
	trips = list(db.trips.find({"tripPlanId": {"$in": oids}}))
	_attach_refs(trips)
	attach_trip_vehicle_context(trips)
	return {str(t["tripPlanId"]): t for t in trips}


def build_prefill_from_trip_plan(trip_plan_id: str) -> tuple[dict, dict]:
	plan = tp_svc.get_trip_plan(trip_plan_id)
	if plan is None:
		raise ValidationError("Trip plan not found.")

	if str(plan.get("status") or "") != TripPlanStatus.APPROVED.value:
		raise ValidationError("Trip proposal must be approved before conversion to a Trip.")

	if get_trip_by_trip_plan_id(trip_plan_id):
		raise ValidationError("A trip has already been created for this trip plan.")

	form_data = {
		"tripPlanId": trip_plan_id,
		"tripCode": _default_trip_code(plan.get("tripPlanCode", "")),
		"assignedVehicleCode": "",
		"assignedTrailerCode": "",
		"carrierName": "",
		"driverName": "",
		"driverPhone": "",
		"sealNo": "",
	}
	return plan, form_data


def create_trip_from_trip_plan(data: dict, user_id=None) -> str:
	require_fields(data, ["tripPlanId", "tripCode"])

	plan = tp_svc.get_trip_plan(data["tripPlanId"])
	if plan is None:
		raise ValidationError("Trip plan not found.")

	if str(plan.get("status") or "") != TripPlanStatus.APPROVED.value:
		raise ValidationError("Trip proposal must be approved before conversion to a Trip.")

	if get_trip_by_trip_plan_id(data["tripPlanId"]):
		raise ValidationError("A trip has already been created for this trip plan.")

	trip_code = (data.get("tripCode") or "").strip().upper()
	if get_trip_by_code(trip_code):
		raise ValidationError(f"Trip code '{trip_code}' is already in use.")

	status = TripState.PLANNED.value
	live_status = LiveExecutionStatus.ON_SCHEDULE.value
	_validate_from_plan_and_values(plan, status, live_status)

	now = utcnow()
	doc = {
		"tripCode": trip_code,
		"tripPlanId": plan["_id"],
		"laneId": plan.get("laneId"),
		"originFacilityId": plan.get("originFacilityId"),
		"destinationFacilityId": plan.get("destinationFacilityId"),
		"dispatchWaveId": None,
		"serviceStrategy": plan.get("serviceStrategy"),
		"vehicleTypeName": plan.get("vehicleTypeName"),
		"assignedVehicleCode": _str_or_none(data.get("assignedVehicleCode")),
		"assignedTrailerCode": _str_or_none(data.get("assignedTrailerCode")),
		"carrierName": _str_or_none(data.get("carrierName")),
		"driverName": _str_or_none(data.get("driverName")),
		"driverPhone": _str_or_none(data.get("driverPhone")),
		"plannedDepartureAt": plan.get("plannedDepartureAt"),
		"plannedArrivalAt": plan.get("plannedArrivalAt"),
		"actualLoadingStartedAt": None,
		"actualLoadingCompletedAt": None,
		"actualDepartureAt": None,
		"actualArrivalAt": None,
		"actualUnloadingStartedAt": None,
		"actualUnloadingCompletedAt": None,
		"status": status,
		"liveExecutionStatus": live_status,
		"sealNo": _str_or_none(data.get("sealNo")),
		"manifestClosedAt": None,
		"plannedWeightKg": plan.get("plannedWeightKg"),
		"actualWeightKg": None,
		"plannedVolumeM3": plan.get("plannedVolumeM3"),
		"actualVolumeM3": None,
		"plannedLoadUnits": plan.get("plannedLoadUnits"),
		"actualLoadUnits": None,
		"plannedParcelCount": plan.get("plannedParcelCount"),
		"actualParcelCount": None,
		"suggestedVehicleId": plan.get("suggestedVehicleId"),
		"suggestedVehicleCode": plan.get("suggestedVehicleCode"),
		"suggestedVehicleType": plan.get("suggestedVehicleType"),
		"compatibilityStatus": plan.get("compatibilityStatus") or "ALLOWED",
		"compatibilityMessage": plan.get("compatibilityMessage"),
		"dedicatedVehicleRequiredFlag": bool(plan.get("dedicatedVehicleRequiredFlag")),
		"adrPresentFlag": bool(plan.get("adrPresentFlag")),
		"planningWarnings": list(plan.get("planningWarnings") or []),
		"approvedAt": plan.get("approvedAt"),
		"approvedBy": plan.get("approvedBy"),
		"opsHandoffStatus": "NOT_READY",
		"dispatchOverrideReason": None,
		"lateDepartureReason": None,
		"createdAt": now,
		"updatedAt": now,
	}

	db = get_db()
	_ensure_trip_indexes(db)
	result = db.trips.insert_one(doc)
	trip_id = str(result.inserted_id)

	log_audit(
		action="trip.created",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={"tripCode": trip_code, "tripPlanId": str(plan["_id"])},
	)
	return trip_id


def get_allowed_next_statuses(current_status: str) -> list[str]:
	return sorted(TRIP_TRANSITIONS.get(current_status, set()))


def transition_trip_status(trip_id: str, target_status: str, reason: str | None = None, user_id=None) -> None:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	current_status = trip.get("status")
	target = (target_status or "").strip().upper()
	valid_statuses = {s.value for s in TripState}
	if target not in valid_statuses:
		raise ValidationError("Invalid target status.")

	allowed = TRIP_TRANSITIONS.get(current_status, set())
	if target not in allowed:
		allowed_text = ", ".join(sorted(allowed)) if allowed else "none"
		raise ValidationError(
			f"Invalid transition from {current_status} to {target}. Allowed next statuses: {allowed_text}."
		)

	reason_text = (reason or "").strip()
	if target == TripState.EXCEPTION.value and not reason_text:
		raise ValidationError("Reason is required when moving a trip to EXCEPTION.")

	updates = {
		"status": target,
		"updatedAt": utcnow(),
	}

	# Do not overwrite lifecycle timestamps if they were already captured.
	if target == TripState.LOADING.value and not trip.get("actualLoadingStartedAt"):
		updates["actualLoadingStartedAt"] = utcnow()
	if target == TripState.LOADED.value and not trip.get("actualLoadingCompletedAt"):
		updates["actualLoadingCompletedAt"] = utcnow()
	if target == TripState.DISPATCHED.value and not trip.get("actualDepartureAt"):
		updates["actualDepartureAt"] = utcnow()
	if target == TripState.ARRIVED.value and not trip.get("actualArrivalAt"):
		updates["actualArrivalAt"] = utcnow()
	if target == TripState.UNLOADING.value and not trip.get("actualUnloadingStartedAt"):
		updates["actualUnloadingStartedAt"] = utcnow()
	if target == TripState.COMPLETED.value and not trip.get("actualUnloadingCompletedAt"):
		updates["actualUnloadingCompletedAt"] = utcnow()

	if target == TripState.CANCELLED.value and reason_text:
		updates["dispatchOverrideReason"] = reason_text
	if target == TripState.EXCEPTION.value:
		updates["lateDepartureReason"] = reason_text

	db = get_db()
	_ensure_trip_indexes(db)
	db.trips.update_one({"_id": trip["_id"]}, {"$set": updates})

	log_audit(
		action="trip.status_transition",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"fromStatus": current_status,
			"toStatus": target,
			"reason": reason_text or None,
		},
	)


def update_live_execution_status(trip_id: str, live_status: str, user_id=None) -> None:
	trip = get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	target_live = (live_status or "").strip().upper()
	valid_live = {s.value for s in LiveExecutionStatus}
	if target_live not in valid_live:
		raise ValidationError("Invalid live execution status.")

	db = get_db()
	_ensure_trip_indexes(db)
	db.trips.update_one(
		{"_id": trip["_id"]},
		{"$set": {"liveExecutionStatus": target_live, "updatedAt": utcnow()}},
	)

	log_audit(
		action="trip.live_execution_status.updated",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"fromLiveExecutionStatus": trip.get("liveExecutionStatus"),
			"toLiveExecutionStatus": target_live,
		},
	)


def get_trip_transition_history(trip_id: str, limit: int = 30) -> list[dict]:
	db = get_db()
	return list(
		db.audit_logs.find(
			{
				"entity_type": "Trip",
				"entity_id": str(trip_id),
				"action": {"$in": ["trip.created", "trip.status_transition", "trip.live_execution_status.updated"]},
			}
		)
		.sort("timestamp", -1)
		.limit(limit)
	)


def list_load_units(
	load_unit_type: str | None = None,
	current_status: str | None = None,
	handling_mode: str | None = None,
	origin_facility_id: str | None = None,
	destination_facility_id: str | None = None,
	assignment_filter: str | None = None,
	sort_by: str = "createdAt",
	sort_dir: str = "desc",
) -> list:
	db = get_db()
	_ensure_trip_indexes(db)
	query = {}

	if load_unit_type:
		query["loadUnitType"] = load_unit_type
	if current_status:
		query["currentStatus"] = current_status
	if handling_mode:
		query["handlingMode"] = handling_mode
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
	if assignment_filter == "ASSIGNED":
		query["tripId"] = {"$ne": None}
	elif assignment_filter == "UNASSIGNED":
		query["tripId"] = None

	sort_whitelist = {
		"createdAt": "createdAt",
		"loadUnitCode": "loadUnitCode",
		"currentStatus": "currentStatus",
		"handlingMode": "handlingMode",
	}
	sort_field = sort_whitelist.get(sort_by, "createdAt")
	direction = 1 if str(sort_dir).lower() != "desc" else -1

	load_units = list(db.load_units.find(query).sort(sort_field, direction))
	_attach_load_unit_refs(load_units)
	return load_units


def get_load_unit(load_unit_id: str) -> dict | None:
	db = get_db()
	_ensure_trip_indexes(db)
	try:
		load_unit_oid = ObjectId(load_unit_id)
	except (InvalidId, TypeError):
		return None
	load_unit = db.load_units.find_one({"_id": load_unit_oid})
	if load_unit:
		_attach_load_unit_refs([load_unit])
		_attach_load_unit_hierarchy(load_unit)
		load_unit["_membershipItems"] = list_load_unit_items(load_unit_id)
	return load_unit


def get_load_unit_by_code(load_unit_code: str) -> dict | None:
	db = get_db()
	_ensure_trip_indexes(db)
	return db.load_units.find_one({"loadUnitCode": (load_unit_code or "").strip().upper()})


def list_load_units_for_trip(trip_id: str) -> list:
	trip = get_trip(trip_id)
	if trip is None:
		return []
	db = get_db()
	_ensure_trip_indexes(db)
	load_units = list(db.load_units.find({"tripId": trip["_id"]}).sort("loadUnitCode", 1))
	_attach_load_unit_refs(load_units)
	return load_units


def create_load_unit(data: dict, user_id=None) -> str:
	validated = _validate_and_normalize_load_unit_data(data)
	if get_load_unit_by_code(validated["loadUnitCode"]):
		raise ValidationError(f"Load unit code '{validated['loadUnitCode']}' is already in use.")

	now = utcnow()
	doc = {
		"loadUnitCode": validated["loadUnitCode"],
		"loadUnitType": validated["loadUnitType"],
		"handlingMode": validated["handlingMode"],
		"currentStatus": validated["currentStatus"],
		"groupBarcode": validated["groupBarcode"],
		"groupQrCode": validated["groupQrCode"],
		"groupLabelStatus": validated["groupLabelStatus"],
		"groupLabelPrintedAt": validated["groupLabelPrintedAt"],
		"parentLoadUnitId": validated["parentLoadUnitId"],
		"originFacilityId": validated["originFacilityId"],
		"currentFacilityId": validated["currentFacilityId"],
		"destinationFacilityId": validated["destinationFacilityId"],
		"tripId": validated["tripId"],
		"sealed": validated["sealed"],
		"weightKg": validated["weightKg"],
		"volumeM3": validated["volumeM3"],
		"parcelCount": validated["parcelCount"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}

	db = get_db()
	_ensure_trip_indexes(db)
	result = db.load_units.insert_one(doc)
	load_unit_id = str(result.inserted_id)

	log_audit(
		action="load_unit.created",
		entity_type="LoadUnit",
		entity_id=load_unit_id,
		user_id=user_id,
		details={
			"loadUnitCode": validated["loadUnitCode"],
			"loadUnitType": validated["loadUnitType"],
			"handlingMode": validated["handlingMode"],
			"currentStatus": validated["currentStatus"],
			"tripId": str(validated["tripId"]) if validated["tripId"] else None,
			"parentLoadUnitId": str(validated["parentLoadUnitId"]) if validated["parentLoadUnitId"] else None,
		},
	)
	return load_unit_id


def update_load_unit(load_unit_id: str, data: dict, user_id=None) -> None:
	existing = get_load_unit(load_unit_id)
	if existing is None:
		raise ValidationError("Load unit not found.")

	validated = _validate_and_normalize_load_unit_data(data, existing=existing)
	by_code = get_load_unit_by_code(validated["loadUnitCode"])
	if by_code and str(by_code["_id"]) != load_unit_id:
		raise ValidationError(f"Load unit code '{validated['loadUnitCode']}' is already in use.")

	updates = {
		"loadUnitCode": validated["loadUnitCode"],
		"loadUnitType": validated["loadUnitType"],
		"handlingMode": validated["handlingMode"],
		"currentStatus": validated["currentStatus"],
		"groupBarcode": validated["groupBarcode"],
		"groupQrCode": validated["groupQrCode"],
		"groupLabelStatus": validated["groupLabelStatus"],
		"groupLabelPrintedAt": validated["groupLabelPrintedAt"],
		"parentLoadUnitId": validated["parentLoadUnitId"],
		"originFacilityId": validated["originFacilityId"],
		"currentFacilityId": validated["currentFacilityId"],
		"destinationFacilityId": validated["destinationFacilityId"],
		"tripId": validated["tripId"],
		"sealed": validated["sealed"],
		"weightKg": validated["weightKg"],
		"volumeM3": validated["volumeM3"],
		"parcelCount": validated["parcelCount"],
		"notes": validated["notes"],
		"updatedAt": utcnow(),
	}

	db = get_db()
	_ensure_trip_indexes(db)
	db.load_units.update_one({"_id": existing["_id"]}, {"$set": updates})

	old_trip_id = existing.get("tripId")
	new_trip_id = validated.get("tripId")
	association_changed = str(old_trip_id or "") != str(new_trip_id or "")

	log_audit(
		action="load_unit.updated",
		entity_type="LoadUnit",
		entity_id=load_unit_id,
		user_id=user_id,
		details={
			"loadUnitCode": validated["loadUnitCode"],
			"handlingMode": validated["handlingMode"],
			"currentStatus": validated["currentStatus"],
			"tripId": str(new_trip_id) if new_trip_id else None,
			"parentLoadUnitId": str(validated["parentLoadUnitId"]) if validated["parentLoadUnitId"] else None,
		},
	)

	if association_changed:
		log_audit(
			action="load_unit.trip_association_changed",
			entity_type="LoadUnit",
			entity_id=load_unit_id,
			user_id=user_id,
			details={
				"loadUnitCode": validated["loadUnitCode"],
				"fromTripId": str(old_trip_id) if old_trip_id else None,
				"toTripId": str(new_trip_id) if new_trip_id else None,
			},
		)


def list_load_unit_items(load_unit_id: str) -> list:
	db = get_db()
	try:
		load_unit_oid = ObjectId(load_unit_id)
	except (InvalidId, TypeError):
		return []
	if db.load_units.find_one({"_id": load_unit_oid}, {"_id": 1}) is None:
		return []
	_ensure_trip_indexes(db)
	items = list(db.load_unit_items.find({"loadUnitId": load_unit_oid}).sort("createdAt", -1))
	_attach_load_unit_item_refs(items)
	return items


def create_load_unit_item(load_unit_id: str, data: dict, user_id=None) -> str:
	validated = _validate_and_normalize_load_unit_item_data(load_unit_id, data)
	now = utcnow()
	doc = {
		"loadUnitId": validated["loadUnitId"],
		"itemType": validated["itemType"],
		"itemRefId": validated["itemRefId"],
		"quantity": validated["quantity"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_trip_indexes(db)
	try:
		result = db.load_unit_items.insert_one(doc)
	except DuplicateKeyError:
		raise ValidationError("This membership already exists for the selected Load Unit.")
	item_id = str(result.inserted_id)

	if validated["itemType"] == LoadUnitItemType.LOAD_UNIT.value:
		db.load_units.update_one(
			{"_id": validated["itemRefId"]},
			{"$set": {"parentLoadUnitId": validated["loadUnitId"], "updatedAt": utcnow()}},
		)

	log_audit(
		action="load_unit_item.created",
		entity_type="LoadUnitItem",
		entity_id=item_id,
		user_id=user_id,
		details={
			"loadUnitId": str(validated["loadUnitId"]),
			"itemType": validated["itemType"],
			"itemRefId": str(validated["itemRefId"]),
			"quantity": validated["quantity"],
		},
	)
	return item_id


def update_load_unit_item(load_unit_id: str, item_id: str, data: dict, user_id=None) -> None:
	item = get_load_unit_item(item_id)
	if item is None:
		raise ValidationError("Load Unit item not found.")
	if str(item.get("loadUnitId")) != str(load_unit_id):
		raise ValidationError("Membership item does not belong to this Load Unit.")

	quantity = _parse_non_negative_int(
		data.get("quantity") if data.get("quantity") not in (None, "") else item.get("quantity") or 1,
		"quantity",
	)
	validated = {"quantity": quantity if quantity is not None else 1}
	db = get_db()
	_ensure_trip_indexes(db)
	db.load_unit_items.update_one(
		{"_id": item["_id"]},
		{"$set": {"quantity": validated["quantity"], "updatedAt": utcnow()}},
	)

	log_audit(
		action="load_unit_item.updated",
		entity_type="LoadUnitItem",
		entity_id=item_id,
		user_id=user_id,
		details={
			"loadUnitId": str(item.get("loadUnitId")),
			"itemType": item.get("itemType"),
			"itemRefId": str(item.get("itemRefId")),
			"quantity": validated["quantity"],
		},
	)


def delete_load_unit_item(load_unit_id: str, item_id: str, user_id=None) -> None:
	item = get_load_unit_item(item_id)
	if item is None:
		raise ValidationError("Load Unit item not found.")
	if str(item.get("loadUnitId")) != str(load_unit_id):
		raise ValidationError("Membership item does not belong to this Load Unit.")

	db = get_db()
	_ensure_trip_indexes(db)
	db.load_unit_items.delete_one({"_id": item["_id"]})

	if item.get("itemType") == LoadUnitItemType.LOAD_UNIT.value:
		child = db.load_units.find_one({"_id": item.get("itemRefId")})
		if child and child.get("parentLoadUnitId") == item.get("loadUnitId"):
			db.load_units.update_one(
				{"_id": child["_id"]},
				{"$set": {"parentLoadUnitId": None, "updatedAt": utcnow()}},
			)

	log_audit(
		action="load_unit_item.deleted",
		entity_type="LoadUnitItem",
		entity_id=item_id,
		user_id=user_id,
		details={
			"loadUnitId": str(item.get("loadUnitId")),
			"itemType": item.get("itemType"),
			"itemRefId": str(item.get("itemRefId")),
			"quantity": item.get("quantity"),
		},
	)


def get_load_unit_item(item_id: str) -> dict | None:
	db = get_db()
	try:
		item_oid = ObjectId(item_id)
	except (InvalidId, TypeError):
		return None
	item = db.load_unit_items.find_one({"_id": item_oid})
	if item:
		_attach_load_unit_item_refs([item])
	return item


def _validate_from_plan_and_values(plan: dict, status: str, live_status: str) -> None:
	valid_statuses = {s.value for s in TripState}
	if status not in valid_statuses:
		raise ValidationError("Invalid trip status.")

	valid_live = {s.value for s in LiveExecutionStatus}
	if live_status not in valid_live:
		raise ValidationError("Invalid live execution status.")

	dep = plan.get("plannedDepartureAt")
	arr = plan.get("plannedArrivalAt")
	if dep and arr and arr <= dep:
		raise ValidationError("Planned arrival must be later than planned departure.")

	for field in ("plannedWeightKg", "plannedVolumeM3", "plannedLoadUnits", "plannedParcelCount"):
		val = plan.get(field)
		if val is not None and val < 0:
			raise ValidationError(f"{field} cannot be negative.")

	lane_origin = plan.get("originFacilityId")
	lane_dest = plan.get("destinationFacilityId")
	if lane_origin is None or lane_dest is None:
		raise ValidationError("Trip plan must have origin and destination facilities.")


def _validate_and_normalize_load_unit_data(data: dict, existing: dict | None = None) -> dict:
	require_fields(
		data,
		["loadUnitCode", "loadUnitType", "currentStatus", "handlingMode", "originFacilityId", "destinationFacilityId"],
	)

	load_unit_code = (data.get("loadUnitCode") or "").strip().upper()
	load_unit_type = (data.get("loadUnitType") or "").strip().upper()
	current_status = (data.get("currentStatus") or "").strip().upper()
	handling_mode = (data.get("handlingMode") or "").strip().upper()
	group_barcode = _str_or_none(data.get("groupBarcode"))
	group_qr_code = _str_or_none(data.get("groupQrCode"))
	group_label_status = (data.get("groupLabelStatus") or "").strip().upper()
	group_label_printed_at = _parse_optional_datetime(data.get("groupLabelPrintedAt"), "groupLabelPrintedAt")

	if load_unit_type not in {value.value for value in LoadUnitType}:
		raise ValidationError("Invalid loadUnitType.")
	if current_status not in {value.value for value in LoadUnitStatus}:
		raise ValidationError("Invalid currentStatus.")
	if handling_mode not in {value.value for value in LoadUnitHandlingMode}:
		raise ValidationError("Invalid handlingMode.")
	valid_label_statuses = {value.value for value in GroupLabelStatus}
	if group_label_status and group_label_status not in valid_label_statuses:
		raise ValidationError("Invalid groupLabelStatus.")

	if handling_mode == LoadUnitHandlingMode.LOOSE.value:
		group_label_status = group_label_status or GroupLabelStatus.NOT_REQUIRED.value
	else:
		group_label_status = group_label_status or GroupLabelStatus.NOT_PRINTED.value

	if group_label_status == GroupLabelStatus.NOT_REQUIRED.value and handling_mode != LoadUnitHandlingMode.LOOSE.value:
		raise ValidationError("groupLabelStatus NOT_REQUIRED is valid only for LOOSE handlingMode.")

	origin_facility_id = _parse_required_object_id(data.get("originFacilityId"), "originFacilityId")
	destination_facility_id = _parse_required_object_id(data.get("destinationFacilityId"), "destinationFacilityId")
	if origin_facility_id == destination_facility_id:
		raise ValidationError("originFacilityId and destinationFacilityId cannot be the same.")

	current_facility_id = _parse_optional_object_id(data.get("currentFacilityId"), "currentFacilityId")
	trip_id = _parse_optional_object_id(data.get("tripId"), "tripId")
	parent_load_unit_id = _parse_optional_object_id(data.get("parentLoadUnitId"), "parentLoadUnitId")

	sealed = bool(data.get("sealed"))
	weight_kg = _parse_non_negative_float(data.get("weightKg"), "weightKg")
	volume_m3 = _parse_non_negative_float(data.get("volumeM3"), "volumeM3")
	parcel_count = _parse_non_negative_int(data.get("parcelCount"), "parcelCount")
	notes = _str_or_none(data.get("notes"))

	db = get_db()
	_ensure_trip_indexes(db)
	if db.facilities.find_one({"_id": origin_facility_id}) is None:
		raise ValidationError("originFacilityId does not reference an existing Facility.")
	if db.facilities.find_one({"_id": destination_facility_id}) is None:
		raise ValidationError("destinationFacilityId does not reference an existing Facility.")
	if current_facility_id and db.facilities.find_one({"_id": current_facility_id}) is None:
		raise ValidationError("currentFacilityId does not reference an existing Facility.")
	if parent_load_unit_id and db.load_units.find_one({"_id": parent_load_unit_id}) is None:
		raise ValidationError("parentLoadUnitId does not reference an existing Load Unit.")

	if existing is not None and parent_load_unit_id and parent_load_unit_id == existing.get("_id"):
		raise ValidationError("Load Unit cannot be its own parent.")

	if existing is not None and parent_load_unit_id and _is_ancestor_load_unit(parent_load_unit_id, existing.get("_id")):
		raise ValidationError("Circular parent-child relationship is not allowed.")

	trip = None
	if trip_id:
		trip = db.trips.find_one({"_id": trip_id})
		if trip is None:
			raise ValidationError("tripId does not reference an existing Trip.")

	if trip and trip.get("originFacilityId") and trip.get("originFacilityId") != origin_facility_id:
		raise ValidationError("Load Unit origin must match Trip origin when tripId is set.")
	if trip and trip.get("destinationFacilityId") and trip.get("destinationFacilityId") != destination_facility_id:
		raise ValidationError("Load Unit destination must match Trip destination when tripId is set.")

	if trip_id and current_status == LoadUnitStatus.CREATED.value:
		current_status = LoadUnitStatus.ALLOCATED_TO_TRIP.value

	if not trip_id and current_status in {
		LoadUnitStatus.ALLOCATED_TO_TRIP.value,
		LoadUnitStatus.LOADED.value,
		LoadUnitStatus.IN_TRANSIT.value,
	}:
		raise ValidationError("Load Unit status requires tripId for allocated or transport states.")

	if handling_mode in {LoadUnitHandlingMode.GROUPED.value, LoadUnitHandlingMode.NESTED_GROUP.value}:
		if not group_barcode and not group_qr_code:
			# Allow gradual adoption: not mandatory, but keep warning-level logic visible to users via notes.
			pass
	if handling_mode == LoadUnitHandlingMode.LOOSE.value:
		if group_label_status not in {GroupLabelStatus.NOT_REQUIRED.value, GroupLabelStatus.NOT_PRINTED.value} and not (group_barcode or group_qr_code):
			raise ValidationError("LOOSE handlingMode cannot use attached/damaged/replaced label states without barcode or QR.")

	if existing is not None:
		existing_trip_id = existing.get("tripId")
		if existing_trip_id and not trip_id:
			existing_status = existing.get("currentStatus")
			if existing_status in {LoadUnitStatus.LOADED.value, LoadUnitStatus.IN_TRANSIT.value}:
				raise ValidationError("Cannot remove trip association while Load Unit is LOADED or IN_TRANSIT.")
			if existing_status == LoadUnitStatus.ALLOCATED_TO_TRIP.value:
				current_status = LoadUnitStatus.CREATED.value

	return {
		"loadUnitCode": load_unit_code,
		"loadUnitType": load_unit_type,
		"handlingMode": handling_mode,
		"currentStatus": current_status,
		"groupBarcode": group_barcode,
		"groupQrCode": group_qr_code,
		"groupLabelStatus": group_label_status,
		"groupLabelPrintedAt": group_label_printed_at,
		"parentLoadUnitId": parent_load_unit_id,
		"originFacilityId": origin_facility_id,
		"currentFacilityId": current_facility_id,
		"destinationFacilityId": destination_facility_id,
		"tripId": trip_id,
		"sealed": sealed,
		"weightKg": weight_kg,
		"volumeM3": volume_m3,
		"parcelCount": parcel_count,
		"notes": notes,
	}


def _default_trip_code(trip_plan_code: str) -> str:
	base = (trip_plan_code or "TRIP").strip().upper()
	return f"{base}-RUN"


def _str_or_none(val):
	s = (val or "").strip()
	return s or None


def _parse_required_object_id(value, field_name: str) -> ObjectId:
	try:
		oid = ObjectId((value or "").strip())
	except (InvalidId, TypeError, AttributeError):
		raise ValidationError(f"{field_name} must be a valid identifier.")
	return oid


def _parse_optional_object_id(value, field_name: str) -> ObjectId | None:
	if value in (None, ""):
		return None
	return _parse_required_object_id(value, field_name)


def _parse_non_negative_float(value, field_name: str) -> float | None:
	if value in (None, ""):
		return None
	try:
		parsed = float(value)
	except (TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a valid number.")
	if parsed < 0:
		raise ValidationError(f"{field_name} cannot be negative.")
	return parsed


def _parse_non_negative_int(value, field_name: str) -> int | None:
	if value in (None, ""):
		return None
	try:
		parsed = int(value)
	except (TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a whole number.")
	if parsed < 0:
		raise ValidationError(f"{field_name} cannot be negative.")
	return parsed


def _parse_optional_datetime(value, field_name: str) -> datetime | None:
	if value in (None, ""):
		return None
	try:
		return datetime.fromisoformat(str(value))
	except (TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a valid datetime.")


def _is_ancestor_load_unit(target_id: ObjectId, maybe_ancestor_id: ObjectId) -> bool:
	"""Return True when maybe_ancestor_id is found in target's parent chain."""
	db = get_db()
	visited = set()
	current = db.load_units.find_one({"_id": target_id})
	while current and current.get("parentLoadUnitId"):
		parent_id = current.get("parentLoadUnitId")
		if parent_id == maybe_ancestor_id:
			return True
		if parent_id in visited:
			break
		visited.add(parent_id)
		current = db.load_units.find_one({"_id": parent_id}, {"parentLoadUnitId": 1})
	return False


def _has_containment_path(start_load_unit_id: ObjectId, target_load_unit_id: ObjectId) -> bool:
	"""Return True when target is reachable from start by LOAD_UNIT membership edges."""
	db = get_db()
	queue = [start_load_unit_id]
	visited = set()
	while queue:
		current = queue.pop(0)
		if current == target_load_unit_id:
			return True
		if current in visited:
			continue
		visited.add(current)
		for edge in db.load_unit_items.find({"loadUnitId": current, "itemType": LoadUnitItemType.LOAD_UNIT.value}, {"itemRefId": 1}):
			child_ref = edge.get("itemRefId")
			if isinstance(child_ref, ObjectId):
				queue.append(child_ref)
	return False


def _attach_load_unit_hierarchy(load_unit: dict) -> None:
	db = get_db()
	parent_id = load_unit.get("parentLoadUnitId")
	if parent_id:
		load_unit["_parentLoadUnit"] = db.load_units.find_one({"_id": parent_id}, {"loadUnitCode": 1, "loadUnitType": 1, "currentStatus": 1})
	else:
		load_unit["_parentLoadUnit"] = None

	children = list(
		db.load_units.find(
			{"parentLoadUnitId": load_unit["_id"]},
			{"loadUnitCode": 1, "loadUnitType": 1, "handlingMode": 1, "currentStatus": 1, "tripId": 1},
		).sort("loadUnitCode", 1)
	)
	if children:
		_attach_load_unit_refs(children)
	load_unit["_childLoadUnits"] = children


def _attach_load_unit_item_refs(items: list) -> None:
	if not items:
		return
	db = get_db()
	load_unit_ids = set()
	shipment_ids = set()
	shipment_nos = set()
	for item in items:
		if item.get("loadUnitId"):
			load_unit_ids.add(item["loadUnitId"])
		if item.get("itemType") == LoadUnitItemType.LOAD_UNIT.value and isinstance(item.get("itemRefId"), ObjectId):
			load_unit_ids.add(item["itemRefId"])
		if item.get("itemType") == LoadUnitItemType.SHIPMENT.value:
			ref = item.get("itemRefId")
			if isinstance(ref, ObjectId):
				shipment_ids.add(ref)
			elif isinstance(ref, str):
				shipment_nos.add(ref)

	load_units = {
		doc["_id"]: doc
		for doc in db.load_units.find({"_id": {"$in": list(load_unit_ids)}}, {"loadUnitCode": 1, "loadUnitType": 1, "currentStatus": 1})
	} if load_unit_ids else {}

	shipments = {}
	if "shipments" in db.list_collection_names():
		query = {"$or": []}
		if shipment_ids:
			query["$or"].append({"_id": {"$in": list(shipment_ids)}})
		if shipment_nos:
			query["$or"].append({"shipmentNo": {"$in": list(shipment_nos)}})
		if query["$or"]:
			for doc in db.shipments.find(query, {"shipmentNo": 1}):
				shipments[str(doc.get("_id"))] = doc
				if doc.get("shipmentNo"):
					shipments[str(doc.get("shipmentNo"))] = doc

	for item in items:
		item["_loadUnit"] = load_units.get(item.get("loadUnitId"))
		item["_itemLoadUnit"] = None
		item["_itemShipment"] = None
		if item.get("itemType") == LoadUnitItemType.LOAD_UNIT.value:
			item["_itemLoadUnit"] = load_units.get(item.get("itemRefId"))
		elif item.get("itemType") == LoadUnitItemType.SHIPMENT.value:
			ref = item.get("itemRefId")
			item["_itemShipment"] = shipments.get(str(ref))


def _validate_and_normalize_load_unit_item_data(load_unit_id: str, data: dict, existing: dict | None = None) -> dict:
	require_fields(data, ["itemType", "itemRefId"])
	parent_load_unit = get_load_unit(load_unit_id)
	if parent_load_unit is None:
		raise ValidationError("Load Unit not found.")
	if parent_load_unit.get("handlingMode") == LoadUnitHandlingMode.LOOSE.value:
		raise ValidationError("LOOSE Load Unit cannot contain membership items. Set handlingMode to GROUPED or NESTED_GROUP.")

	item_type = (data.get("itemType") or "").strip().upper()
	if item_type not in {value.value for value in LoadUnitItemType}:
		raise ValidationError("Invalid itemType.")

	quantity = _parse_non_negative_int(data.get("quantity") if data.get("quantity") not in (None, "") else 1, "quantity")
	quantity = quantity if quantity is not None else 1

	item_ref_raw = (data.get("itemRefId") or "").strip()
	db = get_db()
	resolved_ref = None

	if item_type == LoadUnitItemType.LOAD_UNIT.value:
		child_id = _parse_required_object_id(item_ref_raw, "itemRefId")
		if child_id == parent_load_unit["_id"]:
			raise ValidationError("Load Unit cannot directly contain itself.")
		child = db.load_units.find_one({"_id": child_id})
		if child is None:
			raise ValidationError("itemRefId must reference an existing Load Unit.")
		if _has_containment_path(child_id, parent_load_unit["_id"]):
			raise ValidationError("Recursive containment is not allowed.")
		resolved_ref = child_id
	else:
		if "shipments" in db.list_collection_names() and db.shipments.count_documents({}) > 0:
			shipment = None
			try:
				shipment = db.shipments.find_one({"_id": ObjectId(item_ref_raw)})
			except (InvalidId, TypeError):
				shipment = db.shipments.find_one({"shipmentNo": item_ref_raw})
			if shipment is None:
				raise ValidationError("itemRefId must reference an existing Shipment.")
			resolved_ref = shipment.get("_id")
		else:
			resolved_ref = item_ref_raw

	if existing is not None and item_type != existing.get("itemType"):
		raise ValidationError("itemType cannot be changed during update.")

	return {
		"loadUnitId": parent_load_unit["_id"],
		"itemType": item_type,
		"itemRefId": resolved_ref,
		"quantity": quantity,
	}


def _resolve_vehicle_for_reservation(trip: dict, vehicle_id: str | None = None, use_suggested: bool = False) -> dict:
	db = get_db()

	resolved_id = None
	if vehicle_id:
		try:
			resolved_id = ObjectId(str(vehicle_id))
		except (InvalidId, TypeError):
			raise ValidationError("Invalid vehicle id.")
	elif use_suggested:
		suggested = trip.get("suggestedVehicleId")
		if not suggested and trip.get("_tripPlan"):
			suggested = trip["_tripPlan"].get("suggestedVehicleId")
		if suggested:
			resolved_id = suggested

	if not resolved_id:
		raise ValidationError("No vehicle selected. Provide a vehicle or reserve suggested vehicle.")

	vehicle = db.vehicles.find_one({"_id": resolved_id})
	if vehicle is None:
		raise ValidationError("Vehicle not found.")
	return vehicle


def _validate_vehicle_suitability_for_trip(trip: dict, vehicle: dict) -> None:
	if not bool(vehicle.get("isActive")):
		raise ValidationError("Vehicle is inactive.")

	vehicle_status = str(vehicle.get("status") or "").upper()
	if vehicle_status in {
		VehicleStatus.MAINTENANCE.value,
		VehicleStatus.BLOCKED.value,
		VehicleStatus.RETIRED.value,
	}:
		raise ValidationError(f"Vehicle status {vehicle_status} is not reservable.")

	if vehicle_status not in {VehicleStatus.AVAILABLE.value, VehicleStatus.ASSIGNED.value}:
		raise ValidationError(f"Vehicle status {vehicle_status} is not available for reservation.")

	trip_origin = trip.get("originFacilityId")
	if trip_origin and vehicle.get("currentFacilityId") and vehicle.get("currentFacilityId") != trip_origin:
		raise ValidationError("Vehicle is not currently at trip origin facility.")

	lane = trip.get("_lane")
	lane_type = str((lane or {}).get("laneType") or "").upper()
	if lane_type == "LINEHAUL" and not bool(vehicle.get("supportsLinehaul")):
		raise ValidationError("Vehicle is not suitable for linehaul lane.")
	if lane_type == "FEEDER" and not bool(vehicle.get("supportsFeeder")):
		raise ValidationError("Vehicle is not suitable for feeder lane.")

	if bool(_trip_adr_flag(trip)) and not bool(vehicle.get("adrCertified")):
		raise ValidationError("ADR-capable vehicle is required for this trip.")


def _trip_adr_flag(trip: dict) -> bool:
	if trip.get("adrPresentFlag") is not None:
		return bool(trip.get("adrPresentFlag"))
	if trip.get("_tripPlan"):
		return bool(trip["_tripPlan"].get("adrPresentFlag"))
	return False


def _trip_compatibility_status(trip: dict) -> str:
	status = trip.get("compatibilityStatus")
	if status:
		return str(status).upper()
	if trip.get("_tripPlan"):
		return str(trip["_tripPlan"].get("compatibilityStatus") or "ALLOWED").upper()
	return "ALLOWED"


def _upsert_vehicle_reservation(trip: dict, vehicle: dict, status: str, notes: str | None, user_id=None, now: datetime | None = None) -> dict:
	now = now or utcnow()
	db = get_db()

	reservation = db.vehicle_reservations.find_one({"tripId": trip["_id"]})
	if reservation is None:
		code = f"VR-{trip.get('tripCode', 'TRIP')}-{now.strftime('%Y%m%d%H%M%S')}"
		doc = {
			"reservationCode": code[:48],
			"tripId": trip["_id"],
			"vehicleId": vehicle["_id"],
			"vehicleCode": vehicle.get("vehicleCode"),
			"reservationStatus": status,
			"reservedBy": user_id,
			"reservedAt": now,
			"releasedAt": None,
			"notes": _str_or_none(notes),
			"createdAt": now,
			"updatedAt": now,
		}
		result = db.vehicle_reservations.insert_one(doc)
		doc["_id"] = result.inserted_id
		return doc

	db.vehicle_reservations.update_one(
		{"_id": reservation["_id"]},
		{"$set": {
			"vehicleId": vehicle["_id"],
			"vehicleCode": vehicle.get("vehicleCode"),
			"reservationStatus": status,
			"reservedBy": user_id,
			"reservedAt": now,
			"releasedAt": None,
			"notes": _str_or_none(_merge_notes(notes, reservation.get("notes"))),
			"updatedAt": now,
		}},
	)
	reservation.update({
		"vehicleId": vehicle["_id"],
		"vehicleCode": vehicle.get("vehicleCode"),
		"reservationStatus": status,
		"reservedBy": user_id,
		"reservedAt": now,
		"releasedAt": None,
		"notes": _str_or_none(_merge_notes(notes, reservation.get("notes"))),
		"updatedAt": now,
	})
	return reservation


def _update_trip_vehicle_fields(trip: dict, reservation: dict, commitment_state: str, now: datetime | None = None) -> None:
	now = now or utcnow()
	db = get_db()
	db.trips.update_one(
		{"_id": trip["_id"]},
		{"$set": {
			"vehicleReservationId": reservation.get("_id"),
			"vehicleReservationStatus": reservation.get("reservationStatus"),
			"reservedVehicleId": reservation.get("vehicleId"),
			"reservedVehicleCode": reservation.get("vehicleCode"),
			"vehicleCommitmentState": commitment_state,
			"updatedAt": now,
		}},
	)


def _derive_vehicle_commitment_state(trip: dict, reservation: dict | None) -> str:
	if reservation:
		res_status = str(reservation.get("reservationStatus") or "").upper()
		if res_status == "CONFIRMED":
			return "CONFIRMED"
		if res_status == "RESERVED":
			return "RESERVED"
		if res_status == "CONFLICT":
			return "CONFLICT"

	if trip.get("assignedVehicleCode"):
		return "CONFIRMED"

	if trip.get("suggestedVehicleCode"):
		return "SUGGESTED"
	if trip.get("_tripPlan") and trip["_tripPlan"].get("suggestedVehicleCode"):
		return "SUGGESTED"

	return "NO_VEHICLE"


def _merge_notes(first: str | None, second: str | None) -> str | None:
	a = (first or "").strip()
	b = (second or "").strip()
	if a and b:
		if a == b:
			return a
		return f"{a} | {b}"
	return a or b or None


def _get_vehicle_by_oid(vehicle_oid) -> dict | None:
	if not vehicle_oid:
		return None
	db = get_db()
	return db.vehicles.find_one({"_id": vehicle_oid})


def _attach_refs(trips: list) -> None:
	if not trips:
		return
	db = get_db()

	plan_ids = {t.get("tripPlanId") for t in trips if t.get("tripPlanId")}
	lane_ids = {t.get("laneId") for t in trips if t.get("laneId")}
	fac_ids = set()
	for t in trips:
		if t.get("originFacilityId"):
			fac_ids.add(t["originFacilityId"])
		if t.get("destinationFacilityId"):
			fac_ids.add(t["destinationFacilityId"])

	plans = {
		p["_id"]: p
		for p in db.trip_plans.find({"_id": {"$in": list(plan_ids)}}, {"tripPlanCode": 1, "planningCycleId": 1})
	} if plan_ids else {}

	lanes = {
		l["_id"]: l
		for l in db.lanes.find({"_id": {"$in": list(lane_ids)}}, {"laneCode": 1})
	} if lane_ids else {}

	facilities = {
		f["_id"]: f
		for f in db.facilities.find({"_id": {"$in": list(fac_ids)}}, {"facilityCode": 1, "name": 1})
	} if fac_ids else {}

	for t in trips:
		t["_tripPlan"] = plans.get(t.get("tripPlanId"))
		t["_lane"] = lanes.get(t.get("laneId"))
		t["_originFacility"] = facilities.get(t.get("originFacilityId"))
		t["_destinationFacility"] = facilities.get(t.get("destinationFacilityId"))


def _attach_load_unit_refs(load_units: list) -> None:
	if not load_units:
		return
	db = get_db()

	facility_ids = set()
	trip_ids = set()
	parent_ids = set()
	for unit in load_units:
		if unit.get("originFacilityId"):
			facility_ids.add(unit["originFacilityId"])
		if unit.get("destinationFacilityId"):
			facility_ids.add(unit["destinationFacilityId"])
		if unit.get("currentFacilityId"):
			facility_ids.add(unit["currentFacilityId"])
		if unit.get("tripId"):
			trip_ids.add(unit["tripId"])
		if unit.get("parentLoadUnitId"):
			parent_ids.add(unit["parentLoadUnitId"])

	facilities = {
		item["_id"]: item
		for item in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
	} if facility_ids else {}

	trips = {
		item["_id"]: item
		for item in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1, "status": 1})
	} if trip_ids else {}

	parents = {
		item["_id"]: item
		for item in db.load_units.find({"_id": {"$in": list(parent_ids)}}, {"loadUnitCode": 1, "loadUnitType": 1})
	} if parent_ids else {}

	for unit in load_units:
		unit["_originFacility"] = facilities.get(unit.get("originFacilityId"))
		unit["_destinationFacility"] = facilities.get(unit.get("destinationFacilityId"))
		unit["_currentFacility"] = facilities.get(unit.get("currentFacilityId"))
		unit["_trip"] = trips.get(unit.get("tripId"))
		unit["_parentLoadUnit"] = parents.get(unit.get("parentLoadUnitId"))


def _ensure_trip_indexes(db):
	db.trips.create_index("tripCode", unique=True, name="ux_trip_code")
	db.trips.create_index("tripPlanId", unique=True, name="ux_trip_plan_id")
	db.trips.create_index("plannedDepartureAt", name="ix_trip_planned_departure")
	db.trips.create_index("opsHandoffStatus", name="ix_trip_ops_handoff_status")
	db.trips.create_index("vehicleReservationStatus", name="ix_trip_vehicle_reservation_status")

	db.load_units.create_index("loadUnitCode", unique=True, name="ux_load_unit_code")
	db.load_units.create_index("tripId", name="ix_load_unit_trip_id")
	db.load_units.create_index("parentLoadUnitId", name="ix_load_unit_parent_id")
	db.load_units.create_index("originFacilityId", name="ix_load_unit_origin_facility_id")
	db.load_units.create_index("destinationFacilityId", name="ix_load_unit_destination_facility_id")
	db.load_units.create_index("currentStatus", name="ix_load_unit_status")
	db.load_units.create_index("loadUnitType", name="ix_load_unit_type")
	db.load_units.create_index("handlingMode", name="ix_load_unit_handling_mode")
	db.load_units.create_index("groupLabelStatus", name="ix_load_unit_group_label_status")
	db.load_units.create_index("groupBarcode", name="ix_load_unit_group_barcode")
	db.load_units.create_index("groupQrCode", name="ix_load_unit_group_qrcode")
	db.load_units.create_index("createdAt", name="ix_load_unit_created_at")

	db.load_unit_items.create_index("loadUnitId", name="ix_load_unit_item_load_unit_id")
	db.load_unit_items.create_index("itemType", name="ix_load_unit_item_type")
	db.load_unit_items.create_index("itemRefId", name="ix_load_unit_item_ref_id")
	db.load_unit_items.create_index(
		[("loadUnitId", 1), ("itemType", 1), ("itemRefId", 1)],
		unique=True,
		name="ux_load_unit_item_membership",
	)

	db.vehicle_reservations.create_index("reservationCode", unique=True, name="ux_vehicle_reservation_code")
	db.vehicle_reservations.create_index("tripId", unique=True, name="ux_vehicle_reservation_trip_id")
	db.vehicle_reservations.create_index("vehicleId", name="ix_vehicle_reservation_vehicle_id")
	db.vehicle_reservations.create_index("reservationStatus", name="ix_vehicle_reservation_status")
	db.vehicle_reservations.create_index("updatedAt", name="ix_vehicle_reservation_updated_at")

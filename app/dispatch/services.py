"""Service layer for Dispatch Trip operations."""

from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import TripState, LiveExecutionStatus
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


def list_trips() -> list:
	db = get_db()
	_ensure_trip_indexes(db)
	trips = list(db.trips.find({}).sort("plannedDepartureAt", 1))
	_attach_refs(trips)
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
	return {str(t["tripPlanId"]): t for t in trips}


def build_prefill_from_trip_plan(trip_plan_id: str) -> tuple[dict, dict]:
	plan = tp_svc.get_trip_plan(trip_plan_id)
	if plan is None:
		raise ValidationError("Trip plan not found.")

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


def _default_trip_code(trip_plan_code: str) -> str:
	base = (trip_plan_code or "TRIP").strip().upper()
	return f"{base}-RUN"


def _str_or_none(val):
	s = (val or "").strip()
	return s or None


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


def _ensure_trip_indexes(db):
	db.trips.create_index("tripCode", unique=True, name="ux_trip_code")
	db.trips.create_index("tripPlanId", unique=True, name="ux_trip_plan_id")
	db.trips.create_index("plannedDepartureAt", name="ix_trip_planned_departure")

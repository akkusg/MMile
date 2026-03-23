"""Service layer for Hub Operations receiving and reconciliation flows."""

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.enums import (
	LiveExecutionStatus,
	ReconciliationDiscrepancyType,
	ReconciliationStatus,
	TripState,
)
from app.common.utils import utcnow
from app.common.validators import ValidationError
from app.dispatch import services as dispatch_svc
from app.extensions import get_db
from app.hub_ops import models


INBOUND_BOARD_STATUSES = {
	TripState.IN_TRANSIT.value,
	TripState.ARRIVED.value,
	TripState.AWAITING_DOCK.value,
	TripState.UNLOADING.value,
}

AT_RISK_LIVE_STATUSES = {
	LiveExecutionStatus.AT_RISK.value,
	LiveExecutionStatus.SEVERELY_DELAYED.value,
	LiveExecutionStatus.OFF_ROUTE.value,
	LiveExecutionStatus.STOPPED_UNEXPECTEDLY.value,
	LiveExecutionStatus.RECOVERY_IN_PROGRESS.value,
}


def list_inbound_trips(
	destination_facility_id: str | None = None,
	status: str | None = None,
	live_execution_status: str | None = None,
	sort_by: str = "plannedArrivalAt",
	sort_dir: str = "asc",
) -> list:
	db = get_db()
	_ensure_indexes(db)

	query = {"status": {"$in": list(INBOUND_BOARD_STATUSES)}}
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
		"plannedArrivalAt": "plannedArrivalAt",
		"actualArrivalAt": "actualArrivalAt",
		"createdAt": "createdAt",
	}
	sort_field = sort_whitelist.get(sort_by, "plannedArrivalAt")
	direction = 1 if str(sort_dir).lower() != "desc" else -1

	trips = list(db.trips.find(query).sort(sort_field, direction))
	dispatch_svc._attach_refs(trips)
	_attach_reconciliations(trips)
	return trips


def get_inbound_summary() -> dict:
	trips = list_inbound_trips()
	summary = {
		"trips_inbound": len(trips),
		"awaiting_dock": 0,
		"unloading": 0,
		"discrepancies_found": 0,
	}
	for trip in trips:
		if trip.get("status") == TripState.AWAITING_DOCK.value:
			summary["awaiting_dock"] += 1
		if trip.get("status") == TripState.UNLOADING.value:
			summary["unloading"] += 1
		reconciliation = trip.get("_reconciliation")
		if reconciliation and reconciliation.get("discrepancyFlag"):
			summary["discrepancies_found"] += 1
	return summary


def get_receiving_detail(trip_id: str) -> dict | None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	reconciliation = get_trip_reconciliation(trip_id)
	allowed_actions = _get_receiving_actions(trip)
	return {
		"trip": trip,
		"reconciliation": reconciliation,
		"allowed_actions": allowed_actions,
	}


def get_trip_reconciliation(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	return db.trip_reconciliations.find_one({"tripId": trip_oid})


def transition_trip_receiving(trip_id: str, target_status: str, user_id=None) -> None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	if trip.get("status") == TripState.CANCELLED.value:
		raise ValidationError("Cancelled trips cannot be processed in Hub Operations.")

	dispatch_svc.transition_trip_status(trip_id, target_status=target_status, user_id=user_id)

	log_audit(
		action="trip.receiving_transition",
		entity_type="Trip",
		entity_id=trip_id,
		user_id=user_id,
		details={
			"tripCode": trip.get("tripCode"),
			"toStatus": target_status,
		},
	)


def upsert_trip_reconciliation(trip_id: str, data: dict, user_id=None) -> str:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	if trip.get("status") == TripState.CANCELLED.value:
		raise ValidationError("Cancelled trips cannot be reconciled.")

	reconciliation_status = (data.get("reconciliationStatus") or "").strip().upper()
	valid_statuses = {value.value for value in ReconciliationStatus}
	if reconciliation_status not in valid_statuses:
		raise ValidationError("Invalid reconciliationStatus.")

	expected_load_units = _coalesce_expected_int(data.get("expectedLoadUnits"), trip.get("plannedLoadUnits"))
	expected_parcel_count = _coalesce_expected_int(data.get("expectedParcelCount"), trip.get("plannedParcelCount"))
	actual_load_units = _parse_optional_int(data.get("actualLoadUnits"), "actualLoadUnits")
	actual_parcel_count = _parse_optional_int(data.get("actualParcelCount"), "actualParcelCount")

	discrepancy_flag = _compute_discrepancy(
		expected_load_units=expected_load_units,
		actual_load_units=actual_load_units,
		expected_parcel_count=expected_parcel_count,
		actual_parcel_count=actual_parcel_count,
	)
	discrepancy_type = (data.get("discrepancyType") or "").strip().upper() or None
	if discrepancy_type:
		valid_types = {value.value for value in ReconciliationDiscrepancyType}
		if discrepancy_type not in valid_types:
			raise ValidationError("Invalid discrepancyType.")
	if discrepancy_flag and not discrepancy_type:
		raise ValidationError("discrepancyType is required when a discrepancy is present.")

	if discrepancy_flag and reconciliation_status == ReconciliationStatus.RECONCILED.value:
		reconciliation_status = ReconciliationStatus.DISCREPANCY_FOUND.value

	now = utcnow()
	doc = {
		"tripId": trip["_id"],
		"reconciliationStatus": reconciliation_status,
		"expectedLoadUnits": expected_load_units,
		"actualLoadUnits": actual_load_units,
		"expectedParcelCount": expected_parcel_count,
		"actualParcelCount": actual_parcel_count,
		"discrepancyFlag": discrepancy_flag,
		"discrepancyType": discrepancy_type,
		"notes": (data.get("notes") or "").strip() or None,
		"updatedAt": now,
	}

	db = get_db()
	_ensure_indexes(db)
	existing = get_trip_reconciliation(trip_id)
	if existing is None:
		doc["createdAt"] = now
		result = db.trip_reconciliations.insert_one(doc)
		reconciliation_id = str(result.inserted_id)
		action = "trip_reconciliation.created"
	else:
		db.trip_reconciliations.update_one({"_id": existing["_id"]}, {"$set": doc})
		reconciliation_id = str(existing["_id"])
		action = "trip_reconciliation.updated"

	updates = {
		"actualLoadUnits": actual_load_units,
		"actualParcelCount": actual_parcel_count,
		"updatedAt": now,
	}
	db.trips.update_one({"_id": trip["_id"]}, {"$set": updates})

	log_audit(
		action=action,
		entity_type="TripReconciliation",
		entity_id=reconciliation_id,
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"reconciliationStatus": reconciliation_status,
			"discrepancyFlag": discrepancy_flag,
			"discrepancyType": discrepancy_type,
		},
	)
	return reconciliation_id


def _attach_reconciliations(trips: list) -> None:
	if not trips:
		return
	db = get_db()
	_ensure_indexes(db)
	trip_ids = [trip.get("_id") for trip in trips if trip.get("_id")]
	reconciliations = {
		reconciliation["tripId"]: reconciliation
		for reconciliation in db.trip_reconciliations.find({"tripId": {"$in": trip_ids}})
	}
	for trip in trips:
		trip["_reconciliation"] = reconciliations.get(trip.get("_id"))


def _get_receiving_actions(trip: dict) -> list[str]:
	status = trip.get("status")
	actions = []
	if status == TripState.IN_TRANSIT.value:
		actions.append(TripState.ARRIVED.value)
	if status == TripState.ARRIVED.value:
		actions.append(TripState.AWAITING_DOCK.value)
		actions.append(TripState.UNLOADING.value)
	if status == TripState.AWAITING_DOCK.value:
		actions.append(TripState.UNLOADING.value)
	if status == TripState.UNLOADING.value:
		actions.append(TripState.COMPLETED.value)
	return actions


def _coalesce_expected_int(form_value, fallback_value):
	parsed = _parse_optional_int(form_value, "expected value")
	if parsed is not None:
		return parsed
	if fallback_value is None:
		return None
	return int(fallback_value)


def _parse_optional_int(value, field_name: str):
	if value in (None, ""):
		return None
	try:
		parsed = int(value)
	except (TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a whole number.")
	if parsed < 0:
		raise ValidationError(f"{field_name} cannot be negative.")
	return parsed


def _compute_discrepancy(expected_load_units, actual_load_units, expected_parcel_count, actual_parcel_count) -> bool:
	return (
		expected_load_units is not None
		and actual_load_units is not None
		and expected_load_units != actual_load_units
	) or (
		expected_parcel_count is not None
		and actual_parcel_count is not None
		and expected_parcel_count != actual_parcel_count
	)


def _ensure_indexes(db):
	models.ensure_indexes(db)

"""Service layer for Hub Operations receiving and reconciliation flows."""

from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.enums import (
	ChuteAssignmentDestinationType,
	ChuteAssignmentStatus,
	ChuteStatus,
	ExceptionCaseType,
	GateAssignmentStatus,
	GateAssignmentType,
	GateStatus,
	GateType,
	HandlingEventResultStatus,
	HandlingEventType,
	LiveExecutionStatus,
	LoadSessionStatus,
	LoadCompletenessStatus,
	LoadUnitStatus,
	ManifestClosureStatus,
	OverflowBinStatus,
	OverflowBinType,
	ReconciliationDiscrepancyType,
	ReconciliationStatus,
	ServiceStrategy,
	SortPlanStatus,
	TripReadinessStatus,
	TripState,
	UnloadSessionStatus,
)
from app.common.utils import utcnow
from app.common.validators import ValidationError
from app.dispatch import services as dispatch_svc
from app.exceptions import services as exc_svc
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

OUTBOUND_BOARD_STATUSES = {
	TripState.PLANNED.value,
	TripState.ASSIGNED.value,
	TripState.LOADING.value,
	TripState.LOADED.value,
	TripState.READY_TO_DISPATCH.value,
	TripState.DISPATCHED.value,
}

ASSIGNMENT_ACTIVE_STATUSES = {
	GateAssignmentStatus.PLANNED.value,
	GateAssignmentStatus.ACTIVE.value,
}

CHUTE_ASSIGNMENT_ACTIVE_STATUSES = {
	ChuteAssignmentStatus.PLANNED.value,
	ChuteAssignmentStatus.ACTIVE.value,
}

EXECUTION_CHECK_ITEM_DEFS = [
	("VEHICLE_ASSIGNED", "Vehicle Assigned"),
	("DRIVER_ASSIGNED", "Driver Assigned"),
	("GATE_ASSIGNED", "Gate Assigned"),
	("LOAD_COMPLETED", "Load Completed"),
	("MANIFEST_CLOSED", "Manifest Closed"),
	("SEAL_APPLIED", "Seal Applied"),
	("DOCUMENTS_READY", "Documents Ready"),
]

EXECUTION_CHECK_IMMUTABLE_STATUSES = {
	TripState.CANCELLED.value,
	TripState.COMPLETED.value,
	TripState.DISPATCHED.value,
	TripState.IN_TRANSIT.value,
	TripState.ARRIVED.value,
	TripState.AWAITING_DOCK.value,
	TripState.UNLOADING.value,
}

EXCEPTION_OVERFLOW_ACTIONS = [
	"SEND_TO_EXCEPTION",
	"SEND_TO_OVERFLOW",
]

EXCEPTION_OVERFLOW_REASONS = [
	"UNKNOWN_BARCODE",
	"WRONG_TRIP",
	"WRONG_DESTINATION",
	"DAMAGED",
	"MISSING_LABEL",
	"DUPLICATE_SCAN",
	"OVERFLOW_CAPACITY",
	"SORTER_REJECT",
	"MANUAL_HANDLING_REQUIRED",
	"OTHER",
]


def list_handling_events(
	event_type: str | None = None,
	result_status: str | None = None,
	facility_id: str | None = None,
	trip_id: str | None = None,
	load_unit_id: str | None = None,
	date_from: str | None = None,
	date_to: str | None = None,
	sort_by: str = "eventAt",
	sort_dir: str = "desc",
	limit: int | None = None,
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {}

	if event_type:
		query["eventType"] = event_type
	if result_status:
		query["resultStatus"] = result_status
	if facility_id:
		try:
			query["facilityId"] = ObjectId(facility_id)
		except (InvalidId, TypeError):
			return []
	if trip_id:
		try:
			query["tripId"] = ObjectId(trip_id)
		except (InvalidId, TypeError):
			return []
	if load_unit_id:
		try:
			query["loadUnitId"] = ObjectId(load_unit_id)
		except (InvalidId, TypeError):
			return []

	event_at_query = {}
	if date_from:
		start = _parse_date_boundary(date_from, is_end=False)
		if start is None:
			return []
		event_at_query["$gte"] = start
	if date_to:
		end = _parse_date_boundary(date_to, is_end=True)
		if end is None:
			return []
		event_at_query["$lte"] = end
	if event_at_query:
		query["eventAt"] = event_at_query

	sort_whitelist = {
		"eventAt": "eventAt",
		"createdAt": "createdAt",
		"eventType": "eventType",
	}
	sort_field = sort_whitelist.get(sort_by, "eventAt")
	direction = 1 if str(sort_dir).lower() != "desc" else -1

	cursor = db.handling_events.find(query).sort(sort_field, direction)
	if limit and limit > 0:
		cursor = cursor.limit(limit)
	events = list(cursor)
	_attach_handling_event_refs(events)
	return events


def get_handling_event_summary() -> dict:
	db = get_db()
	_ensure_indexes(db)
	now = utcnow()
	start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)

	total_events = db.handling_events.count_documents({})
	today_events = db.handling_events.count_documents({"eventAt": {"$gte": start_of_day}})
	warnings = db.handling_events.count_documents({"resultStatus": HandlingEventResultStatus.WARNING.value})
	failed = db.handling_events.count_documents({"resultStatus": HandlingEventResultStatus.FAILED.value})
	return {
		"total": total_events,
		"today": today_events,
		"warnings": warnings,
		"failed": failed,
	}


def get_handling_event(event_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		event_oid = ObjectId(event_id)
	except (InvalidId, TypeError):
		return None
	event = db.handling_events.find_one({"_id": event_oid})
	if event:
		_attach_handling_event_refs([event])
	return event


def get_handling_event_by_code(event_code: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	return db.handling_events.find_one({"eventCode": (event_code or "").strip().upper()})


def create_handling_event(data: dict, user_id=None) -> str:
	validated = _validate_and_normalize_handling_event_data(data)
	if get_handling_event_by_code(validated["eventCode"]):
		raise ValidationError(f"Handling event code '{validated['eventCode']}' is already in use.")

	now = utcnow()
	doc = {
		"eventCode": validated["eventCode"],
		"eventType": validated["eventType"],
		"facilityId": validated["facilityId"],
		"tripId": validated["tripId"],
		"loadUnitId": validated["loadUnitId"],
		"gateId": validated["gateId"],
		"chuteId": validated["chuteId"],
		"operatorName": validated["operatorName"],
		"operatorCode": validated["operatorCode"],
		"deviceCode": validated["deviceCode"],
		"scannedCode": validated["scannedCode"],
		"eventAt": validated["eventAt"],
		"resultStatus": validated["resultStatus"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}

	db = get_db()
	_ensure_indexes(db)
	result = db.handling_events.insert_one(doc)
	event_id = str(result.inserted_id)

	log_audit(
		action="handling_event.created",
		entity_type="HandlingEvent",
		entity_id=event_id,
		user_id=user_id,
		details={
			"eventCode": validated["eventCode"],
			"eventType": validated["eventType"],
			"resultStatus": validated["resultStatus"],
			"facilityId": str(validated["facilityId"]) if validated["facilityId"] else None,
			"tripId": str(validated["tripId"]) if validated["tripId"] else None,
			"loadUnitId": str(validated["loadUnitId"]) if validated["loadUnitId"] else None,
			"gateId": str(validated["gateId"]) if validated["gateId"] else None,
			"chuteId": str(validated["chuteId"]) if validated["chuteId"] else None,
		},
	)
	return event_id


def list_handling_events_for_trip(trip_id: str, limit: int = 20) -> list:
	return list_handling_events(trip_id=trip_id, sort_by="eventAt", sort_dir="desc", limit=limit)


def list_handling_events_for_load_unit(load_unit_id: str, limit: int = 20) -> list:
	return list_handling_events(load_unit_id=load_unit_id, sort_by="eventAt", sort_dir="desc", limit=limit)


def get_inbound_gate_assignment_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	assignment = db.gate_assignments.find_one(
		{
			"tripId": trip_oid,
			"assignmentType": GateAssignmentType.INBOUND.value,
			"status": {"$in": list(ASSIGNMENT_ACTIVE_STATUSES)},
		},
		sort=[("plannedStartAt", 1), ("createdAt", -1)],
	)
	if assignment:
		_attach_assignments([assignment])
	return assignment


def get_active_unload_session_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	session = db.unload_sessions.find_one(
		{"tripId": trip_oid, "status": UnloadSessionStatus.ACTIVE.value},
		sort=[("startedAt", -1), ("createdAt", -1)],
	)
	if session:
		_attach_unload_session_refs([session])
	return session


def get_latest_unload_session_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	session = db.unload_sessions.find_one(
		{"tripId": trip_oid},
		sort=[("startedAt", -1), ("createdAt", -1)],
	)
	if session:
		_attach_unload_session_refs([session])
	return session


def get_unload_scan_context(trip_id: str) -> dict | None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	reconciliation = get_trip_reconciliation(trip_id)
	active_session = get_active_unload_session_for_trip(trip_id)
	latest_session = active_session or get_latest_unload_session_for_trip(trip_id)
	gate_assignment = get_inbound_gate_assignment_for_trip(trip_id)
	progress = _build_unload_progress(trip, related_load_units, reconciliation, latest_session)
	recent_events = list_unload_recent_events_for_trip(trip_id, limit=12)
	operational_summary = get_trip_operational_summary(
		trip_id,
		trip=trip,
		related_load_units=related_load_units,
		reconciliation=reconciliation,
	)
	return {
		"trip": trip,
		"gate_assignment": gate_assignment,
		"active_session": active_session,
		"latest_session": latest_session,
		"progress": progress,
		"reconciliation": reconciliation,
		"recent_events": recent_events,
		"expected_load_units": related_load_units,
		"operational_summary": operational_summary,
	}


def start_unload_session(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	if trip.get("status") not in {
		TripState.ARRIVED.value,
		TripState.AWAITING_DOCK.value,
		TripState.UNLOADING.value,
	}:
		raise ValidationError("Unload can start only when the trip is ARRIVED, AWAITING_DOCK, or already UNLOADING.")
	if get_active_unload_session_for_trip(trip_id):
		raise ValidationError("An active unload session already exists for this trip.")

	reconciliation = get_trip_reconciliation(trip_id)
	gate_assignment = get_inbound_gate_assignment_for_trip(trip_id)
	gate_id = _resolve_unload_gate_id(trip, data.get("gateId"), gate_assignment)
	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	expected_count = _resolve_expected_unload_count(trip, related_load_units, reconciliation)
	started_by = _build_started_by(data)
	if trip.get("status") == TripState.ARRIVED.value:
		transition_trip_receiving(trip_id, TripState.AWAITING_DOCK.value, user_id=user_id)
		trip = dispatch_svc.get_trip(trip_id)
	if trip.get("status") == TripState.AWAITING_DOCK.value:
		transition_trip_receiving(trip_id, TripState.UNLOADING.value, user_id=user_id)
		trip = dispatch_svc.get_trip(trip_id)
	now = utcnow()
	db = get_db()
	_ensure_indexes(db)
	doc = {
		"tripId": trip["_id"],
		"facilityId": trip.get("destinationFacilityId"),
		"gateId": gate_id,
		"startedBy": started_by,
		"startedAt": now,
		"endedAt": None,
		"status": UnloadSessionStatus.ACTIVE.value,
		"expectedLoadUnitCount": expected_count,
		"scannedLoadUnitCount": 0,
		"notes": (data.get("sessionNotes") or "").strip() or None,
		"createdAt": now,
		"updatedAt": now,
	}
	result = db.unload_sessions.insert_one(doc)
	session_id = str(result.inserted_id)

	log_audit(
		action="unload_session.created",
		entity_type="UnloadSession",
		entity_id=session_id,
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"facilityId": str(trip.get("destinationFacilityId") or "") or None,
			"gateId": str(gate_id) if gate_id else None,
			"startedBy": started_by,
			"expectedLoadUnitCount": expected_count,
		},
	)

	_record_unload_handling_event(
		trip=trip,
		load_unit=None,
		gate_id=gate_id,
		operator_data=data,
		event_type=HandlingEventType.UNLOAD_STARTED.value,
		result_status=HandlingEventResultStatus.SUCCESS.value,
		notes=(data.get("sessionNotes") or "").strip() or "Unload session started.",
		user_id=user_id,
	)

	return {
		"level": HandlingEventResultStatus.SUCCESS.value,
		"headline": "Unload started",
		"message": f"Unload session is now active for trip {trip.get('tripCode')}.",
		"scannedCode": None,
		"loadUnit": None,
	}


def process_unload_scan(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	active_session = get_active_unload_session_for_trip(trip_id)
	if active_session is None:
		raise ValidationError("Start unload before scanning load units.")

	scanned_code = (data.get("scanCode") or "").strip().upper()
	if not scanned_code:
		raise ValidationError("Scan code is required.")

	if scanned_code == (trip.get("tripCode") or "").strip().upper():
		_record_unload_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Trip code scanned on unload page. Scan a load unit barcode or group barcode.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Trip confirmed",
			"message": "Trip code was scanned. Continue with load unit or group barcode scans.",
			"scannedCode": scanned_code,
			"loadUnit": None,
		}

	load_unit, match_mode = _resolve_unload_scan_load_unit(scanned_code)
	if load_unit is None:
		_record_unload_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes="Unknown unload scan code.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Unknown code",
			"message": "Scanned code did not match any known load unit or group barcode.",
			"scannedCode": scanned_code,
			"loadUnit": None,
		}

	load_unit_detail = dispatch_svc.get_load_unit(str(load_unit["_id"])) or load_unit
	linked_trip_id = load_unit.get("tripId")
	if linked_trip_id and linked_trip_id != trip.get("_id"):
		linked_trip = dispatch_svc.get_trip(str(linked_trip_id))
		linked_trip_code = linked_trip.get("tripCode") if linked_trip else "another trip"
		_record_unload_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes=f"Load unit belongs to {linked_trip_code}, not {trip.get('tripCode')}.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Wrong trip",
			"message": f"{load_unit.get('loadUnitCode')} belongs to {linked_trip_code} and was not accepted.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if not linked_trip_id:
		_record_unload_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes="Load unit is not assigned to the selected trip.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Trip mismatch",
			"message": f"{load_unit.get('loadUnitCode')} is not linked to this trip.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if _has_accepted_unload_scan_in_session(active_session, load_unit["_id"]):
		_record_unload_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Duplicate unload scan in active session.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Duplicate scan",
			"message": f"{load_unit.get('loadUnitCode')} was already accepted in this unload session.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if _has_previous_unload_event_for_trip(trip, load_unit["_id"]):
		_record_unload_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Load unit already unloaded previously for this trip.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Already unloaded",
			"message": f"{load_unit.get('loadUnitCode')} already has an unload event for this trip.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	flagged_statuses = {
		LoadUnitStatus.DAMAGED.value,
		LoadUnitStatus.EXCEPTION_HOLD.value,
		LoadUnitStatus.MISSING.value,
	}
	accepted_result = HandlingEventResultStatus.SUCCESS.value
	accepted_note = f"Accepted unload scan via {match_mode}."
	if load_unit.get("currentStatus") in flagged_statuses:
		accepted_result = HandlingEventResultStatus.WARNING.value
		accepted_note = f"Accepted unload scan via {match_mode}. Current status {load_unit.get('currentStatus')} requires follow-up."

	_update_load_unit_for_unload_acceptance(trip, load_unit, accepted_result)
	_record_unload_handling_event(
		trip=trip,
		load_unit=load_unit,
		gate_id=active_session.get("gateId"),
		operator_data=data,
		event_type=HandlingEventType.LOAD_UNIT_UNLOADED.value,
		result_status=accepted_result,
		scanned_code=scanned_code,
		notes=accepted_note,
		user_id=user_id,
	)
	scanned_count = _refresh_unload_session_scan_count(active_session)
	_update_trip_actual_unload_count(trip, scanned_count)

	message = f"{load_unit.get('loadUnitCode')} accepted for unload."
	if accepted_result == HandlingEventResultStatus.WARNING.value:
		message = f"{load_unit.get('loadUnitCode')} accepted with warning: current status is {load_unit.get('currentStatus')}."
	return {
		"level": accepted_result,
		"headline": "Load unit accepted" if accepted_result == HandlingEventResultStatus.SUCCESS.value else "Accepted with warning",
		"message": message,
		"scannedCode": scanned_code,
		"loadUnit": dispatch_svc.get_load_unit(str(load_unit["_id"])) or load_unit_detail,
	}


def complete_unload_session(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	active_session = get_active_unload_session_for_trip(trip_id)
	if active_session is None:
		raise ValidationError("There is no active unload session to complete.")

	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	reconciliation = get_trip_reconciliation(trip_id)
	scanned_count = _refresh_unload_session_scan_count(active_session)
	progress = _build_unload_progress(trip, related_load_units, reconciliation, active_session, scanned_count=scanned_count)
	if progress.get("has_discrepancy") and not _parse_bool(data.get("confirmCompletion")):
		raise ValidationError(
			f"Unload discrepancy detected: expected {progress.get('expected_count') if progress.get('expected_count') is not None else 'unknown'} and scanned {scanned_count}. Confirm completion to continue."
		)
	now = utcnow()
	status_result = HandlingEventResultStatus.SUCCESS.value
	completion_note = (data.get("sessionNotes") or "").strip() or "Unload session completed."
	if progress.get("has_discrepancy"):
		status_result = HandlingEventResultStatus.WARNING.value
		completion_note = f"{completion_note} Count discrepancy remains open. Operator confirmed completion."

	db = get_db()
	_ensure_indexes(db)
	db.unload_sessions.update_one(
		{"_id": active_session["_id"]},
		{"$set": {
			"endedAt": now,
			"status": UnloadSessionStatus.COMPLETED.value,
			"scannedLoadUnitCount": scanned_count,
			"notes": (data.get("sessionNotes") or "").strip() or active_session.get("notes"),
			"updatedAt": now,
		}},
	)

	log_audit(
		action="unload_session.completed",
		entity_type="UnloadSession",
		entity_id=str(active_session["_id"]),
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"scannedLoadUnitCount": scanned_count,
			"expectedLoadUnitCount": progress.get("expected_count"),
			"status": UnloadSessionStatus.COMPLETED.value,
		},
	)

	_update_trip_actual_unload_count(trip, scanned_count)
	_sync_reconciliation_from_unload_progress(trip, progress, user_id=user_id)

	if trip.get("status") == TripState.UNLOADING.value:
		transition_trip_receiving(trip_id, TripState.COMPLETED.value, user_id=user_id)

	_record_unload_handling_event(
		trip=trip,
		load_unit=None,
		gate_id=active_session.get("gateId"),
		operator_data=data,
		event_type=HandlingEventType.UNLOAD_COMPLETED.value,
		result_status=status_result,
		notes=completion_note,
		user_id=user_id,
	)

	return {
		"level": status_result,
		"headline": "Unload completed",
		"message": f"Unload completed with {scanned_count} unique accepted scans (expected {progress.get('expected_count') if progress.get('expected_count') is not None else 'unknown'}).",
		"scannedCode": None,
		"loadUnit": None,
	}


def create_unload_exception_case(trip_id: str, data: dict, user_id=None) -> str:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	summary = (data.get("summary") or "").strip()
	if not summary:
		raise ValidationError("Summary is required to flag a problem.")
	details = (data.get("details") or "").strip()
	scanned_code = (data.get("scannedCode") or "").strip().upper() or None
	load_unit_id = (data.get("loadUnitId") or "").strip() or None
	case_id = exc_svc.create_exception_case(
		{
			"caseCode": _generate_exception_case_code(),
			"caseType": ExceptionCaseType.DISCREPANCY.value,
			"facilityId": str(trip.get("destinationFacilityId") or ""),
			"tripId": trip_id,
			"loadUnitId": load_unit_id,
			"detectedAt": utcnow().strftime("%Y-%m-%dT%H:%M"),
			"status": "OPEN",
			"detectedByType": "USER",
			"severity": "MEDIUM",
			"summary": summary,
			"details": details or (f"Unload scan issue on {trip.get('tripCode')}" + (f" for {scanned_code}" if scanned_code else "")),
			"rootCauseCode": (data.get("rootCauseCode") or "").strip() or ReconciliationDiscrepancyType.OTHER.value,
		},
		user_id=user_id,
	)
	load_unit = dispatch_svc.get_load_unit(load_unit_id) if load_unit_id else None
	active_session = get_active_unload_session_for_trip(trip_id)
	_record_unload_handling_event(
		trip=trip,
		load_unit=load_unit,
		gate_id=active_session.get("gateId") if active_session else None,
		operator_data=data,
		event_type=HandlingEventType.SENT_TO_EXCEPTION.value,
		result_status=HandlingEventResultStatus.WARNING.value,
		scanned_code=scanned_code,
		notes=summary,
		user_id=user_id,
	)
	return case_id


def get_active_load_session_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	session = db.load_sessions.find_one(
		{"tripId": trip_oid, "status": LoadSessionStatus.ACTIVE.value},
		sort=[("startedAt", -1), ("createdAt", -1)],
	)
	if session:
		_attach_load_session_refs([session])
	return session


def get_latest_load_session_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	session = db.load_sessions.find_one(
		{"tripId": trip_oid},
		sort=[("startedAt", -1), ("createdAt", -1)],
	)
	if session:
		_attach_load_session_refs([session])
	return session


def get_load_scan_context(trip_id: str) -> dict | None:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	execution_check = get_trip_execution_check(trip_id, build_default=True)
	active_session = get_active_load_session_for_trip(trip_id)
	latest_session = active_session or get_latest_load_session_for_trip(trip_id)
	gate_assignment = get_outbound_gate_assignment_for_trip(trip_id)
	progress = _build_load_progress(trip, related_load_units, execution_check, latest_session)
	recent_events = list_load_recent_events_for_trip(trip_id, limit=12)
	operational_summary = get_trip_operational_summary(
		trip_id,
		trip=trip,
		related_load_units=related_load_units,
		execution_check=execution_check,
	)
	return {
		"trip": trip,
		"gate_assignment": gate_assignment,
		"execution_check": execution_check,
		"active_session": active_session,
		"latest_session": latest_session,
		"progress": progress,
		"recent_events": recent_events,
		"expected_load_units": related_load_units,
		"operational_summary": operational_summary,
	}


def start_load_session(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	if trip.get("status") not in {
		TripState.PLANNED.value,
		TripState.ASSIGNED.value,
		TripState.LOADING.value,
	}:
		raise ValidationError("Load can start only when trip is PLANNED, ASSIGNED, or LOADING.")
	if get_active_load_session_for_trip(trip_id):
		raise ValidationError("An active load session already exists for this trip.")

	gate_assignment = get_outbound_gate_assignment_for_trip(trip_id)
	gate_id = _resolve_load_gate_id(trip, data.get("gateId"), gate_assignment)
	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	expected_count = _resolve_expected_load_count(trip, related_load_units)
	started_by = _build_started_by(data)
	if trip.get("status") == TripState.PLANNED.value:
		dispatch_svc.transition_trip_status(trip_id, TripState.ASSIGNED.value, user_id=user_id)
		trip = dispatch_svc.get_trip(trip_id)
	if trip.get("status") == TripState.ASSIGNED.value:
		dispatch_svc.transition_trip_status(trip_id, TripState.LOADING.value, user_id=user_id)
		trip = dispatch_svc.get_trip(trip_id)
	now = utcnow()
	db = get_db()
	_ensure_indexes(db)
	doc = {
		"tripId": trip["_id"],
		"facilityId": trip.get("originFacilityId"),
		"gateId": gate_id,
		"startedBy": started_by,
		"startedAt": now,
		"endedAt": None,
		"status": LoadSessionStatus.ACTIVE.value,
		"expectedLoadUnitCount": expected_count,
		"scannedLoadUnitCount": 0,
		"notes": (data.get("sessionNotes") or "").strip() or None,
		"createdAt": now,
		"updatedAt": now,
	}
	result = db.load_sessions.insert_one(doc)
	session_id = str(result.inserted_id)

	log_audit(
		action="load_session.created",
		entity_type="LoadSession",
		entity_id=session_id,
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"facilityId": str(trip.get("originFacilityId") or "") or None,
			"gateId": str(gate_id) if gate_id else None,
			"startedBy": started_by,
			"expectedLoadUnitCount": expected_count,
		},
	)

	_record_load_handling_event(
		trip=trip,
		load_unit=None,
		gate_id=gate_id,
		operator_data=data,
		event_type=HandlingEventType.LOAD_STARTED.value,
		result_status=HandlingEventResultStatus.SUCCESS.value,
		notes=(data.get("sessionNotes") or "").strip() or "Load session started.",
		user_id=user_id,
	)

	return {
		"level": HandlingEventResultStatus.SUCCESS.value,
		"headline": "Load started",
		"message": f"Load session is now active for trip {trip.get('tripCode')}.",
		"scannedCode": None,
		"loadUnit": None,
	}


def process_load_scan(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	active_session = get_active_load_session_for_trip(trip_id)
	if active_session is None:
		raise ValidationError("Start load before scanning load units.")

	scanned_code = (data.get("scanCode") or "").strip().upper()
	if not scanned_code:
		raise ValidationError("Scan code is required.")

	if scanned_code == (trip.get("tripCode") or "").strip().upper():
		_record_load_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Trip code scanned on load page. Scan a load unit barcode or group barcode.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Trip confirmed",
			"message": "Trip code was scanned. Continue with load unit or group barcode scans.",
			"scannedCode": scanned_code,
			"loadUnit": None,
		}

	load_unit, match_mode = _resolve_load_scan_load_unit(scanned_code)
	if load_unit is None:
		_record_load_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes="Unknown load scan code.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Unknown code",
			"message": "Scanned code did not match any known load unit or group barcode.",
			"scannedCode": scanned_code,
			"loadUnit": None,
		}

	load_unit_detail = dispatch_svc.get_load_unit(str(load_unit["_id"])) or load_unit
	linked_trip_id = load_unit.get("tripId")
	if linked_trip_id and linked_trip_id != trip.get("_id"):
		linked_trip = dispatch_svc.get_trip(str(linked_trip_id))
		linked_trip_code = linked_trip.get("tripCode") if linked_trip else "another trip"
		_record_load_handling_event(
			trip=trip,
			load_unit=None,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes=f"Load unit belongs to {linked_trip_code}, not {trip.get('tripCode')}.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Wrong trip",
			"message": f"{load_unit.get('loadUnitCode')} belongs to {linked_trip_code} and was not accepted.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if load_unit.get("destinationFacilityId") and trip.get("destinationFacilityId") and load_unit.get("destinationFacilityId") != trip.get("destinationFacilityId"):
		_record_load_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes="Load unit destination does not match trip destination.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Destination mismatch",
			"message": f"{load_unit.get('loadUnitCode')} destination does not match this trip.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if linked_trip_id is None and load_unit.get("currentFacilityId") and trip.get("originFacilityId") and load_unit.get("currentFacilityId") != trip.get("originFacilityId"):
		_record_load_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.FAILED.value,
			scanned_code=scanned_code,
			notes="Load unit is not currently at trip origin facility.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Facility mismatch",
			"message": f"{load_unit.get('loadUnitCode')} is not at the trip origin facility.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if _has_accepted_load_scan_in_session(active_session, load_unit["_id"]):
		_record_load_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Duplicate load scan in active session.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Duplicate scan",
			"message": f"{load_unit.get('loadUnitCode')} was already accepted in this load session.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	if _has_previous_load_event_for_trip(trip, load_unit["_id"]):
		_record_load_handling_event(
			trip=trip,
			load_unit=load_unit,
			gate_id=active_session.get("gateId"),
			operator_data=data,
			event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
			result_status=HandlingEventResultStatus.WARNING.value,
			scanned_code=scanned_code,
			notes="Load unit already loaded previously for this trip.",
			user_id=user_id,
		)
		return {
			"level": HandlingEventResultStatus.WARNING.value,
			"headline": "Already loaded",
			"message": f"{load_unit.get('loadUnitCode')} already has a load event for this trip.",
			"scannedCode": scanned_code,
			"loadUnit": load_unit_detail,
		}

	flagged_statuses = {
		LoadUnitStatus.DAMAGED.value,
		LoadUnitStatus.EXCEPTION_HOLD.value,
		LoadUnitStatus.MISSING.value,
	}
	accepted_result = HandlingEventResultStatus.SUCCESS.value
	accepted_note = f"Accepted load scan via {match_mode}."
	if load_unit.get("currentStatus") in flagged_statuses:
		accepted_result = HandlingEventResultStatus.WARNING.value
		accepted_note = f"Accepted load scan via {match_mode}. Current status {load_unit.get('currentStatus')} requires follow-up."

	_update_load_unit_for_load_acceptance(trip, load_unit, accepted_result)
	_record_load_handling_event(
		trip=trip,
		load_unit=load_unit,
		gate_id=active_session.get("gateId"),
		operator_data=data,
		event_type=HandlingEventType.LOAD_UNIT_LOADED.value,
		result_status=accepted_result,
		scanned_code=scanned_code,
		notes=accepted_note,
		user_id=user_id,
	)
	scanned_count = _refresh_load_session_scan_count(active_session)
	_update_trip_actual_unload_count(trip, scanned_count)

	message = f"{load_unit.get('loadUnitCode')} accepted for load."
	if accepted_result == HandlingEventResultStatus.WARNING.value:
		message = f"{load_unit.get('loadUnitCode')} accepted with warning: current status is {load_unit.get('currentStatus')}."
	return {
		"level": accepted_result,
		"headline": "Load unit accepted" if accepted_result == HandlingEventResultStatus.SUCCESS.value else "Accepted with warning",
		"message": message,
		"scannedCode": scanned_code,
		"loadUnit": dispatch_svc.get_load_unit(str(load_unit["_id"])) or load_unit_detail,
	}


def complete_load_session(trip_id: str, data: dict, user_id=None) -> dict:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	active_session = get_active_load_session_for_trip(trip_id)
	if active_session is None:
		raise ValidationError("There is no active load session to complete.")

	related_load_units = dispatch_svc.list_load_units_for_trip(trip_id)
	execution_check = get_trip_execution_check(trip_id, build_default=True)
	scanned_count = _refresh_load_session_scan_count(active_session)
	progress = _build_load_progress(trip, related_load_units, execution_check, active_session, scanned_count=scanned_count)
	if progress.get("has_discrepancy") and not _parse_bool(data.get("confirmCompletion")):
		raise ValidationError(
			f"Load discrepancy detected: expected {progress.get('expected_count') if progress.get('expected_count') is not None else 'unknown'} and scanned {scanned_count}. Confirm completion to continue."
		)
	now = utcnow()
	status_result = HandlingEventResultStatus.SUCCESS.value
	completion_note = (data.get("sessionNotes") or "").strip() or "Load session completed."
	if progress.get("has_discrepancy"):
		status_result = HandlingEventResultStatus.WARNING.value
		completion_note = f"{completion_note} Count discrepancy remains open. Operator confirmed completion."

	db = get_db()
	_ensure_indexes(db)
	db.load_sessions.update_one(
		{"_id": active_session["_id"]},
		{"$set": {
			"endedAt": now,
			"status": LoadSessionStatus.COMPLETED.value,
			"scannedLoadUnitCount": scanned_count,
			"notes": (data.get("sessionNotes") or "").strip() or active_session.get("notes"),
			"updatedAt": now,
		}},
	)

	log_audit(
		action="load_session.completed",
		entity_type="LoadSession",
		entity_id=str(active_session["_id"]),
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"scannedLoadUnitCount": scanned_count,
			"expectedLoadUnitCount": progress.get("expected_count"),
			"status": LoadSessionStatus.COMPLETED.value,
		},
	)

	_update_trip_actual_unload_count(trip, scanned_count)
	_sync_execution_check_from_load_progress(trip, progress, user_id=user_id)

	trip = dispatch_svc.get_trip(trip_id)
	if trip and trip.get("status") == TripState.LOADING.value:
		dispatch_svc.transition_trip_status(trip_id, TripState.LOADED.value, user_id=user_id)

	check_after = get_trip_execution_check(trip_id, build_default=True)
	trip_after = dispatch_svc.get_trip(trip_id)
	if (
		trip_after
		and check_after
		and trip_after.get("status") == TripState.LOADED.value
		and check_after.get("readinessStatus") == TripReadinessStatus.READY_FOR_DISPATCH.value
	):
		dispatch_svc.transition_trip_status(trip_id, TripState.READY_TO_DISPATCH.value, user_id=user_id)

	_record_load_handling_event(
		trip=trip_after or trip,
		load_unit=None,
		gate_id=active_session.get("gateId"),
		operator_data=data,
		event_type=HandlingEventType.LOAD_COMPLETED.value,
		result_status=status_result,
		notes=completion_note,
		user_id=user_id,
	)

	return {
		"level": status_result,
		"headline": "Load completed",
		"message": f"Load completed with {scanned_count} unique accepted scans (expected {progress.get('expected_count') if progress.get('expected_count') is not None else 'unknown'}).",
		"scannedCode": None,
		"loadUnit": None,
	}


def create_load_exception_case(trip_id: str, data: dict, user_id=None) -> str:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	summary = (data.get("summary") or "").strip()
	if not summary:
		raise ValidationError("Summary is required to flag a problem.")
	details = (data.get("details") or "").strip()
	scanned_code = (data.get("scannedCode") or "").strip().upper() or None
	load_unit_id = (data.get("loadUnitId") or "").strip() or None
	case_id = exc_svc.create_exception_case(
		{
			"caseCode": _generate_load_exception_case_code(),
			"caseType": ExceptionCaseType.DISCREPANCY.value,
			"facilityId": str(trip.get("originFacilityId") or ""),
			"tripId": trip_id,
			"loadUnitId": load_unit_id,
			"detectedAt": utcnow().strftime("%Y-%m-%dT%H:%M"),
			"status": "OPEN",
			"detectedByType": "USER",
			"severity": "MEDIUM",
			"summary": summary,
			"details": details or (f"Load scan issue on {trip.get('tripCode')}" + (f" for {scanned_code}" if scanned_code else "")),
			"rootCauseCode": (data.get("rootCauseCode") or "").strip() or ReconciliationDiscrepancyType.OTHER.value,
		},
		user_id=user_id,
	)
	load_unit = dispatch_svc.get_load_unit(load_unit_id) if load_unit_id else None
	active_session = get_active_load_session_for_trip(trip_id)
	_record_load_handling_event(
		trip=trip,
		load_unit=load_unit,
		gate_id=active_session.get("gateId") if active_session else None,
		operator_data=data,
		event_type=HandlingEventType.SENT_TO_EXCEPTION.value,
		result_status=HandlingEventResultStatus.WARNING.value,
		scanned_code=scanned_code,
		notes=summary,
		user_id=user_id,
	)
	return case_id


def get_exception_overflow_scan_context(trip_id: str | None = None, load_unit_id: str | None = None) -> dict:
	trip = dispatch_svc.get_trip(trip_id) if trip_id else None
	load_unit = dispatch_svc.get_load_unit(load_unit_id) if load_unit_id else None
	if load_unit and not trip and load_unit.get("tripId"):
		trip = dispatch_svc.get_trip(str(load_unit.get("tripId")))
	facility_id = _resolve_exception_overflow_facility_id(load_unit, trip)
	recent_events = list_exception_overflow_recent_events_for_trip(str(trip.get("_id"))) if trip else list_exception_overflow_recent_events(limit=20)
	return {
		"trip": trip,
		"prefill_load_unit": load_unit,
		"overflow_bins": list_overflow_bins(facility_id=facility_id, status=OverflowBinStatus.ACTIVE.value),
		"recent_events": recent_events,
		"summary": get_exception_overflow_summary(str(trip.get("_id")) if trip else None),
	}


def list_overflow_bins(
	facility_id: str | None = None,
	bin_type: str | None = None,
	status: str | None = None,
	show_inactive: bool = False,
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {}
	if facility_id:
		query["facilityId"] = _parse_optional_object_id(facility_id, "facilityId")
	if bin_type:
		bin_type_upper = str(bin_type).strip().upper()
		if bin_type_upper not in {value.value for value in OverflowBinType}:
			return []
		query["binType"] = bin_type_upper
	if status:
		status_upper = str(status).strip().upper()
		if status_upper not in {value.value for value in OverflowBinStatus}:
			return []
		query["status"] = status_upper
	elif not show_inactive:
		query["status"] = {"$ne": OverflowBinStatus.INACTIVE.value}
	bins = list(db.overflow_bins.find(query).sort([("binCode", 1)]))
	_attach_overflow_bin_refs(bins)
	return bins


def get_overflow_bin(bin_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		oid = ObjectId(bin_id)
	except (InvalidId, TypeError):
		return None
	b = db.overflow_bins.find_one({"_id": oid})
	if b:
		_attach_overflow_bin_refs([b])
	return b


def get_overflow_bin_by_code(bin_code: str, facility_id: str | None = None) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	query = {"binCode": (bin_code or "").strip().upper()}
	if facility_id:
		query["facilityId"] = _parse_optional_object_id(facility_id, "facilityId")
	b = db.overflow_bins.find_one(query)
	if b:
		_attach_overflow_bin_refs([b])
	return b


def create_overflow_bin(data: dict, user_id=None) -> str:
	validated = _validate_overflow_bin_data(data)
	db = get_db()
	_ensure_indexes(db)
	now = utcnow()
	doc = {
		"binCode": validated["binCode"],
		"facilityId": validated["facilityId"],
		"binType": validated["binType"],
		"status": validated["status"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}
	result = db.overflow_bins.insert_one(doc)
	bin_id = str(result.inserted_id)
	log_audit(
		action="overflow_bin.created",
		entity_type="OverflowBin",
		entity_id=bin_id,
		user_id=user_id,
		details={
			"binCode": validated["binCode"],
			"facilityId": str(validated["facilityId"]),
			"binType": validated["binType"],
			"status": validated["status"],
		},
	)
	return bin_id


def update_overflow_bin(bin_id: str, data: dict, user_id=None) -> None:
	existing = get_overflow_bin(bin_id)
	if existing is None:
		raise ValidationError("Overflow bin not found.")
	validated = _validate_overflow_bin_data(data, current_bin_id=bin_id)
	updates = {
		"binCode": validated["binCode"],
		"facilityId": validated["facilityId"],
		"binType": validated["binType"],
		"status": validated["status"],
		"notes": validated["notes"],
		"updatedAt": utcnow(),
	}
	db = get_db()
	_ensure_indexes(db)
	db.overflow_bins.update_one({"_id": existing["_id"]}, {"$set": updates})
	log_audit(
		action="overflow_bin.updated",
		entity_type="OverflowBin",
		entity_id=bin_id,
		user_id=user_id,
		details={
			"binCode": validated["binCode"],
			"facilityId": str(validated["facilityId"]),
			"binType": validated["binType"],
			"status": validated["status"],
		},
	)


def list_exception_overflow_recent_events(limit: int = 20) -> list:
	db = get_db()
	_ensure_indexes(db)
	events = list(
		db.handling_events.find(
			{
				"eventType": {
					"$in": [
						HandlingEventType.SENT_TO_EXCEPTION.value,
						HandlingEventType.SENT_TO_OVERFLOW.value,
					],
				},
			}
		)
		.sort("eventAt", -1)
		.limit(limit)
	)
	_attach_handling_event_refs(events)
	return events


def list_exception_overflow_recent_events_for_trip(trip_id: str, limit: int = 20) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return []
	events = list(
		db.handling_events.find(
			{
				"tripId": trip_oid,
				"eventType": {
					"$in": [
						HandlingEventType.SENT_TO_EXCEPTION.value,
						HandlingEventType.SENT_TO_OVERFLOW.value,
					],
				},
			}
		)
		.sort("eventAt", -1)
		.limit(limit)
	)
	_attach_handling_event_refs(events)
	return events


def get_exception_overflow_summary(trip_id: str | None = None) -> dict:
	db = get_db()
	_ensure_indexes(db)
	now = utcnow()
	start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
	query = {
		"eventType": {
			"$in": [
				HandlingEventType.SENT_TO_EXCEPTION.value,
				HandlingEventType.SENT_TO_OVERFLOW.value,
			],
		}
	}
	if trip_id:
		try:
			query["tripId"] = ObjectId(trip_id)
		except (InvalidId, TypeError):
			return {
				"today_exception": 0,
				"today_overflow": 0,
				"today_damaged": 0,
				"today_total": 0,
				"today_warning_or_failed": 0,
			}
	today_query = {**query, "eventAt": {"$gte": start_of_day}}
	return {
		"today_exception": db.handling_events.count_documents({**today_query, "eventType": HandlingEventType.SENT_TO_EXCEPTION.value}),
		"today_overflow": db.handling_events.count_documents({**today_query, "eventType": HandlingEventType.SENT_TO_OVERFLOW.value}),
		"today_damaged": db.handling_events.count_documents({**today_query, "notes": {"$regex": "DAMAGED", "$options": "i"}}),
		"today_total": db.handling_events.count_documents(today_query),
		"today_warning_or_failed": db.handling_events.count_documents({**today_query, "resultStatus": {"$in": [HandlingEventResultStatus.WARNING.value, HandlingEventResultStatus.FAILED.value]}}),
	}


def process_exception_overflow_scan(data: dict, user_id=None) -> dict:
	action = (data.get("diversionAction") or "").strip().upper()
	reason = (data.get("reasonCode") or "").strip().upper()
	scan_code = (data.get("scanCode") or "").strip().upper()
	trip_id = (data.get("tripId") or "").strip()
	create_case = _parse_bool(data.get("createExceptionCase"))
	link_case_code = (data.get("linkExceptionCaseCode") or "").strip().upper()
	overflow_bin_id = (data.get("overflowBinId") or "").strip()
	extra_notes = (data.get("actionNotes") or "").strip()

	if action not in EXCEPTION_OVERFLOW_ACTIONS:
		raise ValidationError("Select a valid action: SEND_TO_EXCEPTION or SEND_TO_OVERFLOW.")
	if reason not in EXCEPTION_OVERFLOW_REASONS:
		raise ValidationError("Select a valid reason.")
	if not scan_code:
		raise ValidationError("Scan code is required.")
	if create_case and link_case_code:
		raise ValidationError("Choose either create new exception case or link existing case, not both.")

	trip = dispatch_svc.get_trip(trip_id) if trip_id else None
	if trip_id and not trip:
		raise ValidationError("Selected trip was not found.")

	load_unit, match_mode = _resolve_unload_scan_load_unit(scan_code)
	if load_unit is None:
		if trip:
			_record_exception_overflow_handling_event(
				trip=trip,
				load_unit=None,
				overflow_bin=None,
				operator_data=data,
				event_type=HandlingEventType.SENT_TO_EXCEPTION.value if action == "SEND_TO_EXCEPTION" else HandlingEventType.SENT_TO_OVERFLOW.value,
				result_status=HandlingEventResultStatus.FAILED.value,
				reason=reason,
				notes="Unknown scan code.",
				scanned_code=scan_code,
				user_id=user_id,
			)
		return {
			"level": HandlingEventResultStatus.FAILED.value,
			"headline": "Unknown code",
			"message": "Scanned code did not match any known load unit or group barcode.",
			"scannedCode": scan_code,
			"loadUnit": None,
			"exceptionCaseId": None,
		}

	load_unit_detail = dispatch_svc.get_load_unit(str(load_unit.get("_id"))) or load_unit
	load_unit_trip = dispatch_svc.get_trip(str(load_unit.get("tripId"))) if load_unit.get("tripId") else None
	if trip and load_unit.get("tripId") and load_unit.get("tripId") != trip.get("_id"):
		raise ValidationError("Scanned load unit belongs to a different trip than the selected trip context.")

	overflow_bin = None
	if action == "SEND_TO_OVERFLOW" and overflow_bin_id:
		overflow_bin = get_overflow_bin(overflow_bin_id)
		if overflow_bin is None:
			raise ValidationError("Selected overflow bin was not found.")
		if overflow_bin.get("status") != OverflowBinStatus.ACTIVE.value:
			raise ValidationError("Selected overflow bin must be ACTIVE.")
		resolved_facility = _resolve_exception_overflow_facility_id(load_unit, trip)
		if resolved_facility and str(overflow_bin.get("facilityId") or "") != str(resolved_facility):
			raise ValidationError("Overflow bin must belong to the same facility context as the scanned load unit.")

	linked_case = None
	if link_case_code:
		linked_case = exc_svc.get_exception_case_by_code(link_case_code)
		if linked_case is None:
			raise ValidationError("Linked exception case code was not found.")

	case_id = None
	if create_case:
		case_id = exc_svc.create_exception_case(
			{
				"caseCode": f"EXC-DIV-{str(ObjectId()).upper()}",
				"caseType": ExceptionCaseType.DISCREPANCY.value,
				"facilityId": str(_resolve_exception_overflow_facility_id(load_unit, trip) or ""),
				"tripId": str((load_unit.get("tripId") or (trip.get("_id") if trip else "")) or ""),
				"loadUnitId": str(load_unit.get("_id")),
				"detectedAt": utcnow().strftime("%Y-%m-%dT%H:%M"),
				"status": "OPEN",
				"detectedByType": "USER",
				"severity": "MEDIUM",
				"summary": (data.get("caseSummary") or "").strip() or f"Diversion needed for {load_unit.get('loadUnitCode')}",
				"details": (data.get("caseDetails") or "").strip() or f"Action={action}; reason={reason}; scan={scan_code}; match={match_mode}",
				"rootCauseCode": reason,
			},
			user_id=user_id,
		)

	result_status = HandlingEventResultStatus.SUCCESS.value
	if action == "SEND_TO_EXCEPTION":
		result_status = HandlingEventResultStatus.WARNING.value
	elif not overflow_bin:
		result_status = HandlingEventResultStatus.WARNING.value

	update_doc = {
		"currentStatus": LoadUnitStatus.EXCEPTION_HOLD.value,
		"updatedAt": utcnow(),
	}
	if overflow_bin and overflow_bin.get("facilityId"):
		update_doc["currentFacilityId"] = overflow_bin.get("facilityId")
	db = get_db()
	_ensure_indexes(db)
	db.load_units.update_one({"_id": load_unit.get("_id")}, {"$set": update_doc})

	log_audit(
		action="load_unit.exception_overflow_scan_applied",
		entity_type="LoadUnit",
		entity_id=str(load_unit.get("_id")),
		user_id=user_id,
		details={
			"loadUnitCode": load_unit.get("loadUnitCode"),
			"action": action,
			"reason": reason,
			"resultStatus": result_status,
			"overflowBinId": str(overflow_bin.get("_id")) if overflow_bin else None,
			"exceptionCaseId": case_id,
			"linkedCaseCode": linked_case.get("caseCode") if linked_case else None,
		},
	)

	event_type = HandlingEventType.SENT_TO_EXCEPTION.value if action == "SEND_TO_EXCEPTION" else HandlingEventType.SENT_TO_OVERFLOW.value
	notes_parts = [f"reason={reason}", f"match={match_mode}"]
	if overflow_bin:
		notes_parts.append(f"overflowBin={overflow_bin.get('binCode')}")
	if linked_case:
		notes_parts.append(f"linkedCase={linked_case.get('caseCode')}")
	if case_id:
		notes_parts.append(f"createdCase={case_id}")
	if extra_notes:
		notes_parts.append(extra_notes)
	_record_exception_overflow_handling_event(
		trip=load_unit_trip or trip,
		load_unit=load_unit,
		overflow_bin=overflow_bin,
		operator_data=data,
		event_type=event_type,
		result_status=result_status,
		reason=reason,
		notes="; ".join(notes_parts),
		scanned_code=scan_code,
		user_id=user_id,
	)

	headline = "Sent to exception" if action == "SEND_TO_EXCEPTION" else "Sent to overflow"
	message = f"{load_unit.get('loadUnitCode')} diverted with reason {reason}."
	if overflow_bin:
		message = f"{message} Assigned to bin {overflow_bin.get('binCode')}."
	if case_id:
		message = f"{message} Exception case created."
	if linked_case:
		message = f"{message} Linked to {linked_case.get('caseCode')}."

	return {
		"level": result_status,
		"headline": headline,
		"message": message,
		"scannedCode": scan_code,
		"loadUnit": dispatch_svc.get_load_unit(str(load_unit.get("_id"))) or load_unit_detail,
		"exceptionCaseId": case_id,
	}


def list_sort_plans(
	facility_id: str | None = None,
	status: str | None = None,
	business_date: str | None = None,
	sort_by: str = "businessDate",
	sort_dir: str = "desc",
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {}
	if facility_id:
		try:
			query["facilityId"] = ObjectId(facility_id)
		except (InvalidId, TypeError):
			return []
	if status:
		query["status"] = status
	if business_date:
		parsed = _parse_business_date(business_date)
		if parsed is None:
			return []
		query["businessDate"] = parsed
	sort_whitelist = {
		"businessDate": "businessDate",
		"plannedStartAt": "plannedStartAt",
		"status": "status",
		"createdAt": "createdAt",
	}
	sort_field = sort_whitelist.get(sort_by, "businessDate")
	direction = 1 if str(sort_dir).lower() != "desc" else -1
	plans = list(db.sort_plans.find(query).sort(sort_field, direction))
	_attach_sort_plan_facilities(plans)
	_attach_assignment_counts(plans)
	return plans


def get_sort_plan(sort_plan_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		sort_plan_oid = ObjectId(sort_plan_id)
	except (InvalidId, TypeError):
		return None
	plan = db.sort_plans.find_one({"_id": sort_plan_oid})
	if plan:
		_attach_sort_plan_facilities([plan])
		plan["_assignments"] = list_chute_assignments_for_sort_plan(sort_plan_id)
	return plan


def get_sort_plan_by_code(sort_plan_code: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	return db.sort_plans.find_one({"sortPlanCode": sort_plan_code})


def create_sort_plan(data: dict, user_id=None) -> str:
	validated = _validate_sort_plan_data(data)
	if get_sort_plan_by_code(validated["sortPlanCode"]):
		raise ValidationError(f"Sort plan code '{validated['sortPlanCode']}' is already in use.")
	now = utcnow()
	doc = {
		"sortPlanCode": validated["sortPlanCode"],
		"facilityId": ObjectId(validated["facilityId"]),
		"businessDate": validated["businessDate"],
		"sortWaveCode": validated["sortWaveCode"],
		"status": validated["status"],
		"plannedStartAt": validated["plannedStartAt"],
		"plannedEndAt": validated["plannedEndAt"],
		"actualStartAt": validated["actualStartAt"],
		"actualEndAt": validated["actualEndAt"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_indexes(db)
	result = db.sort_plans.insert_one(doc)
	sort_plan_id = str(result.inserted_id)
	log_audit(
		action="sort_plan.created",
		entity_type="SortPlan",
		entity_id=sort_plan_id,
		user_id=user_id,
		details={"sortPlanCode": validated["sortPlanCode"], "facilityId": validated["facilityId"]},
	)
	return sort_plan_id


def update_sort_plan(sort_plan_id: str, data: dict, user_id=None) -> None:
	plan = get_sort_plan(sort_plan_id)
	if plan is None:
		raise ValidationError("Sort plan not found.")
	validated = _validate_sort_plan_data(data)
	existing = get_sort_plan_by_code(validated["sortPlanCode"])
	if existing and str(existing["_id"]) != sort_plan_id:
		raise ValidationError(f"Sort plan code '{validated['sortPlanCode']}' is already in use.")
	db = get_db()
	_ensure_indexes(db)
	db.sort_plans.update_one(
		{"_id": plan["_id"]},
		{"$set": {
			"sortPlanCode": validated["sortPlanCode"],
			"facilityId": ObjectId(validated["facilityId"]),
			"businessDate": validated["businessDate"],
			"sortWaveCode": validated["sortWaveCode"],
			"status": validated["status"],
			"plannedStartAt": validated["plannedStartAt"],
			"plannedEndAt": validated["plannedEndAt"],
			"actualStartAt": validated["actualStartAt"],
			"actualEndAt": validated["actualEndAt"],
			"notes": validated["notes"],
			"updatedAt": utcnow(),
		}},
	)
	log_audit(
		action="sort_plan.updated",
		entity_type="SortPlan",
		entity_id=sort_plan_id,
		user_id=user_id,
		details={"sortPlanCode": validated["sortPlanCode"], "facilityId": validated["facilityId"]},
	)


def list_chutes(
	facility_id: str | None = None,
	status: str | None = None,
	is_active: bool | None = None,
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {}
	if facility_id:
		try:
			query["facilityId"] = ObjectId(facility_id)
		except (InvalidId, TypeError):
			return []
	if status:
		query["status"] = status
	if is_active is not None:
		query["isActive"] = bool(is_active)
	chutes = list(db.chutes.find(query).sort([("facilityId", 1), ("chuteCode", 1)]))
	_attach_chute_facilities(chutes)
	return chutes


def get_chute(chute_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		chute_oid = ObjectId(chute_id)
	except (InvalidId, TypeError):
		return None
	chute = db.chutes.find_one({"_id": chute_oid})
	if chute:
		_attach_chute_facilities([chute])
		chute["_activeAssignments"] = list_chute_assignments_for_chute(chute_id, statuses=[ChuteAssignmentStatus.ACTIVE.value])
	return chute


def get_chute_by_code_and_facility(chute_code: str, facility_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		facility_oid = ObjectId(facility_id)
	except (InvalidId, TypeError):
		return None
	return db.chutes.find_one({"facilityId": facility_oid, "chuteCode": chute_code})


def create_chute(data: dict, user_id=None) -> str:
	validated = _validate_chute_data(data)
	if get_chute_by_code_and_facility(validated["chuteCode"], validated["facilityId"]):
		raise ValidationError(f"Chute code '{validated['chuteCode']}' is already in use for this facility.")
	now = utcnow()
	doc = {
		"chuteCode": validated["chuteCode"],
		"facilityId": ObjectId(validated["facilityId"]),
		"sorterZone": validated["sorterZone"],
		"sorterName": validated["sorterName"],
		"status": validated["status"],
		"maxCapacityPerHour": validated["maxCapacityPerHour"],
		"isActive": validated["isActive"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_indexes(db)
	result = db.chutes.insert_one(doc)
	chute_id = str(result.inserted_id)
	log_audit(
		action="chute.created",
		entity_type="Chute",
		entity_id=chute_id,
		user_id=user_id,
		details={"chuteCode": validated["chuteCode"], "facilityId": validated["facilityId"]},
	)
	return chute_id


def update_chute(chute_id: str, data: dict, user_id=None) -> None:
	chute = get_chute(chute_id)
	if chute is None:
		raise ValidationError("Chute not found.")
	validated = _validate_chute_data(data)
	existing = get_chute_by_code_and_facility(validated["chuteCode"], validated["facilityId"])
	if existing and str(existing["_id"]) != chute_id:
		raise ValidationError(f"Chute code '{validated['chuteCode']}' is already in use for this facility.")
	db = get_db()
	_ensure_indexes(db)
	db.chutes.update_one(
		{"_id": chute["_id"]},
		{"$set": {
			"chuteCode": validated["chuteCode"],
			"facilityId": ObjectId(validated["facilityId"]),
			"sorterZone": validated["sorterZone"],
			"sorterName": validated["sorterName"],
			"status": validated["status"],
			"maxCapacityPerHour": validated["maxCapacityPerHour"],
			"isActive": validated["isActive"],
			"updatedAt": utcnow(),
		}},
	)
	log_audit(
		action="chute.updated",
		entity_type="Chute",
		entity_id=chute_id,
		user_id=user_id,
		details={"chuteCode": validated["chuteCode"], "facilityId": validated["facilityId"]},
	)


def list_chute_assignments_for_sort_plan(sort_plan_id: str) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		sort_plan_oid = ObjectId(sort_plan_id)
	except (InvalidId, TypeError):
		return []
	assignments = list(db.chute_assignments.find({"sortPlanId": sort_plan_oid}).sort([("priority", -1), ("createdAt", 1)]))
	_attach_chute_assignments(assignments)
	return assignments


def list_chute_assignments_for_chute(chute_id: str, statuses: list[str] | None = None) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		chute_oid = ObjectId(chute_id)
	except (InvalidId, TypeError):
		return []
	query = {"chuteId": chute_oid}
	if statuses:
		query["status"] = {"$in": statuses}
	assignments = list(db.chute_assignments.find(query).sort([("priority", -1), ("createdAt", 1)]))
	_attach_chute_assignments(assignments)
	return assignments


def get_chute_assignment(assignment_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		assignment_oid = ObjectId(assignment_id)
	except (InvalidId, TypeError):
		return None
	assignment = db.chute_assignments.find_one({"_id": assignment_oid})
	if assignment:
		_attach_chute_assignments([assignment])
	return assignment


def create_chute_assignment(data: dict, user_id=None) -> str:
	validated = _validate_chute_assignment_data(data)
	now = utcnow()
	doc = {
		"sortPlanId": ObjectId(validated["sortPlanId"]),
		"chuteId": ObjectId(validated["chuteId"]),
		"sortDestinationType": validated["sortDestinationType"],
		"sortDestinationRefId": validated["sortDestinationRefId"],
		"sortDestinationLabel": validated["sortDestinationLabel"],
		"serviceStrategy": validated["serviceStrategy"],
		"plannedVolume": validated["plannedVolume"],
		"actualVolume": validated["actualVolume"],
		"priority": validated["priority"],
		"status": validated["status"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_indexes(db)
	result = db.chute_assignments.insert_one(doc)
	assignment_id = str(result.inserted_id)
	log_audit(
		action="chute_assignment.created",
		entity_type="ChuteAssignment",
		entity_id=assignment_id,
		user_id=user_id,
		details={
			"sortPlanId": validated["sortPlanId"],
			"chuteId": validated["chuteId"],
			"sortDestinationType": validated["sortDestinationType"],
			"status": validated["status"],
		},
	)
	return assignment_id


def update_chute_assignment(assignment_id: str, data: dict, user_id=None) -> None:
	assignment = get_chute_assignment(assignment_id)
	if assignment is None:
		raise ValidationError("Chute assignment not found.")
	validated = _validate_chute_assignment_data(data, current_assignment_id=assignment_id)
	db = get_db()
	_ensure_indexes(db)
	db.chute_assignments.update_one(
		{"_id": assignment["_id"]},
		{"$set": {
			"sortPlanId": ObjectId(validated["sortPlanId"]),
			"chuteId": ObjectId(validated["chuteId"]),
			"sortDestinationType": validated["sortDestinationType"],
			"sortDestinationRefId": validated["sortDestinationRefId"],
			"sortDestinationLabel": validated["sortDestinationLabel"],
			"serviceStrategy": validated["serviceStrategy"],
			"plannedVolume": validated["plannedVolume"],
			"actualVolume": validated["actualVolume"],
			"priority": validated["priority"],
			"status": validated["status"],
			"notes": validated["notes"],
			"updatedAt": utcnow(),
		}},
	)
	log_audit(
		action="chute_assignment.updated",
		entity_type="ChuteAssignment",
		entity_id=assignment_id,
		user_id=user_id,
		details={
			"sortPlanId": validated["sortPlanId"],
			"chuteId": validated["chuteId"],
			"sortDestinationType": validated["sortDestinationType"],
			"status": validated["status"],
		},
	)


def list_gates(
	facility_id: str | None = None,
	gate_type: str | None = None,
	status: str | None = None,
	show_inactive: bool = False,
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {} if show_inactive else {"isActive": True}
	if facility_id:
		try:
			query["facilityId"] = ObjectId(facility_id)
		except (InvalidId, TypeError):
			return []
	if gate_type:
		query["gateType"] = gate_type
	if status:
		query["status"] = status
	gates = list(db.gates.find(query).sort([("facilityId", 1), ("gateCode", 1)]))
	_attach_gate_facilities(gates)
	return gates


def get_gate(gate_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		gate_oid = ObjectId(gate_id)
	except (InvalidId, TypeError):
		return None
	gate = db.gates.find_one({"_id": gate_oid})
	if gate:
		_attach_gate_facilities([gate])
		gate["_activeAssignments"] = list_gate_assignments_for_gate(gate_id, statuses=[GateAssignmentStatus.ACTIVE.value])
	return gate


def get_gate_by_code_and_facility(gate_code: str, facility_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		facility_oid = ObjectId(facility_id)
	except (InvalidId, TypeError):
		return None
	return db.gates.find_one({"facilityId": facility_oid, "gateCode": gate_code})


def create_gate(data: dict, user_id=None) -> str:
	validated = _validate_gate_data(data)
	if get_gate_by_code_and_facility(validated["gateCode"], validated["facilityId"]):
		raise ValidationError(f"Gate code '{validated['gateCode']}' is already in use for this facility.")

	now = utcnow()
	doc = {
		"gateCode": validated["gateCode"],
		"facilityId": ObjectId(validated["facilityId"]),
		"gateType": validated["gateType"],
		"zone": validated["zone"],
		"status": validated["status"],
		"supportsSorterFeed": validated["supportsSorterFeed"],
		"isActive": validated["isActive"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_indexes(db)
	result = db.gates.insert_one(doc)
	gate_id = str(result.inserted_id)
	log_audit(
		action="gate.created",
		entity_type="Gate",
		entity_id=gate_id,
		user_id=user_id,
		details={"gateCode": validated["gateCode"], "facilityId": validated["facilityId"]},
	)
	return gate_id


def update_gate(gate_id: str, data: dict, user_id=None) -> None:
	gate = get_gate(gate_id)
	if gate is None:
		raise ValidationError("Gate not found.")
	validated = _validate_gate_data(data)
	existing = get_gate_by_code_and_facility(validated["gateCode"], validated["facilityId"])
	if existing and str(existing["_id"]) != gate_id:
		raise ValidationError(f"Gate code '{validated['gateCode']}' is already in use for this facility.")

	db = get_db()
	_ensure_indexes(db)
	db.gates.update_one(
		{"_id": gate["_id"]},
		{"$set": {
			"gateCode": validated["gateCode"],
			"facilityId": ObjectId(validated["facilityId"]),
			"gateType": validated["gateType"],
			"zone": validated["zone"],
			"status": validated["status"],
			"supportsSorterFeed": validated["supportsSorterFeed"],
			"isActive": validated["isActive"],
			"updatedAt": utcnow(),
		}},
	)
	log_audit(
		action="gate.updated",
		entity_type="Gate",
		entity_id=gate_id,
		user_id=user_id,
		details={"gateCode": validated["gateCode"], "facilityId": validated["facilityId"]},
	)


def list_outbound_trips(
	origin_facility_id: str | None = None,
	destination_facility_id: str | None = None,
	status: str | None = None,
	live_execution_status: str | None = None,
	gate_filter: str | None = None,
	sort_by: str = "plannedDepartureAt",
	sort_dir: str = "asc",
) -> list:
	db = get_db()
	_ensure_indexes(db)
	query = {"status": {"$in": list(OUTBOUND_BOARD_STATUSES)}}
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
		"status": "status",
		"createdAt": "createdAt",
	}
	sort_field = sort_whitelist.get(sort_by, "plannedDepartureAt")
	direction = 1 if str(sort_dir).lower() != "desc" else -1
	trips = list(db.trips.find(query).sort(sort_field, direction))
	dispatch_svc._attach_refs(trips)
	dispatch_svc.attach_trip_vehicle_context(trips)
	_attach_outbound_assignments(trips)
	attach_trip_execution_checks(trips)
	for trip in trips:
		trip["_operationalSummary"] = get_trip_operational_summary(
			str(trip.get("_id")),
			trip=trip,
			execution_check=trip.get("_executionCheck"),
		)
	if gate_filter == "assigned":
		trips = [trip for trip in trips if trip.get("_outboundGateAssignment")]
	elif gate_filter == "unassigned":
		trips = [trip for trip in trips if not trip.get("_outboundGateAssignment")]
	return trips


def get_outbound_summary() -> dict:
	trips = list_outbound_trips()
	summary = {
		"total_outbound_trips": len(trips),
		"ready_to_dispatch": 0,
		"without_outbound_gate": 0,
		"active_gate_assignments": 0,
		"ready_for_dispatch": 0,
		"blocked_readiness": 0,
		"manifest_not_closed": 0,
		"incomplete_load": 0,
		"reserved_vehicle": 0,
		"confirmed_vehicle": 0,
		"conflict_vehicle": 0,
		"ops_ready": 0,
	}
	for trip in trips:
		assignment = trip.get("_outboundGateAssignment")
		execution_check = trip.get("_executionCheck") or {}
		if trip.get("status") == TripState.READY_TO_DISPATCH.value:
			summary["ready_to_dispatch"] += 1
		if not assignment:
			summary["without_outbound_gate"] += 1
		if assignment and assignment.get("status") == GateAssignmentStatus.ACTIVE.value:
			summary["active_gate_assignments"] += 1
		if execution_check.get("readinessStatus") == TripReadinessStatus.READY_FOR_DISPATCH.value:
			summary["ready_for_dispatch"] += 1
		if execution_check.get("readinessStatus") == TripReadinessStatus.BLOCKED.value:
			summary["blocked_readiness"] += 1
		if execution_check.get("manifestClosureStatus") != ManifestClosureStatus.CLOSED.value:
			summary["manifest_not_closed"] += 1
		if execution_check.get("loadCompletenessStatus") != LoadCompletenessStatus.COMPLETE.value:
			summary["incomplete_load"] += 1
		commitment = str(trip.get("_vehicleCommitmentState") or "")
		if commitment == "RESERVED":
			summary["reserved_vehicle"] += 1
		elif commitment == "CONFIRMED":
			summary["confirmed_vehicle"] += 1
		elif commitment == "CONFLICT":
			summary["conflict_vehicle"] += 1
		if str(trip.get("opsHandoffStatus") or "NOT_READY") in {"READY_FOR_OPS", "HANDED_OVER"}:
			summary["ops_ready"] += 1
	return summary


def get_gate_assignment(assignment_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		assignment_oid = ObjectId(assignment_id)
	except (InvalidId, TypeError):
		return None
	assignment = db.gate_assignments.find_one({"_id": assignment_oid})
	if assignment:
		_attach_assignments([assignment])
	return assignment


def get_outbound_gate_assignment_for_trip(trip_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	assignment = db.gate_assignments.find_one(
		{
			"tripId": trip_oid,
			"assignmentType": GateAssignmentType.OUTBOUND.value,
			"status": {"$in": list(ASSIGNMENT_ACTIVE_STATUSES)},
		},
		sort=[("plannedStartAt", 1), ("createdAt", -1)],
	)
	if assignment:
		_attach_assignments([assignment])
	return assignment


def list_gate_assignments_for_gate(gate_id: str, statuses: list[str] | None = None) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		gate_oid = ObjectId(gate_id)
	except (InvalidId, TypeError):
		return []
	query = {"gateId": gate_oid}
	if statuses:
		query["status"] = {"$in": statuses}
	assignments = list(db.gate_assignments.find(query).sort("plannedStartAt", 1))
	_attach_assignments(assignments)
	return assignments


def create_gate_assignment(data: dict, user_id=None) -> str:
	validated = _validate_gate_assignment_data(data)
	now = utcnow()
	doc = {
		"tripId": ObjectId(validated["tripId"]),
		"gateId": ObjectId(validated["gateId"]),
		"assignmentType": validated["assignmentType"],
		"plannedStartAt": validated["plannedStartAt"],
		"plannedEndAt": validated["plannedEndAt"],
		"actualStartAt": validated["actualStartAt"],
		"actualEndAt": validated["actualEndAt"],
		"status": validated["status"],
		"notes": validated["notes"],
		"createdAt": now,
		"updatedAt": now,
	}
	db = get_db()
	_ensure_indexes(db)
	result = db.gate_assignments.insert_one(doc)
	assignment_id = str(result.inserted_id)
	log_audit(
		action="gate_assignment.created",
		entity_type="GateAssignment",
		entity_id=assignment_id,
		user_id=user_id,
		details={
			"tripId": validated["tripId"],
			"gateId": validated["gateId"],
			"assignmentType": validated["assignmentType"],
			"status": validated["status"],
		},
	)
	return assignment_id


def update_gate_assignment(assignment_id: str, data: dict, user_id=None) -> None:
	assignment = get_gate_assignment(assignment_id)
	if assignment is None:
		raise ValidationError("Gate assignment not found.")
	validated = _validate_gate_assignment_data(data, current_assignment_id=assignment_id)
	db = get_db()
	_ensure_indexes(db)
	db.gate_assignments.update_one(
		{"_id": assignment["_id"]},
		{"$set": {
			"tripId": ObjectId(validated["tripId"]),
			"gateId": ObjectId(validated["gateId"]),
			"assignmentType": validated["assignmentType"],
			"plannedStartAt": validated["plannedStartAt"],
			"plannedEndAt": validated["plannedEndAt"],
			"actualStartAt": validated["actualStartAt"],
			"actualEndAt": validated["actualEndAt"],
			"status": validated["status"],
			"notes": validated["notes"],
			"updatedAt": utcnow(),
		}},
	)
	log_audit(
		action="gate_assignment.updated",
		entity_type="GateAssignment",
		entity_id=assignment_id,
		user_id=user_id,
		details={
			"tripId": validated["tripId"],
			"gateId": validated["gateId"],
			"assignmentType": validated["assignmentType"],
			"status": validated["status"],
		},
	)


def get_trip_execution_check(trip_id: str, build_default: bool = False) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return None
	check = db.trip_execution_checks.find_one({"tripId": trip_oid})
	if check:
		_attach_trip_execution_meta([check])
		return check
	if not build_default:
		return None
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		return None
	default = _build_default_execution_check(trip)
	_attach_trip_execution_meta([default])
	return default


def can_edit_trip_execution_check(trip_status: str) -> bool:
	return trip_status not in EXECUTION_CHECK_IMMUTABLE_STATUSES


def upsert_trip_execution_check(trip_id: str, data: dict, user_id=None) -> str:
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")

	db = get_db()
	_ensure_indexes(db)
	existing = get_trip_execution_check(trip_id)
	locked = not can_edit_trip_execution_check(trip.get("status"))

	if locked:
		if existing:
			doc = {
				"tripId": existing.get("tripId", trip.get("_id")),
				"readinessStatus": existing.get("readinessStatus", TripReadinessStatus.NOT_READY.value),
				"checkItems": existing.get("checkItems") or _default_check_items(),
				"manifestClosureStatus": existing.get("manifestClosureStatus", ManifestClosureStatus.NOT_STARTED.value),
				"loadCompletenessStatus": existing.get("loadCompletenessStatus", LoadCompletenessStatus.NOT_STARTED.value),
				"vehicleReady": bool(existing.get("vehicleReady")),
				"driverReady": bool(existing.get("driverReady")),
				"gateReady": bool(existing.get("gateReady")),
				"documentsReady": bool(existing.get("documentsReady")),
				"sealApplied": bool(existing.get("sealApplied")),
				"notes": (data.get("notes") or "").strip() or None,
				"checkedBy": (existing.get("checkedBy") or "").strip() or None,
				"checkedAt": existing.get("checkedAt"),
			}
		else:
			doc = _build_default_execution_check(trip)
			doc["notes"] = (data.get("notes") or "").strip() or None
	else:
		doc = _validate_trip_execution_check_data(trip, data)

	readiness_status, reasons = _derive_trip_readiness_status(doc)
	doc["readinessStatus"] = readiness_status
	doc["readinessReasons"] = reasons
	now = utcnow()
	doc["updatedAt"] = now

	if existing is None:
		doc["createdAt"] = now
		result = db.trip_execution_checks.insert_one(doc)
		entity_id = str(result.inserted_id)
		action = "trip_execution_check.created"
	else:
		db.trip_execution_checks.update_one({"_id": existing["_id"]}, {"$set": doc})
		entity_id = str(existing["_id"])
		action = "trip_execution_check.updated"

	log_audit(
		action=action,
		entity_type="TripExecutionCheck",
		entity_id=entity_id,
		user_id=user_id,
		details={
			"tripId": trip_id,
			"tripCode": trip.get("tripCode"),
			"readinessStatus": doc.get("readinessStatus"),
			"manifestClosureStatus": doc.get("manifestClosureStatus"),
			"loadCompletenessStatus": doc.get("loadCompletenessStatus"),
		},
	)
	return entity_id


def attach_trip_execution_checks(trips: list) -> None:
	if not trips:
		return
	db = get_db()
	_ensure_indexes(db)
	trip_ids = [trip.get("_id") for trip in trips if trip.get("_id")]
	checks = list(db.trip_execution_checks.find({"tripId": {"$in": trip_ids}})) if trip_ids else []
	_attach_trip_execution_meta(checks)
	check_map = {check.get("tripId"): check for check in checks}
	for trip in trips:
		check = check_map.get(trip.get("_id"))
		if not check:
			check = _build_default_execution_check(trip)
			readiness_status, reasons = _derive_trip_readiness_status(check)
			check["readinessStatus"] = readiness_status
			check["readinessReasons"] = reasons
			_attach_trip_execution_meta([check])
		trip["_executionCheck"] = check


def get_execution_check_form_data(trip: dict, execution_check: dict | None) -> dict:
	check = execution_check or _build_default_execution_check(trip)
	check_items = check.get("checkItems") or _default_check_items()
	item_map = {item.get("code"): item for item in check_items}
	form_data = {
		"manifestClosureStatus": check.get("manifestClosureStatus", ManifestClosureStatus.NOT_STARTED.value),
		"loadCompletenessStatus": check.get("loadCompletenessStatus", LoadCompletenessStatus.NOT_STARTED.value),
		"vehicleReady": bool(check.get("vehicleReady")),
		"driverReady": bool(check.get("driverReady")),
		"gateReady": bool(check.get("gateReady")),
		"documentsReady": bool(check.get("documentsReady")),
		"sealApplied": bool(check.get("sealApplied")),
		"notes": check.get("notes") or "",
	}
	for code, _label in EXECUTION_CHECK_ITEM_DEFS:
		item = item_map.get(code) or {}
		form_data[f"check_{code}"] = item.get("status") == "DONE"
		form_data[f"checkNote_{code}"] = item.get("notes") or ""
	return form_data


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
	for trip in trips:
		trip["_operationalSummary"] = get_trip_operational_summary(
			str(trip.get("_id")),
			trip=trip,
			reconciliation=trip.get("_reconciliation"),
		)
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
	execution_check = get_trip_execution_check(trip_id, build_default=True)
	allowed_actions = _get_receiving_actions(trip)
	operational_summary = get_trip_operational_summary(
		trip_id,
		trip=trip,
		reconciliation=reconciliation,
		execution_check=execution_check,
	)
	return {
		"trip": trip,
		"reconciliation": reconciliation,
		"execution_check": execution_check,
		"allowed_actions": allowed_actions,
		"operational_summary": operational_summary,
	}


def get_trip_operational_summary(
	trip_id: str,
	trip: dict | None = None,
	related_load_units: list | None = None,
	reconciliation: dict | None = None,
	execution_check: dict | None = None,
) -> dict:
	trip = trip or dispatch_svc.get_trip(trip_id)
	if trip is None:
		return {
			"expected_count": None,
			"actual_unload_unique": 0,
			"actual_load_unique": 0,
			"unload_difference": None,
			"load_difference": None,
			"unload_discrepancy": False,
			"load_discrepancy": False,
			"reconciliation_status": ReconciliationStatus.NOT_STARTED.value,
			"reconciliation_discrepancy": False,
			"load_completeness_status": LoadCompletenessStatus.NOT_STARTED.value,
			"manifest_closure_status": ManifestClosureStatus.NOT_STARTED.value,
			"readiness_status": TripReadinessStatus.NOT_READY.value,
			"readiness_reasons": [],
			"exception_case_count": 0,
			"event_counts": {
				"unloaded": 0,
				"loaded": 0,
				"exception": 0,
				"overflow": 0,
			},
			"latest_key_events": [],
		}

	db = get_db()
	_ensure_indexes(db)
	trip_oid = trip.get("_id")
	if trip_oid is None:
		return {
			"expected_count": None,
			"actual_unload_unique": 0,
			"actual_load_unique": 0,
			"unload_difference": None,
			"load_difference": None,
			"unload_discrepancy": False,
			"load_discrepancy": False,
			"reconciliation_status": ReconciliationStatus.NOT_STARTED.value,
			"reconciliation_discrepancy": False,
			"load_completeness_status": LoadCompletenessStatus.NOT_STARTED.value,
			"manifest_closure_status": ManifestClosureStatus.NOT_STARTED.value,
			"readiness_status": TripReadinessStatus.NOT_READY.value,
			"readiness_reasons": [],
			"exception_case_count": 0,
			"event_counts": {
				"unloaded": 0,
				"loaded": 0,
				"exception": 0,
				"overflow": 0,
			},
			"latest_key_events": [],
		}

	reconciliation = reconciliation or get_trip_reconciliation(trip_id)
	execution_check = execution_check or get_trip_execution_check(trip_id, build_default=True)
	related_load_units = related_load_units if related_load_units is not None else dispatch_svc.list_load_units_for_trip(trip_id)

	expected_count = _resolve_expected_unload_count(trip, related_load_units, reconciliation)
	if expected_count is None:
		expected_count = _resolve_expected_load_count(trip, related_load_units)

	accepted_unload_ids = set()
	for event in db.handling_events.find(
		{
			"tripId": trip_oid,
			"eventType": HandlingEventType.LOAD_UNIT_UNLOADED.value,
			"loadUnitId": {"$exists": True, "$ne": None},
			"notes": {"$regex": "^Accepted unload scan", "$options": "i"},
		},
		{"loadUnitId": 1},
	):
		accepted_unload_ids.add(event.get("loadUnitId"))

	accepted_load_ids = set()
	for event in db.handling_events.find(
		{
			"tripId": trip_oid,
			"eventType": HandlingEventType.LOAD_UNIT_LOADED.value,
			"loadUnitId": {"$exists": True, "$ne": None},
			"notes": {"$regex": "^Accepted load scan", "$options": "i"},
		},
		{"loadUnitId": 1},
	):
		accepted_load_ids.add(event.get("loadUnitId"))

	actual_unload_unique = len(accepted_unload_ids)
	actual_load_unique = len(accepted_load_ids)
	unload_difference = None if expected_count is None else actual_unload_unique - expected_count
	load_difference = None if expected_count is None else actual_load_unique - expected_count

	reconciliation_status = (reconciliation or {}).get("reconciliationStatus") or ReconciliationStatus.NOT_STARTED.value
	reconciliation_discrepancy = bool((reconciliation or {}).get("discrepancyFlag")) or (unload_difference is not None and unload_difference != 0)
	load_completeness_status = (execution_check or {}).get("loadCompletenessStatus") or LoadCompletenessStatus.NOT_STARTED.value
	load_discrepancy = load_completeness_status == LoadCompletenessStatus.DISCREPANCY.value or (load_difference is not None and load_difference != 0)
	manifest_closure_status = (execution_check or {}).get("manifestClosureStatus") or ManifestClosureStatus.NOT_STARTED.value
	readiness_status = (execution_check or {}).get("readinessStatus") or TripReadinessStatus.NOT_READY.value
	readiness_reasons = (execution_check or {}).get("_readinessReasons") or []

	trip_id_str = str(trip_oid)
	exception_case_count = db.exception_cases.count_documents({"tripId": trip_id_str})

	event_counts = {
		"unloaded": db.handling_events.count_documents({"tripId": trip_oid, "eventType": HandlingEventType.LOAD_UNIT_UNLOADED.value}),
		"loaded": db.handling_events.count_documents({"tripId": trip_oid, "eventType": HandlingEventType.LOAD_UNIT_LOADED.value}),
		"exception": db.handling_events.count_documents({"tripId": trip_oid, "eventType": HandlingEventType.SENT_TO_EXCEPTION.value}),
		"overflow": db.handling_events.count_documents({"tripId": trip_oid, "eventType": HandlingEventType.SENT_TO_OVERFLOW.value}),
	}

	latest_key_events = list(
		db.handling_events.find(
			{
				"tripId": trip_oid,
				"eventType": {
					"$in": [
						HandlingEventType.UNLOAD_COMPLETED.value,
						HandlingEventType.LOAD_COMPLETED.value,
						HandlingEventType.SENT_TO_EXCEPTION.value,
						HandlingEventType.SENT_TO_OVERFLOW.value,
					],
				},
			}
		)
		.sort("eventAt", -1)
		.limit(6)
	)
	_attach_handling_event_refs(latest_key_events)

	return {
		"expected_count": expected_count,
		"actual_unload_unique": actual_unload_unique,
		"actual_load_unique": actual_load_unique,
		"unload_difference": unload_difference,
		"load_difference": load_difference,
		"unload_discrepancy": unload_difference is not None and unload_difference != 0,
		"load_discrepancy": load_discrepancy,
		"reconciliation_status": reconciliation_status,
		"reconciliation_discrepancy": reconciliation_discrepancy,
		"load_completeness_status": load_completeness_status,
		"manifest_closure_status": manifest_closure_status,
		"readiness_status": readiness_status,
		"readiness_reasons": readiness_reasons,
		"exception_case_count": exception_case_count,
		"event_counts": event_counts,
		"latest_key_events": latest_key_events,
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


def _attach_outbound_assignments(trips: list) -> None:
	if not trips:
		return
	db = get_db()
	_ensure_indexes(db)
	trip_ids = [trip.get("_id") for trip in trips if trip.get("_id")]
	assignments = list(
		db.gate_assignments.find(
			{
				"tripId": {"$in": trip_ids},
				"assignmentType": GateAssignmentType.OUTBOUND.value,
				"status": {"$in": list(ASSIGNMENT_ACTIVE_STATUSES)},
			}
		).sort([("tripId", 1), ("plannedStartAt", 1), ("createdAt", -1)])
	)
	_attach_assignments(assignments)
	assignment_map = {}
	for assignment in assignments:
		trip_id = assignment.get("tripId")
		if trip_id not in assignment_map:
			assignment_map[trip_id] = assignment
	for trip in trips:
		trip["_outboundGateAssignment"] = assignment_map.get(trip.get("_id"))


def _attach_assignments(assignments: list) -> None:
	if not assignments:
		return
	db = get_db()
	trip_ids = {assignment.get("tripId") for assignment in assignments if assignment.get("tripId")}
	gate_ids = {assignment.get("gateId") for assignment in assignments if assignment.get("gateId")}
	trips = {
		trip["_id"]: trip
		for trip in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1, "originFacilityId": 1, "destinationFacilityId": 1, "status": 1})
	} if trip_ids else {}
	gates = {
		gate["_id"]: gate
		for gate in db.gates.find({"_id": {"$in": list(gate_ids)}})
	} if gate_ids else {}
	if gates:
		_attach_gate_facilities(list(gates.values()))
	for assignment in assignments:
		assignment["_trip"] = trips.get(assignment.get("tripId"))
		assignment["_gate"] = gates.get(assignment.get("gateId"))


def _attach_unload_session_refs(sessions: list) -> None:
	if not sessions:
		return
	db = get_db()
	facility_ids = {session.get("facilityId") for session in sessions if session.get("facilityId")}
	gate_ids = {session.get("gateId") for session in sessions if session.get("gateId")}
	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
	} if facility_ids else {}
	gates = {
		gate["_id"]: gate
		for gate in db.gates.find({"_id": {"$in": list(gate_ids)}}, {"gateCode": 1, "gateType": 1, "facilityId": 1})
	} if gate_ids else {}
	for session in sessions:
		session["_facility"] = facilities.get(session.get("facilityId"))
		session["_gate"] = gates.get(session.get("gateId"))


def _attach_load_session_refs(sessions: list) -> None:
	_attach_unload_session_refs(sessions)


def _build_unload_progress(
	trip: dict,
	related_load_units: list,
	reconciliation: dict | None,
	session: dict | None,
	scanned_count: int | None = None,
) -> dict:
	expected_count = _resolve_expected_unload_count(trip, related_load_units, reconciliation)
	accepted_count = scanned_count if scanned_count is not None else int((session or {}).get("scannedLoadUnitCount") or 0)
	has_discrepancy = False
	if expected_count is not None and accepted_count != expected_count:
		has_discrepancy = True
	if reconciliation and reconciliation.get("discrepancyFlag"):
		has_discrepancy = True
	remaining_count = None if expected_count is None else max(expected_count - accepted_count, 0)
	progress_percent = None
	if expected_count and expected_count > 0:
		progress_percent = min(100, round((accepted_count / expected_count) * 100))
	return {
		"expected_count": expected_count,
		"scanned_unique_count": accepted_count,
		"remaining_count": remaining_count,
		"progress_percent": progress_percent,
		"has_discrepancy": has_discrepancy,
	}


def _build_load_progress(
	trip: dict,
	related_load_units: list,
	execution_check: dict | None,
	session: dict | None,
	scanned_count: int | None = None,
) -> dict:
	expected_count = _resolve_expected_load_count(trip, related_load_units)
	accepted_count = scanned_count if scanned_count is not None else int((session or {}).get("scannedLoadUnitCount") or 0)
	has_discrepancy = False
	if expected_count is not None and accepted_count != expected_count:
		has_discrepancy = True
	if execution_check and execution_check.get("loadCompletenessStatus") == LoadCompletenessStatus.DISCREPANCY.value:
		has_discrepancy = True
	remaining_count = None if expected_count is None else max(expected_count - accepted_count, 0)
	progress_percent = None
	if expected_count and expected_count > 0:
		progress_percent = min(100, round((accepted_count / expected_count) * 100))
	return {
		"expected_count": expected_count,
		"scanned_unique_count": accepted_count,
		"remaining_count": remaining_count,
		"progress_percent": progress_percent,
		"has_discrepancy": has_discrepancy,
	}


def _resolve_expected_unload_count(trip: dict, related_load_units: list, reconciliation: dict | None) -> int | None:
	if related_load_units:
		return len(related_load_units)
	if reconciliation and reconciliation.get("expectedLoadUnits") is not None:
		return int(reconciliation.get("expectedLoadUnits"))
	if trip.get("plannedLoadUnits") is not None:
		return int(trip.get("plannedLoadUnits"))
	return None


def _resolve_expected_load_count(trip: dict, related_load_units: list) -> int | None:
	if related_load_units:
		return len(related_load_units)
	if trip.get("plannedLoadUnits") is not None:
		return int(trip.get("plannedLoadUnits"))
	return None


def list_unload_recent_events_for_trip(trip_id: str, limit: int = 12) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return []
	events = list(
		db.handling_events.find(
			{
				"tripId": trip_oid,
				"eventType": {
					"$in": [
						HandlingEventType.UNLOAD_STARTED.value,
						HandlingEventType.LOAD_UNIT_UNLOADED.value,
						HandlingEventType.UNLOAD_COMPLETED.value,
						HandlingEventType.SENT_TO_EXCEPTION.value,
					],
				},
			}
		)
		.sort("eventAt", -1)
		.limit(limit)
	)
	_attach_handling_event_refs(events)
	return events


def list_load_recent_events_for_trip(trip_id: str, limit: int = 12) -> list:
	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
	except (InvalidId, TypeError):
		return []
	events = list(
		db.handling_events.find(
			{
				"tripId": trip_oid,
				"eventType": {
					"$in": [
						HandlingEventType.LOAD_STARTED.value,
						HandlingEventType.LOAD_UNIT_LOADED.value,
						HandlingEventType.LOAD_COMPLETED.value,
						HandlingEventType.SENT_TO_EXCEPTION.value,
					],
				},
			}
		)
		.sort("eventAt", -1)
		.limit(limit)
	)
	_attach_handling_event_refs(events)
	return events


def _resolve_unload_gate_id(trip: dict, gate_id_value, gate_assignment: dict | None) -> ObjectId | None:
	gate_id = _parse_optional_object_id(gate_id_value, "gateId")
	if gate_id is None and gate_assignment:
		return gate_assignment.get("gateId")
	if gate_id is None:
		return None
	db = get_db()
	gate = db.gates.find_one({"_id": gate_id})
	if gate is None:
		raise ValidationError("gateId does not reference an existing Gate.")
	if gate.get("gateType") not in {GateType.INBOUND.value, GateType.MIXED.value}:
		raise ValidationError("Unload session gate must be an INBOUND or MIXED gate.")
	if trip.get("destinationFacilityId") and gate.get("facilityId") != trip.get("destinationFacilityId"):
		raise ValidationError("Unload gate must belong to the trip destination facility.")
	return gate_id


def _resolve_load_gate_id(trip: dict, gate_id_value, gate_assignment: dict | None) -> ObjectId | None:
	gate_id = _parse_optional_object_id(gate_id_value, "gateId")
	if gate_id is None and gate_assignment:
		return gate_assignment.get("gateId")
	if gate_id is None:
		return None
	db = get_db()
	gate = db.gates.find_one({"_id": gate_id})
	if gate is None:
		raise ValidationError("gateId does not reference an existing Gate.")
	if gate.get("gateType") not in {GateType.OUTBOUND.value, GateType.MIXED.value}:
		raise ValidationError("Load session gate must be an OUTBOUND or MIXED gate.")
	if trip.get("originFacilityId") and gate.get("facilityId") != trip.get("originFacilityId"):
		raise ValidationError("Load gate must belong to the trip origin facility.")
	return gate_id


def _build_started_by(data: dict) -> str | None:
	operator_name = (data.get("operatorName") or "").strip()
	operator_code = (data.get("operatorCode") or "").strip()
	if operator_name and operator_code:
		return f"{operator_name} ({operator_code})"
	return operator_name or operator_code or None


def _resolve_unload_scan_load_unit(scanned_code: str) -> tuple[dict | None, str | None]:
	db = get_db()
	load_unit = db.load_units.find_one({"loadUnitCode": scanned_code})
	if load_unit:
		return load_unit, "loadUnitCode"
	load_unit = db.load_units.find_one({"groupBarcode": scanned_code})
	if load_unit:
		return load_unit, "groupBarcode"
	return None, None


def _resolve_load_scan_load_unit(scanned_code: str) -> tuple[dict | None, str | None]:
	return _resolve_unload_scan_load_unit(scanned_code)


def _has_accepted_unload_scan_in_session(session: dict, load_unit_id: ObjectId) -> bool:
	db = get_db()
	for event in db.handling_events.find(
		{
			"tripId": session.get("tripId"),
			"loadUnitId": load_unit_id,
			"eventType": HandlingEventType.LOAD_UNIT_UNLOADED.value,
			"eventAt": {"$gte": session.get("startedAt")},
		}
	):
		if str(event.get("notes") or "").startswith("Accepted unload scan"):
			return True
	return False


def _has_accepted_load_scan_in_session(session: dict, load_unit_id: ObjectId) -> bool:
	db = get_db()
	for event in db.handling_events.find(
		{
			"tripId": session.get("tripId"),
			"loadUnitId": load_unit_id,
			"eventType": HandlingEventType.LOAD_UNIT_LOADED.value,
			"eventAt": {"$gte": session.get("startedAt")},
		}
	):
		if str(event.get("notes") or "").startswith("Accepted load scan"):
			return True
	return False


def _has_previous_unload_event_for_trip(trip: dict, load_unit_id: ObjectId) -> bool:
	db = get_db()
	return db.handling_events.find_one(
		{
			"tripId": trip.get("_id"),
			"loadUnitId": load_unit_id,
			"eventType": HandlingEventType.LOAD_UNIT_UNLOADED.value,
			"resultStatus": {
				"$in": [HandlingEventResultStatus.SUCCESS.value, HandlingEventResultStatus.WARNING.value],
			},
		},
		{"_id": 1},
	) is not None


def _has_previous_load_event_for_trip(trip: dict, load_unit_id: ObjectId) -> bool:
	db = get_db()
	return db.handling_events.find_one(
		{
			"tripId": trip.get("_id"),
			"loadUnitId": load_unit_id,
			"eventType": HandlingEventType.LOAD_UNIT_LOADED.value,
			"resultStatus": {
				"$in": [HandlingEventResultStatus.SUCCESS.value, HandlingEventResultStatus.WARNING.value],
			},
		},
		{"_id": 1},
	) is not None


def _update_load_unit_for_unload_acceptance(trip: dict, load_unit: dict, result_status: str) -> None:
	db = get_db()
	updates = {
		"currentFacilityId": trip.get("destinationFacilityId"),
		"updatedAt": utcnow(),
	}
	if result_status == HandlingEventResultStatus.SUCCESS.value:
		updates["currentStatus"] = LoadUnitStatus.UNLOADED.value
	db.load_units.update_one({"_id": load_unit["_id"]}, {"$set": updates})
	log_audit(
		action="load_unit.unload_scan_applied",
		entity_type="LoadUnit",
		entity_id=str(load_unit["_id"]),
		details={
			"loadUnitCode": load_unit.get("loadUnitCode"),
			"tripId": str(trip.get("_id")),
			"tripCode": trip.get("tripCode"),
			"resultStatus": result_status,
			"currentFacilityId": str(trip.get("destinationFacilityId") or "") or None,
			"currentStatus": updates.get("currentStatus") or load_unit.get("currentStatus"),
		},
	)


def _update_load_unit_for_load_acceptance(trip: dict, load_unit: dict, result_status: str) -> None:
	db = get_db()
	updates = {
		"tripId": trip.get("_id"),
		"currentFacilityId": trip.get("originFacilityId"),
		"updatedAt": utcnow(),
	}
	flagged_statuses = {
		LoadUnitStatus.DAMAGED.value,
		LoadUnitStatus.EXCEPTION_HOLD.value,
		LoadUnitStatus.MISSING.value,
	}
	if result_status == HandlingEventResultStatus.SUCCESS.value and load_unit.get("currentStatus") not in flagged_statuses:
		updates["currentStatus"] = LoadUnitStatus.LOADED.value
	db.load_units.update_one({"_id": load_unit["_id"]}, {"$set": updates})
	log_audit(
		action="load_unit.load_scan_applied",
		entity_type="LoadUnit",
		entity_id=str(load_unit["_id"]),
		details={
			"loadUnitCode": load_unit.get("loadUnitCode"),
			"tripId": str(trip.get("_id")),
			"tripCode": trip.get("tripCode"),
			"resultStatus": result_status,
			"currentFacilityId": str(trip.get("originFacilityId") or "") or None,
			"currentStatus": updates.get("currentStatus") or load_unit.get("currentStatus"),
		},
	)


def _refresh_unload_session_scan_count(session: dict) -> int:
	db = get_db()
	accepted_load_unit_ids = set()
	for event in db.handling_events.find(
		{
			"tripId": session.get("tripId"),
			"eventType": HandlingEventType.LOAD_UNIT_UNLOADED.value,
			"eventAt": {"$gte": session.get("startedAt")},
		}
	):
		if str(event.get("notes") or "").startswith("Accepted unload scan") and event.get("loadUnitId"):
			accepted_load_unit_ids.add(event.get("loadUnitId"))
	scanned_count = len(accepted_load_unit_ids)
	db.unload_sessions.update_one(
		{"_id": session["_id"]},
		{"$set": {"scannedLoadUnitCount": scanned_count, "updatedAt": utcnow()}},
	)
	session["scannedLoadUnitCount"] = scanned_count
	return scanned_count


def _refresh_load_session_scan_count(session: dict) -> int:
	db = get_db()
	accepted_load_unit_ids = set()
	for event in db.handling_events.find(
		{
			"tripId": session.get("tripId"),
			"eventType": HandlingEventType.LOAD_UNIT_LOADED.value,
			"eventAt": {"$gte": session.get("startedAt")},
		}
	):
		if str(event.get("notes") or "").startswith("Accepted load scan") and event.get("loadUnitId"):
			accepted_load_unit_ids.add(event.get("loadUnitId"))
	scanned_count = len(accepted_load_unit_ids)
	db.load_sessions.update_one(
		{"_id": session["_id"]},
		{"$set": {"scannedLoadUnitCount": scanned_count, "updatedAt": utcnow()}},
	)
	session["scannedLoadUnitCount"] = scanned_count
	return scanned_count


def _update_trip_actual_unload_count(trip: dict, scanned_count: int) -> None:
	db = get_db()
	db.trips.update_one(
		{"_id": trip["_id"]},
		{"$set": {"actualLoadUnits": scanned_count, "updatedAt": utcnow()}},
	)


def _sync_reconciliation_from_unload_progress(trip: dict, progress: dict, user_id=None) -> None:
	expected_count = progress.get("expected_count")
	actual_count = progress.get("scanned_unique_count")
	data = {
		"reconciliationStatus": ReconciliationStatus.RECONCILED.value,
		"expectedLoadUnits": expected_count if expected_count is not None else "",
		"actualLoadUnits": actual_count if actual_count is not None else "",
		"expectedParcelCount": trip.get("plannedParcelCount") if trip.get("plannedParcelCount") is not None else "",
		"actualParcelCount": trip.get("actualParcelCount") if trip.get("actualParcelCount") is not None else "",
		"discrepancyType": "",
		"notes": "Unload scan completion sync.",
	}
	if expected_count is not None and actual_count is not None and expected_count != actual_count:
		data["reconciliationStatus"] = ReconciliationStatus.DISCREPANCY_FOUND.value
		data["discrepancyType"] = (
			ReconciliationDiscrepancyType.MISSING_LOAD_UNITS.value
			if actual_count < expected_count
			else ReconciliationDiscrepancyType.EXTRA_LOAD_UNITS.value
		)
		data["notes"] = f"Unload scan completed with expected {expected_count} and actual {actual_count} load units."
	upsert_trip_reconciliation(str(trip["_id"]), data, user_id=user_id)


def _sync_execution_check_from_load_progress(trip: dict, progress: dict, user_id=None) -> None:
	existing = get_trip_execution_check(str(trip.get("_id")), build_default=True)
	form_data = get_execution_check_form_data(trip, existing)
	load_status = LoadCompletenessStatus.COMPLETE.value
	manifest_status = ManifestClosureStatus.CLOSED.value
	if progress.get("has_discrepancy"):
		load_status = LoadCompletenessStatus.DISCREPANCY.value
		manifest_status = ManifestClosureStatus.IN_PROGRESS.value
	if existing and existing.get("manifestClosureStatus") == ManifestClosureStatus.CLOSED.value and not progress.get("has_discrepancy"):
		manifest_status = ManifestClosureStatus.CLOSED.value
	upsert_trip_execution_check(
		str(trip.get("_id")),
		{
			"manifestClosureStatus": manifest_status,
			"loadCompletenessStatus": load_status,
			"vehicleReady": "on" if form_data.get("vehicleReady") else "",
			"driverReady": "on" if form_data.get("driverReady") else "",
			"gateReady": "on" if form_data.get("gateReady") else "",
			"documentsReady": "on" if form_data.get("documentsReady") else "",
			"sealApplied": "on" if form_data.get("sealApplied") else "",
			"notes": "Load scan completion sync.",
			**{f"check_{code}": ("on" if form_data.get(f"check_{code}") else "") for code, _ in EXECUTION_CHECK_ITEM_DEFS},
			**{f"checkNote_{code}": (form_data.get(f"checkNote_{code}") or "") for code, _ in EXECUTION_CHECK_ITEM_DEFS},
		},
		user_id=user_id,
	)


def _record_unload_handling_event(
	trip: dict,
	load_unit: dict | None,
	gate_id: ObjectId | None,
	operator_data: dict,
	event_type: str,
	result_status: str,
	notes: str,
	user_id=None,
	scanned_code: str | None = None,
) -> str:
	event_at = utcnow()
	return create_handling_event(
		{
			"eventCode": _generate_handling_event_code(),
			"eventType": event_type,
			"facilityId": str(trip.get("destinationFacilityId") or trip.get("originFacilityId") or ""),
			"tripId": str(trip.get("_id")),
			"loadUnitId": str(load_unit.get("_id")) if load_unit else "",
			"gateId": str(gate_id) if gate_id else "",
			"chuteId": "",
			"operatorName": (operator_data.get("operatorName") or "").strip(),
			"operatorCode": (operator_data.get("operatorCode") or "").strip(),
			"deviceCode": (operator_data.get("deviceCode") or "").strip(),
			"scannedCode": scanned_code or (load_unit.get("loadUnitCode") if load_unit else ""),
			"eventAt": event_at,
			"resultStatus": result_status,
			"notes": notes,
		},
		user_id=user_id,
	)


def _record_load_handling_event(
	trip: dict,
	load_unit: dict | None,
	gate_id: ObjectId | None,
	operator_data: dict,
	event_type: str,
	result_status: str,
	notes: str,
	user_id=None,
	scanned_code: str | None = None,
) -> str:
	event_at = utcnow()
	return create_handling_event(
		{
			"eventCode": _generate_handling_event_code(),
			"eventType": event_type,
			"facilityId": str(trip.get("originFacilityId") or trip.get("destinationFacilityId") or ""),
			"tripId": str(trip.get("_id")),
			"loadUnitId": str(load_unit.get("_id")) if load_unit else "",
			"gateId": str(gate_id) if gate_id else "",
			"chuteId": "",
			"operatorName": (operator_data.get("operatorName") or "").strip(),
			"operatorCode": (operator_data.get("operatorCode") or "").strip(),
			"deviceCode": (operator_data.get("deviceCode") or "").strip(),
			"scannedCode": scanned_code or (load_unit.get("loadUnitCode") if load_unit else ""),
			"eventAt": event_at,
			"resultStatus": result_status,
			"notes": notes,
		},
		user_id=user_id,
	)


def _record_exception_overflow_handling_event(
	trip: dict | None,
	load_unit: dict | None,
	overflow_bin: dict | None,
	operator_data: dict,
	event_type: str,
	result_status: str,
	reason: str,
	notes: str,
	user_id=None,
	scanned_code: str | None = None,
) -> str:
	facility_id = _resolve_exception_overflow_facility_id(load_unit, trip)
	trip_ref = trip or (dispatch_svc.get_trip(str(load_unit.get("tripId"))) if load_unit and load_unit.get("tripId") else None)
	full_notes = f"reason={reason}; {notes}" if reason else notes
	if overflow_bin and overflow_bin.get("binCode"):
		full_notes = f"{full_notes}; overflowBin={overflow_bin.get('binCode')}"
	return create_handling_event(
		{
			"eventCode": _generate_handling_event_code(),
			"eventType": event_type,
			"facilityId": str(facility_id or ""),
			"tripId": str(trip_ref.get("_id")) if trip_ref else "",
			"loadUnitId": str(load_unit.get("_id")) if load_unit else "",
			"gateId": "",
			"chuteId": "",
			"operatorName": (operator_data.get("operatorName") or "").strip(),
			"operatorCode": (operator_data.get("operatorCode") or "").strip(),
			"deviceCode": (operator_data.get("deviceCode") or "").strip(),
			"scannedCode": scanned_code or (load_unit.get("loadUnitCode") if load_unit else ""),
			"eventAt": utcnow(),
			"resultStatus": result_status,
			"notes": full_notes,
		},
		user_id=user_id,
	)


def _resolve_exception_overflow_facility_id(load_unit: dict | None, trip: dict | None) -> ObjectId | None:
	if load_unit and load_unit.get("currentFacilityId"):
		return load_unit.get("currentFacilityId")
	if load_unit and load_unit.get("originFacilityId"):
		return load_unit.get("originFacilityId")
	if load_unit and load_unit.get("destinationFacilityId"):
		return load_unit.get("destinationFacilityId")
	if trip and trip.get("originFacilityId"):
		return trip.get("originFacilityId")
	if trip and trip.get("destinationFacilityId"):
		return trip.get("destinationFacilityId")
	return None


def _generate_handling_event_code() -> str:
	return f"HE-{str(ObjectId()).upper()}"


def _generate_exception_case_code() -> str:
	return f"EXC-UNLOAD-{str(ObjectId()).upper()}"


def _generate_load_exception_case_code() -> str:
	return f"EXC-LOAD-{str(ObjectId()).upper()}"


def _attach_handling_event_refs(events: list) -> None:
	if not events:
		return
	db = get_db()
	facility_ids = {event.get("facilityId") for event in events if event.get("facilityId")}
	trip_ids = {event.get("tripId") for event in events if event.get("tripId")}
	load_unit_ids = {event.get("loadUnitId") for event in events if event.get("loadUnitId")}
	gate_ids = {event.get("gateId") for event in events if event.get("gateId")}
	chute_ids = {event.get("chuteId") for event in events if event.get("chuteId")}

	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
	} if facility_ids else {}
	trips = {
		trip["_id"]: trip
		for trip in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1, "status": 1})
	} if trip_ids else {}
	load_units = {
		load_unit["_id"]: load_unit
		for load_unit in db.load_units.find({"_id": {"$in": list(load_unit_ids)}}, {"loadUnitCode": 1, "loadUnitType": 1, "currentStatus": 1})
	} if load_unit_ids else {}
	gates = {
		gate["_id"]: gate
		for gate in db.gates.find({"_id": {"$in": list(gate_ids)}}, {"gateCode": 1, "gateType": 1, "facilityId": 1})
	} if gate_ids else {}
	chutes = {
		chute["_id"]: chute
		for chute in db.chutes.find({"_id": {"$in": list(chute_ids)}}, {"chuteCode": 1, "facilityId": 1})
	} if chute_ids else {}

	for event in events:
		event["_facility"] = facilities.get(event.get("facilityId"))
		event["_trip"] = trips.get(event.get("tripId"))
		event["_loadUnit"] = load_units.get(event.get("loadUnitId"))
		event["_gate"] = gates.get(event.get("gateId"))
		event["_chute"] = chutes.get(event.get("chuteId"))


def _attach_overflow_bin_refs(bins: list) -> None:
	if not bins:
		return
	db = get_db()
	facility_ids = {item.get("facilityId") for item in bins if item.get("facilityId")}
	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
	} if facility_ids else {}
	for item in bins:
		item["_facility"] = facilities.get(item.get("facilityId"))


def _validate_and_normalize_handling_event_data(data: dict) -> dict:
	event_code = (data.get("eventCode") or "").strip().upper()
	event_type = (data.get("eventType") or "").strip().upper()
	result_status = (data.get("resultStatus") or "").strip().upper()
	event_at = _parse_optional_dt(data.get("eventAt"))

	if not event_code:
		raise ValidationError("eventCode is required.")
	if event_type not in {value.value for value in HandlingEventType}:
		raise ValidationError("Invalid eventType.")
	if result_status not in {value.value for value in HandlingEventResultStatus}:
		raise ValidationError("Invalid resultStatus.")
	if event_at is None:
		raise ValidationError("eventAt is required and must be a valid datetime.")

	facility_id = _parse_optional_object_id(data.get("facilityId"), "facilityId")
	trip_id = _parse_optional_object_id(data.get("tripId"), "tripId")
	load_unit_id = _parse_optional_object_id(data.get("loadUnitId"), "loadUnitId")
	gate_id = _parse_optional_object_id(data.get("gateId"), "gateId")
	chute_id = _parse_optional_object_id(data.get("chuteId"), "chuteId")

	if not any([facility_id, trip_id, load_unit_id]):
		raise ValidationError("At least one operational reference is required: facilityId, tripId, or loadUnitId.")

	db = get_db()
	_ensure_indexes(db)

	facility = None
	trip = None
	load_unit = None
	gate = None
	chute = None

	if facility_id:
		facility = db.facilities.find_one({"_id": facility_id})
		if facility is None:
			raise ValidationError("facilityId does not reference an existing Facility.")
	if trip_id:
		trip = db.trips.find_one({"_id": trip_id})
		if trip is None:
			raise ValidationError("tripId does not reference an existing Trip.")
	if load_unit_id:
		load_unit = db.load_units.find_one({"_id": load_unit_id})
		if load_unit is None:
			raise ValidationError("loadUnitId does not reference an existing Load Unit.")
	if gate_id:
		gate = db.gates.find_one({"_id": gate_id})
		if gate is None:
			raise ValidationError("gateId does not reference an existing Gate.")
	if chute_id:
		chute = db.chutes.find_one({"_id": chute_id})
		if chute is None:
			raise ValidationError("chuteId does not reference an existing Chute.")

	if trip and load_unit:
		trip_ref = load_unit.get("tripId")
		if trip_ref and trip_ref != trip_id:
			raise ValidationError("When both tripId and loadUnitId are provided, the Load Unit must belong to the selected Trip.")

	if gate and facility_id and gate.get("facilityId") and gate.get("facilityId") != facility_id:
		raise ValidationError("gateId must belong to facilityId when both are provided.")
	if chute and facility_id and chute.get("facilityId") and chute.get("facilityId") != facility_id:
		raise ValidationError("chuteId must belong to facilityId when both are provided.")

	return {
		"eventCode": event_code,
		"eventType": event_type,
		"facilityId": facility_id,
		"tripId": trip_id,
		"loadUnitId": load_unit_id,
		"gateId": gate_id,
		"chuteId": chute_id,
		"operatorName": (data.get("operatorName") or "").strip() or None,
		"operatorCode": (data.get("operatorCode") or "").strip() or None,
		"deviceCode": (data.get("deviceCode") or "").strip() or None,
		"scannedCode": (data.get("scannedCode") or "").strip() or None,
		"eventAt": event_at,
		"resultStatus": result_status,
		"notes": (data.get("notes") or "").strip() or None,
	}


def _attach_trip_execution_meta(checks: list) -> None:
	if not checks:
		return
	for check in checks:
		readiness_status, reasons = _derive_trip_readiness_status(check)
		check["_readinessReasons"] = reasons
		check.setdefault("readinessStatus", readiness_status)


def _build_default_execution_check(trip: dict) -> dict:
	gate_assignment = get_outbound_gate_assignment_for_trip(str(trip.get("_id")))
	default = {
		"tripId": trip.get("_id"),
		"readinessStatus": TripReadinessStatus.NOT_READY.value,
		"checkItems": _default_check_items(),
		"manifestClosureStatus": ManifestClosureStatus.NOT_STARTED.value,
		"loadCompletenessStatus": LoadCompletenessStatus.NOT_STARTED.value,
		"vehicleReady": bool(trip.get("assignedVehicleCode")),
		"driverReady": bool(trip.get("driverName")),
		"gateReady": bool(gate_assignment),
		"documentsReady": False,
		"sealApplied": False,
		"notes": None,
		"checkedBy": None,
		"checkedAt": None,
	}
	readiness_status, reasons = _derive_trip_readiness_status(default)
	default["readinessStatus"] = readiness_status
	default["_readinessReasons"] = reasons
	return default


def _default_check_items() -> list:
	items = []
	for code, label in EXECUTION_CHECK_ITEM_DEFS:
		items.append({"code": code, "label": label, "status": "PENDING", "notes": None})
	return items


def _validate_trip_execution_check_data(trip: dict, data: dict) -> dict:
	manifest_status = (data.get("manifestClosureStatus") or "").strip().upper()
	load_status = (data.get("loadCompletenessStatus") or "").strip().upper()
	if manifest_status not in {value.value for value in ManifestClosureStatus}:
		raise ValidationError("Invalid manifestClosureStatus.")
	if load_status not in {value.value for value in LoadCompletenessStatus}:
		raise ValidationError("Invalid loadCompletenessStatus.")

	check_items = _normalize_check_items(data)
	doc = {
		"tripId": trip.get("_id"),
		"readinessStatus": TripReadinessStatus.NOT_READY.value,
		"checkItems": check_items,
		"manifestClosureStatus": manifest_status,
		"loadCompletenessStatus": load_status,
		"vehicleReady": _parse_bool(data.get("vehicleReady")),
		"driverReady": _parse_bool(data.get("driverReady")),
		"gateReady": _parse_bool(data.get("gateReady")),
		"documentsReady": _parse_bool(data.get("documentsReady")),
		"sealApplied": _parse_bool(data.get("sealApplied")),
		"notes": (data.get("notes") or "").strip() or None,
		"checkedBy": (data.get("checkedBy") or "").strip() or None,
		"checkedAt": utcnow(),
	}
	return doc


def _normalize_check_items(data: dict) -> list:
	items = []
	for code, label in EXECUTION_CHECK_ITEM_DEFS:
		is_done = _parse_bool(data.get(f"check_{code}"))
		items.append(
			{
				"code": code,
				"label": label,
				"status": "DONE" if is_done else "PENDING",
				"notes": (data.get(f"checkNote_{code}") or "").strip() or None,
			}
		)
	return items


def _derive_trip_readiness_status(check: dict) -> tuple[str, list[str]]:
	reasons = []
	if not check.get("vehicleReady"):
		reasons.append("Vehicle not ready")
	if not check.get("driverReady"):
		reasons.append("Driver not ready")
	if not check.get("gateReady"):
		reasons.append("Gate not ready")
	if check.get("manifestClosureStatus") != ManifestClosureStatus.CLOSED.value:
		reasons.append("Manifest not closed")
	if check.get("loadCompletenessStatus") != LoadCompletenessStatus.COMPLETE.value:
		reasons.append("Load not complete")
	if check.get("loadCompletenessStatus") == LoadCompletenessStatus.DISCREPANCY.value:
		reasons.append("Load discrepancy")

	if check.get("loadCompletenessStatus") == LoadCompletenessStatus.DISCREPANCY.value:
		return TripReadinessStatus.BLOCKED.value, reasons
	if not reasons:
		return TripReadinessStatus.READY_FOR_DISPATCH.value, []
	if any(
		[
			check.get("vehicleReady"),
			check.get("driverReady"),
			check.get("gateReady"),
			check.get("documentsReady"),
			check.get("sealApplied"),
			check.get("manifestClosureStatus") != ManifestClosureStatus.NOT_STARTED.value,
			check.get("loadCompletenessStatus") != LoadCompletenessStatus.NOT_STARTED.value,
		]
	):
		return TripReadinessStatus.PARTIALLY_READY.value, reasons
	return TripReadinessStatus.NOT_READY.value, reasons


def _parse_bool(value) -> bool:
	if isinstance(value, bool):
		return value
	if value is None:
		return False
	return str(value).strip().lower() in {"1", "true", "yes", "on"}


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


def _attach_gate_facilities(gates: list) -> None:
	if not gates:
		return
	db = get_db()
	facility_ids = {gate.get("facilityId") for gate in gates if gate.get("facilityId")}
	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1, "city": 1})
	} if facility_ids else {}
	for gate in gates:
		gate["_facility"] = facilities.get(gate.get("facilityId"))


def _attach_sort_plan_facilities(plans: list) -> None:
	if not plans:
		return
	db = get_db()
	facility_ids = {plan.get("facilityId") for plan in plans if plan.get("facilityId")}
	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1, "city": 1})
	} if facility_ids else {}
	for plan in plans:
		plan["_facility"] = facilities.get(plan.get("facilityId"))


def _attach_assignment_counts(plans: list) -> None:
	if not plans:
		return
	db = get_db()
	plan_ids = [plan.get("_id") for plan in plans if plan.get("_id")]
	pipeline = [
		{"$match": {"sortPlanId": {"$in": plan_ids}}},
		{"$group": {"_id": "$sortPlanId", "count": {"$sum": 1}}},
	]
	counts = {row["_id"]: row["count"] for row in db.chute_assignments.aggregate(pipeline)} if plan_ids else {}
	for plan in plans:
		plan["_assignmentCount"] = counts.get(plan.get("_id"), 0)


def _attach_chute_facilities(chutes: list) -> None:
	if not chutes:
		return
	db = get_db()
	facility_ids = {chute.get("facilityId") for chute in chutes if chute.get("facilityId")}
	facilities = {
		facility["_id"]: facility
		for facility in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1, "city": 1})
	} if facility_ids else {}
	for chute in chutes:
		chute["_facility"] = facilities.get(chute.get("facilityId"))


def _attach_chute_assignments(assignments: list) -> None:
	if not assignments:
		return
	db = get_db()
	sort_plan_ids = {assignment.get("sortPlanId") for assignment in assignments if assignment.get("sortPlanId")}
	chute_ids = {assignment.get("chuteId") for assignment in assignments if assignment.get("chuteId")}
	plans = {
		plan["_id"]: plan
		for plan in db.sort_plans.find({"_id": {"$in": list(sort_plan_ids)}}, {"sortPlanCode": 1, "facilityId": 1, "businessDate": 1, "status": 1})
	} if sort_plan_ids else {}
	chutes = {
		chute["_id"]: chute
		for chute in db.chutes.find({"_id": {"$in": list(chute_ids)}})
	} if chute_ids else {}
	if plans:
		_attach_sort_plan_facilities(list(plans.values()))
	if chutes:
		_attach_chute_facilities(list(chutes.values()))

	facility_ref_ids = set()
	lane_ref_ids = set()
	trip_ref_ids = set()
	for assignment in assignments:
		ref_id = assignment.get("sortDestinationRefId")
		if not ref_id:
			continue
		destination_type = assignment.get("sortDestinationType")
		try:
			oid = ObjectId(ref_id)
		except (InvalidId, TypeError):
			continue
		if destination_type == ChuteAssignmentDestinationType.FACILITY.value:
			facility_ref_ids.add(oid)
		elif destination_type == ChuteAssignmentDestinationType.LANE.value:
			lane_ref_ids.add(oid)
		elif destination_type == ChuteAssignmentDestinationType.TRIP.value:
			trip_ref_ids.add(oid)

	facility_map = {
		item["_id"]: item
		for item in db.facilities.find({"_id": {"$in": list(facility_ref_ids)}}, {"facilityCode": 1, "name": 1})
	} if facility_ref_ids else {}
	lane_map = {
		item["_id"]: item
		for item in db.lanes.find({"_id": {"$in": list(lane_ref_ids)}}, {"laneCode": 1})
	} if lane_ref_ids else {}
	trip_map = {
		item["_id"]: item
		for item in db.trips.find({"_id": {"$in": list(trip_ref_ids)}}, {"tripCode": 1})
	} if trip_ref_ids else {}

	for assignment in assignments:
		assignment["_sortPlan"] = plans.get(assignment.get("sortPlanId"))
		assignment["_chute"] = chutes.get(assignment.get("chuteId"))
		assignment["_destinationResolvedLabel"] = _resolve_destination_label(assignment, facility_map, lane_map, trip_map)


def _resolve_destination_label(assignment: dict, facility_map: dict, lane_map: dict, trip_map: dict) -> str:
	destination_type = assignment.get("sortDestinationType")
	label = assignment.get("sortDestinationLabel")
	ref_id = assignment.get("sortDestinationRefId")
	if destination_type == ChuteAssignmentDestinationType.FACILITY.value and ref_id:
		try:
			facility = facility_map.get(ObjectId(ref_id))
		except (InvalidId, TypeError):
			facility = None
		if facility:
			return f"{facility.get('facilityCode')} - {facility.get('name') or ''}".strip(" -")
	if destination_type == ChuteAssignmentDestinationType.LANE.value and ref_id:
		try:
			lane = lane_map.get(ObjectId(ref_id))
		except (InvalidId, TypeError):
			lane = None
		if lane:
			return lane.get("laneCode") or (label or "")
	if destination_type == ChuteAssignmentDestinationType.TRIP.value and ref_id:
		try:
			trip = trip_map.get(ObjectId(ref_id))
		except (InvalidId, TypeError):
			trip = None
		if trip:
			return trip.get("tripCode") or (label or "")
	if label:
		return label
	if ref_id:
		return ref_id
	return "—"


def _validate_gate_data(data: dict) -> dict:
	gate_code = (data.get("gateCode") or "").strip().upper()
	facility_id = (data.get("facilityId") or "").strip()
	gate_type = (data.get("gateType") or "").strip().upper()
	status = (data.get("status") or "").strip().upper()
	if not gate_code:
		raise ValidationError("gateCode is required.")
	if not facility_id:
		raise ValidationError("facilityId is required.")
	if not gate_type:
		raise ValidationError("gateType is required.")
	if not status:
		raise ValidationError("status is required.")
	if gate_type not in {value.value for value in GateType}:
		raise ValidationError("Invalid gateType.")
	if status not in {value.value for value in GateStatus}:
		raise ValidationError("Invalid gate status.")
	# Facility validation via direct DB lookup to avoid importing unrelated services here.
	db = get_db()
	try:
		facility_oid = ObjectId(facility_id)
	except (InvalidId, TypeError):
		raise ValidationError("facilityId is invalid.")
	if db.facilities.find_one({"_id": facility_oid}) is None:
		raise ValidationError("Facility not found.")
	return {
		"gateCode": gate_code,
		"facilityId": facility_id,
		"gateType": gate_type,
		"zone": (data.get("zone") or "").strip() or None,
		"status": status,
		"supportsSorterFeed": bool(data.get("supportsSorterFeed")),
		"isActive": bool(data.get("isActive")),
	}


def _validate_sort_plan_data(data: dict) -> dict:
	sort_plan_code = (data.get("sortPlanCode") or "").strip().upper()
	facility_id = (data.get("facilityId") or "").strip()
	business_date_raw = (data.get("businessDate") or "").strip()
	status = (data.get("status") or "").strip().upper()
	if not sort_plan_code:
		raise ValidationError("sortPlanCode is required.")
	if not facility_id:
		raise ValidationError("facilityId is required.")
	if not business_date_raw:
		raise ValidationError("businessDate is required.")
	if status not in {value.value for value in SortPlanStatus}:
		raise ValidationError("Invalid sort plan status.")
	business_date = _parse_business_date(business_date_raw)
	if business_date is None:
		raise ValidationError("businessDate must use YYYY-MM-DD format.")

	db = get_db()
	try:
		facility_oid = ObjectId(facility_id)
	except (InvalidId, TypeError):
		raise ValidationError("facilityId is invalid.")
	if db.facilities.find_one({"_id": facility_oid}) is None:
		raise ValidationError("Facility not found.")

	planned_start = _parse_optional_dt(data.get("plannedStartAt"))
	planned_end = _parse_optional_dt(data.get("plannedEndAt"))
	actual_start = _parse_optional_dt(data.get("actualStartAt"))
	actual_end = _parse_optional_dt(data.get("actualEndAt"))
	if planned_start and planned_end and planned_end <= planned_start:
		raise ValidationError("plannedEndAt must be later than plannedStartAt.")
	if actual_start and actual_end and actual_end <= actual_start:
		raise ValidationError("actualEndAt must be later than actualStartAt.")

	return {
		"sortPlanCode": sort_plan_code,
		"facilityId": facility_id,
		"businessDate": business_date,
		"sortWaveCode": (data.get("sortWaveCode") or "").strip().upper() or None,
		"status": status,
		"plannedStartAt": planned_start,
		"plannedEndAt": planned_end,
		"actualStartAt": actual_start,
		"actualEndAt": actual_end,
		"notes": (data.get("notes") or "").strip() or None,
	}


def _validate_chute_data(data: dict) -> dict:
	chute_code = (data.get("chuteCode") or "").strip().upper()
	facility_id = (data.get("facilityId") or "").strip()
	status = (data.get("status") or "").strip().upper()
	if not chute_code:
		raise ValidationError("chuteCode is required.")
	if not facility_id:
		raise ValidationError("facilityId is required.")
	if status not in {value.value for value in ChuteStatus}:
		raise ValidationError("Invalid chute status.")
	try:
		max_capacity = int(data.get("maxCapacityPerHour") or 0)
	except (TypeError, ValueError):
		raise ValidationError("maxCapacityPerHour must be a whole number.")
	if max_capacity < 0:
		raise ValidationError("maxCapacityPerHour cannot be negative.")

	db = get_db()
	try:
		facility_oid = ObjectId(facility_id)
	except (InvalidId, TypeError):
		raise ValidationError("facilityId is invalid.")
	if db.facilities.find_one({"_id": facility_oid}) is None:
		raise ValidationError("Facility not found.")

	return {
		"chuteCode": chute_code,
		"facilityId": facility_id,
		"sorterZone": (data.get("sorterZone") or "").strip() or None,
		"sorterName": (data.get("sorterName") or "").strip() or None,
		"status": status,
		"maxCapacityPerHour": max_capacity,
		"isActive": bool(data.get("isActive")),
	}


def _validate_chute_assignment_data(data: dict, current_assignment_id: str | None = None) -> dict:
	sort_plan_id = (data.get("sortPlanId") or "").strip()
	chute_id = (data.get("chuteId") or "").strip()
	destination_type = (data.get("sortDestinationType") or "").strip().upper()
	status = (data.get("status") or "").strip().upper()
	service_strategy = (data.get("serviceStrategy") or "").strip().upper()
	ref_id = (data.get("sortDestinationRefId") or "").strip() or None
	label = (data.get("sortDestinationLabel") or "").strip() or None
	if not sort_plan_id:
		raise ValidationError("sortPlanId is required.")
	if not chute_id:
		raise ValidationError("chuteId is required.")
	if destination_type not in {value.value for value in ChuteAssignmentDestinationType}:
		raise ValidationError("Invalid sortDestinationType.")
	if status not in {value.value for value in ChuteAssignmentStatus}:
		raise ValidationError("Invalid chute assignment status.")
	if service_strategy not in {value.value for value in ServiceStrategy}:
		raise ValidationError("Invalid serviceStrategy.")

	sort_plan = get_sort_plan(sort_plan_id)
	if sort_plan is None:
		raise ValidationError("Sort plan not found.")
	chute = get_chute(chute_id)
	if chute is None:
		raise ValidationError("Chute not found.")
	if str(sort_plan.get("facilityId")) != str(chute.get("facilityId")):
		raise ValidationError("Chute and sort plan must belong to the same facility.")
	if not chute.get("isActive"):
		raise ValidationError("Inactive chutes cannot be assigned.")
	if chute.get("status") in {ChuteStatus.BLOCKED.value, ChuteStatus.MAINTENANCE.value}:
		raise ValidationError("Chutes in BLOCKED or MAINTENANCE state cannot be assigned.")

	db = get_db()
	try:
		sort_plan_oid = ObjectId(sort_plan_id)
		chute_oid = ObjectId(chute_id)
	except (InvalidId, TypeError):
		raise ValidationError("Sort plan or chute identifier is invalid.")

	if destination_type == ChuteAssignmentDestinationType.FACILITY.value:
		if not ref_id:
			raise ValidationError("sortDestinationRefId is required for FACILITY destinations.")
		try:
			ref_oid = ObjectId(ref_id)
		except (InvalidId, TypeError):
			raise ValidationError("Invalid facility destination reference.")
		if db.facilities.find_one({"_id": ref_oid}) is None:
			raise ValidationError("Referenced facility destination does not exist.")
	elif destination_type == ChuteAssignmentDestinationType.LANE.value:
		if not ref_id:
			raise ValidationError("sortDestinationRefId is required for LANE destinations.")
		try:
			ref_oid = ObjectId(ref_id)
		except (InvalidId, TypeError):
			raise ValidationError("Invalid lane destination reference.")
		if db.lanes.find_one({"_id": ref_oid}) is None:
			raise ValidationError("Referenced lane destination does not exist.")
	elif destination_type == ChuteAssignmentDestinationType.TRIP.value:
		if not ref_id:
			raise ValidationError("sortDestinationRefId is required for TRIP destinations.")
		try:
			ref_oid = ObjectId(ref_id)
		except (InvalidId, TypeError):
			raise ValidationError("Invalid trip destination reference.")
		if db.trips.find_one({"_id": ref_oid}) is None:
			raise ValidationError("Referenced trip destination does not exist.")
	elif destination_type in {ChuteAssignmentDestinationType.OVERFLOW.value, ChuteAssignmentDestinationType.MANUAL_BIN.value}:
		if not label:
			raise ValidationError("sortDestinationLabel is required for OVERFLOW and MANUAL_BIN.")

	planned_volume = _parse_optional_int(data.get("plannedVolume"), "plannedVolume")
	actual_volume = _parse_optional_int(data.get("actualVolume"), "actualVolume")
	try:
		priority = int(data.get("priority") or 0)
	except (TypeError, ValueError):
		raise ValidationError("priority must be a whole number.")

	conflict_query = {
		"sortPlanId": sort_plan_oid,
		"chuteId": chute_oid,
		"status": {"$in": list(CHUTE_ASSIGNMENT_ACTIVE_STATUSES)},
	}
	if current_assignment_id:
		conflict_query["_id"] = {"$ne": ObjectId(current_assignment_id)}
	conflict = db.chute_assignments.find_one(conflict_query)
	if conflict and status in CHUTE_ASSIGNMENT_ACTIVE_STATUSES:
		raise ValidationError("A PLANNED or ACTIVE assignment already exists for this chute in the selected sort plan.")

	return {
		"sortPlanId": sort_plan_id,
		"chuteId": chute_id,
		"sortDestinationType": destination_type,
		"sortDestinationRefId": ref_id,
		"sortDestinationLabel": label,
		"serviceStrategy": service_strategy,
		"plannedVolume": planned_volume,
		"actualVolume": actual_volume,
		"priority": priority,
		"status": status,
		"notes": (data.get("notes") or "").strip() or None,
	}


def _parse_business_date(value):
	if value in (None, ""):
		return None
	from datetime import date, datetime
	if isinstance(value, datetime):
		return value.replace(hour=0, minute=0, second=0, microsecond=0)
	if isinstance(value, date):
		return datetime(value.year, value.month, value.day)
	raw = str(value).strip()
	try:
		return datetime.strptime(raw, "%Y-%m-%d")
	except ValueError:
		return None


def _validate_gate_assignment_data(data: dict, current_assignment_id: str | None = None) -> dict:
	trip_id = (data.get("tripId") or "").strip()
	gate_id = (data.get("gateId") or "").strip()
	assignment_type = (data.get("assignmentType") or "").strip().upper()
	status = (data.get("status") or "").strip().upper()
	if not trip_id:
		raise ValidationError("tripId is required.")
	if not gate_id:
		raise ValidationError("gateId is required.")
	if assignment_type not in {value.value for value in GateAssignmentType}:
		raise ValidationError("Invalid assignmentType.")
	if status not in {value.value for value in GateAssignmentStatus}:
		raise ValidationError("Invalid gate assignment status.")
	trip = dispatch_svc.get_trip(trip_id)
	if trip is None:
		raise ValidationError("Trip not found.")
	gate = get_gate(gate_id)
	if gate is None:
		raise ValidationError("Gate not found.")
	if not gate.get("isActive"):
		raise ValidationError("Inactive gates cannot be assigned.")
	if gate.get("status") in {GateStatus.MAINTENANCE.value, GateStatus.BLOCKED.value}:
		raise ValidationError("Gates in MAINTENANCE or BLOCKED state cannot be assigned.")
	if assignment_type == GateAssignmentType.OUTBOUND.value:
		if gate.get("gateType") not in {GateType.OUTBOUND.value, GateType.MIXED.value}:
			raise ValidationError("Outbound assignments require an OUTBOUND or MIXED gate.")
		if str(gate.get("facilityId")) != str(trip.get("originFacilityId")):
			raise ValidationError("Outbound gates must belong to the trip origin facility.")

	planned_start = _parse_optional_dt(data.get("plannedStartAt"))
	planned_end = _parse_optional_dt(data.get("plannedEndAt"))
	actual_start = _parse_optional_dt(data.get("actualStartAt"))
	actual_end = _parse_optional_dt(data.get("actualEndAt"))
	if planned_start and planned_end and planned_end <= planned_start:
		raise ValidationError("plannedEndAt must be later than plannedStartAt.")
	if actual_start and actual_end and actual_end <= actual_start:
		raise ValidationError("actualEndAt must be later than actualStartAt.")

	db = get_db()
	_ensure_indexes(db)
	try:
		trip_oid = ObjectId(trip_id)
		gate_oid = ObjectId(gate_id)
	except (InvalidId, TypeError):
		raise ValidationError("Trip or gate identifier is invalid.")

	active_trip_conflict = db.gate_assignments.find_one({
		"tripId": trip_oid,
		"assignmentType": assignment_type,
		"status": GateAssignmentStatus.ACTIVE.value,
		"_id": {"$ne": ObjectId(current_assignment_id)} if current_assignment_id else {"$exists": True},
	})
	if active_trip_conflict and status == GateAssignmentStatus.ACTIVE.value:
		raise ValidationError("Only one ACTIVE outbound gate assignment is allowed per trip.")

	if planned_start and planned_end:
		overlap_query = {
			"gateId": gate_oid,
			"status": {"$in": list(ASSIGNMENT_ACTIVE_STATUSES)},
			"plannedStartAt": {"$lt": planned_end},
			"plannedEndAt": {"$gt": planned_start},
		}
		if current_assignment_id:
			overlap_query["_id"] = {"$ne": ObjectId(current_assignment_id)}
		conflict = db.gate_assignments.find_one(overlap_query)
		if conflict:
			raise ValidationError("The selected gate already has an overlapping planned assignment.")

	return {
		"tripId": trip_id,
		"gateId": gate_id,
		"assignmentType": assignment_type,
		"plannedStartAt": planned_start,
		"plannedEndAt": planned_end,
		"actualStartAt": actual_start,
		"actualEndAt": actual_end,
		"status": status,
		"notes": (data.get("notes") or "").strip() or None,
	}


def _validate_overflow_bin_data(data: dict, current_bin_id: str | None = None) -> dict:
	bin_code = (data.get("binCode") or "").strip().upper()
	facility_id = (data.get("facilityId") or "").strip()
	bin_type = (data.get("binType") or "").strip().upper()
	status = (data.get("status") or "").strip().upper()
	notes = (data.get("notes") or "").strip() or None
	if not bin_code:
		raise ValidationError("binCode is required.")
	if not facility_id:
		raise ValidationError("facilityId is required.")
	if bin_type not in {value.value for value in OverflowBinType}:
		raise ValidationError("Invalid overflow bin type.")
	if status not in {value.value for value in OverflowBinStatus}:
		raise ValidationError("Invalid overflow bin status.")
	db = get_db()
	_ensure_indexes(db)
	facility_oid = _parse_optional_object_id(facility_id, "facilityId")
	facility = db.facilities.find_one({"_id": facility_oid}, {"_id": 1})
	if facility is None:
		raise ValidationError("facilityId does not reference an existing Facility.")
	query = {"facilityId": facility_oid, "binCode": bin_code}
	if current_bin_id:
		try:
			query["_id"] = {"$ne": ObjectId(current_bin_id)}
		except (InvalidId, TypeError):
			raise ValidationError("Overflow bin id is invalid.")
	existing = db.overflow_bins.find_one(query, {"_id": 1})
	if existing:
		raise ValidationError("An overflow bin with this code already exists for the facility.")
	return {
		"binCode": bin_code,
		"facilityId": facility_oid,
		"binType": bin_type,
		"status": status,
		"notes": notes,
	}


def _parse_optional_object_id(value, field_name: str) -> ObjectId | None:
	if value in (None, ""):
		return None
	try:
		return ObjectId(str(value).strip())
	except (InvalidId, TypeError, ValueError):
		raise ValidationError(f"{field_name} must be a valid identifier.")


def _parse_date_boundary(value, is_end: bool) -> datetime | None:
	if value in (None, ""):
		return None
	raw = str(value).strip()
	try:
		parsed = datetime.strptime(raw, "%Y-%m-%d")
	except ValueError:
		return None
	if is_end:
		return parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
	return parsed


def _parse_optional_dt(value):
	if value in (None, ""):
		return None
	from datetime import datetime
	if isinstance(value, datetime):
		return value
	raw = str(value).strip()
	try:
		return datetime.fromisoformat(raw.replace("Z", "+00:00"))
	except ValueError:
		pass
	try:
		return datetime.strptime(raw, "%Y-%m-%dT%H:%M")
	except ValueError:
		raise ValidationError("Datetime fields must use a valid datetime value.")

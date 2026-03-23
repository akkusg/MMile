"""Service layer for ExceptionCase operations."""

from datetime import datetime

from bson import ObjectId
from bson.errors import InvalidId

from app.extensions import get_db
from app.common.audit import log_audit
from app.common.enums import (
	ExceptionCaseType,
	ExceptionSeverity,
	ExceptionState,
	DetectedByType,
)
from app.common.utils import utcnow
from app.common.validators import ValidationError, require_fields
from app.network import services as facility_svc
from app.dispatch import services as dispatch_svc
from app.exceptions import models


def list_exception_cases(
	case_type: str | None = None,
	severity: str | None = None,
	status: str | None = None,
	facility_id: str | None = None,
	sort_by: str = "detectedAt",
	sort_dir: str = "desc",
) -> list:
	db = get_db()
	_ensure_indexes(db)

	query = {}
	if case_type:
		query["caseType"] = case_type
	if severity:
		query["severity"] = severity
	if status:
		query["status"] = status
	if facility_id:
		try:
			query["facilityId"] = ObjectId(facility_id)
		except (InvalidId, TypeError):
			return []

	sort_whitelist = {
		"detectedAt": "detectedAt",
		"severity": "severity",
		"status": "status",
		"createdAt": "createdAt",
	}
	sort_field = sort_whitelist.get(sort_by, "detectedAt")
	direction = 1 if str(sort_dir).lower() == "asc" else -1

	cases = list(db.exception_cases.find(query).sort(sort_field, direction))
	_attach_refs(cases)
	return cases


def get_exception_case(case_id: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	try:
		oid = ObjectId(case_id)
	except (InvalidId, TypeError):
		return None
	case = db.exception_cases.find_one({"_id": oid})
	if case:
		_attach_refs([case])
	return case


def get_exception_case_by_code(case_code: str) -> dict | None:
	db = get_db()
	_ensure_indexes(db)
	return db.exception_cases.find_one({"caseCode": case_code})


def create_exception_case(data: dict, user_id=None) -> str:
	_validate_case_data(data, is_update=False)

	case_code = (data.get("caseCode") or "").strip().upper()
	if get_exception_case_by_code(case_code):
		raise ValidationError(f"Case code '{case_code}' is already in use.")

	doc = _build_exception_case_doc(data)
	now = utcnow()
	doc["createdAt"] = now
	doc["updatedAt"] = now

	db = get_db()
	_ensure_indexes(db)
	result = db.exception_cases.insert_one(doc)
	case_id = str(result.inserted_id)

	log_audit(
		action="exception_case.created",
		entity_type="ExceptionCase",
		entity_id=case_id,
		user_id=user_id,
		details={"caseCode": doc["caseCode"], "status": doc["status"]},
	)
	return case_id


def update_exception_case_status(case_id: str, status: str, resolution_summary: str = "", user_id=None) -> None:
	case = get_exception_case(case_id)
	if case is None:
		raise ValidationError("Exception case not found.")

	target_status = (status or "").strip().upper()
	allowed_statuses = {s.value for s in ExceptionState}
	if target_status not in allowed_statuses:
		raise ValidationError("Invalid exception status.")

	resolution_summary = (resolution_summary or "").strip()
	updates = {
		"status": target_status,
		"updatedAt": utcnow(),
	}

	if target_status == ExceptionState.RESOLVED.value:
		if not resolution_summary:
			raise ValidationError("Resolution summary is required when moving to RESOLVED.")
		updates["resolutionSummary"] = resolution_summary
		if not case.get("resolvedAt"):
			updates["resolvedAt"] = utcnow()

	db = get_db()
	_ensure_indexes(db)
	db.exception_cases.update_one({"_id": case["_id"]}, {"$set": updates})

	log_audit(
		action="exception_case.updated",
		entity_type="ExceptionCase",
		entity_id=case_id,
		user_id=user_id,
		details={
			"caseCode": case.get("caseCode"),
			"fromStatus": case.get("status"),
			"toStatus": target_status,
			"resolutionSummary": resolution_summary or None,
		},
	)


def _validate_case_data(data: dict, is_update: bool) -> None:
	require_fields(data, ["caseCode", "caseType", "severity", "status", "detectedByType", "summary"])

	if data.get("caseType") not in {x.value for x in ExceptionCaseType}:
		raise ValidationError("Invalid case type.")
	if data.get("severity") not in {x.value for x in ExceptionSeverity}:
		raise ValidationError("Invalid severity.")
	if data.get("status") not in {x.value for x in ExceptionState}:
		raise ValidationError("Invalid status.")
	if data.get("detectedByType") not in {x.value for x in DetectedByType}:
		raise ValidationError("Invalid detectedByType.")

	trip_id = (data.get("tripId") or "").strip()
	if trip_id and dispatch_svc.get_trip(trip_id) is None:
		raise ValidationError("Linked trip not found.")

	facility_id = (data.get("facilityId") or "").strip()
	if facility_id and facility_svc.get_facility(facility_id) is None:
		raise ValidationError("Linked facility not found.")

	detected_at = _parse_dt(data.get("detectedAt"))
	if detected_at is None:
		raise ValidationError("detectedAt must be a valid datetime.")


def _build_exception_case_doc(data: dict) -> dict:
	trip_id = (data.get("tripId") or "").strip()
	facility_id = (data.get("facilityId") or "").strip()

	return {
		"caseCode": (data.get("caseCode") or "").strip().upper(),
		"caseType": data.get("caseType"),
		"severity": data.get("severity"),
		"status": data.get("status"),
		"facilityId": ObjectId(facility_id) if facility_id else None,
		"tripId": ObjectId(trip_id) if trip_id else None,
		"loadUnitId": _str_or_none(data.get("loadUnitId")),
		"shipmentId": _str_or_none(data.get("shipmentId")),
		"detectedAt": _parse_dt(data.get("detectedAt")),
		"detectedByType": data.get("detectedByType"),
		"assignedTo": _str_or_none(data.get("assignedTo")),
		"summary": (data.get("summary") or "").strip(),
		"details": _str_or_none(data.get("details")),
		"resolvedAt": _parse_dt(data.get("resolvedAt")) if data.get("status") == ExceptionState.RESOLVED.value else None,
		"resolutionSummary": _str_or_none(data.get("resolutionSummary")) if data.get("status") == ExceptionState.RESOLVED.value else None,
		"rootCauseCode": _str_or_none(data.get("rootCauseCode")),
	}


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
	# Accept datetime-local browser format if missing seconds.
	try:
		return datetime.strptime(raw, "%Y-%m-%dT%H:%M")
	except ValueError:
		return None


def _str_or_none(val):
	s = (val or "").strip()
	return s or None


def _attach_refs(cases: list) -> None:
	if not cases:
		return
	db = get_db()
	trip_ids = {c.get("tripId") for c in cases if c.get("tripId")}
	facility_ids = {c.get("facilityId") for c in cases if c.get("facilityId")}

	trips = {
		t["_id"]: t
		for t in db.trips.find(
			{"_id": {"$in": list(trip_ids)}},
			{"tripCode": 1, "status": 1, "planningCycleId": 1},
		)
	} if trip_ids else {}

	facilities = {
		f["_id"]: f
		for f in db.facilities.find(
			{"_id": {"$in": list(facility_ids)}},
			{"facilityCode": 1, "name": 1, "city": 1},
		)
	} if facility_ids else {}

	for c in cases:
		c["_trip"] = trips.get(c.get("tripId"))
		c["_facility"] = facilities.get(c.get("facilityId"))


def _ensure_indexes(db):
	models.ensure_indexes(db)

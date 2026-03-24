from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from bson import ObjectId

from app.common.enums import (
    ExceptionState,
    GateStatus,
    LoadCompletenessStatus,
    LiveExecutionStatus,
    ManifestClosureStatus,
    ReconciliationStatus,
    TripReadinessStatus,
    TripState,
)
from app.extensions import get_db


INBOUND_RELEVANT_STATUSES = {
    TripState.IN_TRANSIT.value,
    TripState.ARRIVED.value,
    TripState.AWAITING_DOCK.value,
    TripState.UNLOADING.value,
}

OUTBOUND_RELEVANT_STATUSES = {
    TripState.PLANNED.value,
    TripState.ASSIGNED.value,
    TripState.LOADING.value,
    TripState.LOADED.value,
    TripState.READY_TO_DISPATCH.value,
    TripState.DISPATCHED.value,
}

AT_RISK_STATUSES = {
    LiveExecutionStatus.AT_RISK.value,
    LiveExecutionStatus.SEVERELY_DELAYED.value,
    LiveExecutionStatus.OFF_ROUTE.value,
    LiveExecutionStatus.STOPPED_UNEXPECTEDLY.value,
    LiveExecutionStatus.RECOVERY_IN_PROGRESS.value,
}

ACTIVE_EXCEPTION_STATUSES = {
    ExceptionState.OPEN.value,
    ExceptionState.ANALYZING.value,
    ExceptionState.RECOMMENDATION_READY.value,
    ExceptionState.APPROVED.value,
    ExceptionState.IN_PROGRESS.value,
    ExceptionState.ESCALATED.value,
}

PLANNING_RELEVANT_STATUSES = {
    "APPROVED",
    "PUBLISHED",
    "SYSTEM_PROPOSED",
    "PLANNER_ADJUSTED",
}


def build_network_map_payload() -> dict[str, Any]:
    db = get_db()
    now = datetime.now(timezone.utc)
    planning_window_start = now - timedelta(hours=12)
    planning_window_end = now + timedelta(hours=24)

    facilities = list(db.facilities.find({"isActive": True}).sort("facilityCode", 1))
    lanes = list(db.lanes.find({"isActive": True}).sort("laneCode", 1))

    facility_ids = [facility["_id"] for facility in facilities]
    lane_ids = [lane["_id"] for lane in lanes]

    metrics_by_facility: dict[str, dict[str, int]] = {
        str(facility["_id"]): _zero_metrics() for facility in facilities
    }

    facility_by_id = {str(facility["_id"]): facility for facility in facilities}
    lane_trip_counts = defaultdict(int)
    trip_dest_by_id: dict[str, str] = {}
    trip_origin_by_id: dict[str, str] = {}

    trips = list(
        db.trips.find(
            {
                "$or": [
                    {"originFacilityId": {"$in": facility_ids}},
                    {"destinationFacilityId": {"$in": facility_ids}},
                ]
            },
            {
                "laneId": 1,
                "originFacilityId": 1,
                "destinationFacilityId": 1,
                "status": 1,
                "liveExecutionStatus": 1,
            },
        )
    )

    outbound_trip_ids = set()
    inbound_trip_ids = set()

    for trip in trips:
        trip_id = str(trip.get("_id"))
        origin_id = _oid_to_str(trip.get("originFacilityId"))
        destination_id = _oid_to_str(trip.get("destinationFacilityId"))
        status = trip.get("status")
        live_status = trip.get("liveExecutionStatus")

        if trip.get("laneId") in lane_ids and status != TripState.CANCELLED.value:
            lane_trip_counts[str(trip.get("laneId"))] += 1

        if origin_id:
            trip_origin_by_id[trip_id] = origin_id
        if destination_id:
            trip_dest_by_id[trip_id] = destination_id

        if destination_id in metrics_by_facility and status in INBOUND_RELEVANT_STATUSES:
            metrics_by_facility[destination_id]["inbound_trips_now"] += 1
            inbound_trip_ids.add(trip_id)

        if origin_id in metrics_by_facility and status in OUTBOUND_RELEVANT_STATUSES:
            metrics_by_facility[origin_id]["outbound_trips_now"] += 1
            outbound_trip_ids.add(trip_id)

        if destination_id in metrics_by_facility and status == TripState.AWAITING_DOCK.value:
            metrics_by_facility[destination_id]["trips_awaiting_dock"] += 1

        if destination_id in metrics_by_facility and status == TripState.UNLOADING.value:
            metrics_by_facility[destination_id]["trips_unloading"] += 1

        if origin_id in metrics_by_facility and status == TripState.READY_TO_DISPATCH.value:
            metrics_by_facility[origin_id]["trips_ready_to_dispatch"] += 1

        if live_status in AT_RISK_STATUSES:
            if origin_id in metrics_by_facility:
                metrics_by_facility[origin_id]["at_risk_trips"] += 1
            if destination_id in metrics_by_facility:
                metrics_by_facility[destination_id]["at_risk_trips"] += 1

    trip_plans = list(
        db.trip_plans.find(
            {
                "$or": [
                    {"originFacilityId": {"$in": facility_ids}},
                    {"destinationFacilityId": {"$in": facility_ids}},
                ]
            },
            {
                "originFacilityId": 1,
                "destinationFacilityId": 1,
                "status": 1,
                "plannedDepartureAt": 1,
                "plannedArrivalAt": 1,
            },
        )
    )

    for plan in trip_plans:
        status = plan.get("status")
        if status and status not in PLANNING_RELEVANT_STATUSES:
            continue

        origin_id = _oid_to_str(plan.get("originFacilityId"))
        destination_id = _oid_to_str(plan.get("destinationFacilityId"))
        planned_departure_at = _to_datetime(plan.get("plannedDepartureAt"))
        planned_arrival_at = _to_datetime(plan.get("plannedArrivalAt"))

        if origin_id in metrics_by_facility:
            metrics_by_facility[origin_id]["planned_related_trip_plans"] += 1
            if _within_window(planned_departure_at, planning_window_start, planning_window_end):
                metrics_by_facility[origin_id]["planned_departures"] += 1

        if destination_id in metrics_by_facility:
            metrics_by_facility[destination_id]["planned_related_trip_plans"] += 1
            if _within_window(planned_arrival_at, planning_window_start, planning_window_end):
                metrics_by_facility[destination_id]["planned_arrivals"] += 1

    outbound_trip_oids = [ObjectId(trip_id) for trip_id in outbound_trip_ids if ObjectId.is_valid(trip_id)]
    inbound_trip_oids = [ObjectId(trip_id) for trip_id in inbound_trip_ids if ObjectId.is_valid(trip_id)]

    if outbound_trip_oids:
        execution_checks = list(
            db.trip_execution_checks.find(
                {"tripId": {"$in": outbound_trip_oids}},
                {
                    "tripId": 1,
                    "readinessStatus": 1,
                    "manifestClosureStatus": 1,
                    "loadCompletenessStatus": 1,
                },
            )
        )
        for check in execution_checks:
            trip_id = _oid_to_str(check.get("tripId"))
            if not trip_id:
                continue
            origin_id = trip_origin_by_id.get(trip_id)
            if origin_id not in metrics_by_facility:
                continue

            if check.get("readinessStatus") == TripReadinessStatus.BLOCKED.value:
                metrics_by_facility[origin_id]["blocked_outbound_readiness"] += 1
            if check.get("manifestClosureStatus") != ManifestClosureStatus.CLOSED.value:
                metrics_by_facility[origin_id]["manifest_not_closed"] += 1
            if check.get("loadCompletenessStatus") != LoadCompletenessStatus.COMPLETE.value:
                metrics_by_facility[origin_id]["incomplete_load"] += 1

    if inbound_trip_oids:
        reconciliations = list(
            db.trip_reconciliations.find(
                {"tripId": {"$in": inbound_trip_oids}},
                {"tripId": 1, "discrepancyFlag": 1, "reconciliationStatus": 1},
            )
        )
        for reconciliation in reconciliations:
            trip_id = _oid_to_str(reconciliation.get("tripId"))
            if not trip_id:
                continue
            destination_id = trip_dest_by_id.get(trip_id)
            if destination_id not in metrics_by_facility:
                continue

            has_discrepancy = bool(reconciliation.get("discrepancyFlag")) or (
                reconciliation.get("reconciliationStatus") == ReconciliationStatus.DISCREPANCY_FOUND.value
            )
            if has_discrepancy:
                metrics_by_facility[destination_id]["discrepancy_count"] += 1

    gates = list(
        db.gates.find(
            {"facilityId": {"$in": facility_ids}, "isActive": True},
            {"facilityId": 1, "status": 1},
        )
    )
    for gate in gates:
        facility_id = _oid_to_str(gate.get("facilityId"))
        if facility_id not in metrics_by_facility:
            continue
        metrics_by_facility[facility_id]["total_gates"] += 1
        status = gate.get("status")
        if status == GateStatus.AVAILABLE.value:
            metrics_by_facility[facility_id]["available_gates"] += 1
        elif status == GateStatus.OCCUPIED.value:
            metrics_by_facility[facility_id]["occupied_gates"] += 1
        elif status in {GateStatus.BLOCKED.value, GateStatus.MAINTENANCE.value}:
            metrics_by_facility[facility_id]["blocked_maintenance_gates"] += 1

    active_exceptions = list(
        db.exception_cases.find(
            {
                "facilityId": {"$in": facility_ids},
                "status": {"$in": list(ACTIVE_EXCEPTION_STATUSES)},
            },
            {"facilityId": 1},
        )
    )
    for case in active_exceptions:
        facility_id = _oid_to_str(case.get("facilityId"))
        if facility_id in metrics_by_facility:
            metrics_by_facility[facility_id]["active_exceptions"] += 1

    nodes = []
    skipped_facilities_without_coordinates = 0
    for facility in facilities:
        latitude = facility.get("latitude")
        longitude = facility.get("longitude")
        if latitude in (None, "") or longitude in (None, ""):
            skipped_facilities_without_coordinates += 1
            continue

        try:
            lat = float(latitude)
            lon = float(longitude)
        except (TypeError, ValueError):
            skipped_facilities_without_coordinates += 1
            continue

        facility_id = str(facility.get("_id"))
        metrics = metrics_by_facility.get(facility_id, _zero_metrics())
        issue_score = (
            metrics["discrepancy_count"]
            + metrics["blocked_outbound_readiness"]
            + metrics["active_exceptions"]
            + metrics["at_risk_trips"]
        )

        nodes.append(
            {
                "id": facility_id,
                "facilityCode": facility.get("facilityCode") or "",
                "name": facility.get("name") or "",
                "facilityType": facility.get("facilityType") or "",
                "displayFacilityType": _facility_display_type(facility.get("facilityType") or ""),
                "city": facility.get("city") or "",
                "countryCode": facility.get("countryCode") or "",
                "lat": lat,
                "lon": lon,
                "hasAutomatedSorter": bool(facility.get("hasAutomatedSorter")),
                "sorterIsActive": bool(facility.get("sorterIsActive")),
                "sorterName": facility.get("sorterName") or "",
                "sorterMode": facility.get("sorterScanningMode") or "",
                "sorterStatusLabel": _sorter_status_label(facility),
                "metrics": metrics,
                "issueScore": issue_score,
            }
        )

    node_ids = {node["id"] for node in nodes}
    edges = []
    skipped_lanes_missing_coordinates = 0
    for lane in lanes:
        lane_id = str(lane.get("_id"))
        origin_id = _oid_to_str(lane.get("originFacilityId"))
        destination_id = _oid_to_str(lane.get("destinationFacilityId"))

        if origin_id not in node_ids or destination_id not in node_ids:
            skipped_lanes_missing_coordinates += 1
            continue

        origin_facility = facility_by_id.get(origin_id)
        destination_facility = facility_by_id.get(destination_id)

        edges.append(
            {
                "id": lane_id,
                "laneCode": lane.get("laneCode") or "",
                "laneType": lane.get("laneType") or "",
                "displayLaneType": _lane_display_type(lane.get("laneType") or ""),
                "originFacilityId": origin_id,
                "destinationFacilityId": destination_id,
                "originFacilityCode": (origin_facility or {}).get("facilityCode") or "",
                "destinationFacilityCode": (destination_facility or {}).get("facilityCode") or "",
                "originFacilityName": (origin_facility or {}).get("name") or "",
                "destinationFacilityName": (destination_facility or {}).get("name") or "",
                "distanceKm": lane.get("defaultDistanceKm"),
                "durationMin": lane.get("defaultDurationMin"),
                "supportsPremiumProtection": bool(lane.get("supportsPremiumProtection")),
                "supportsReroute": bool(lane.get("supportsReroute")),
                "tripCount": lane_trip_counts.get(lane_id, 0),
            }
        )

    return {
        "facility_nodes": nodes,
        "lane_edges": edges,
        "warnings": {
            "skippedFacilitiesWithoutCoordinates": skipped_facilities_without_coordinates,
            "skippedLanesMissingCoordinates": skipped_lanes_missing_coordinates,
        },
        "totals": {
            "activeFacilities": len(facilities),
            "mappedFacilities": len(nodes),
            "activeLanes": len(lanes),
            "mappedLanes": len(edges),
        },
    }


def _zero_metrics() -> dict[str, int]:
    return {
        "planned_related_trip_plans": 0,
        "planned_arrivals": 0,
        "planned_departures": 0,
        "inbound_trips_now": 0,
        "outbound_trips_now": 0,
        "trips_awaiting_dock": 0,
        "trips_unloading": 0,
        "trips_ready_to_dispatch": 0,
        "blocked_outbound_readiness": 0,
        "manifest_not_closed": 0,
        "incomplete_load": 0,
        "discrepancy_count": 0,
        "active_exceptions": 0,
        "at_risk_trips": 0,
        "total_gates": 0,
        "available_gates": 0,
        "occupied_gates": 0,
        "blocked_maintenance_gates": 0,
    }


def _within_window(value: datetime | None, start: datetime, end: datetime) -> bool:
    if value is None:
        return False
    return start <= value <= end


def _to_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _oid_to_str(value: Any) -> str:
    if isinstance(value, ObjectId):
        return str(value)
    if isinstance(value, str) and value:
        return value
    return ""


def _facility_display_type(facility_type: str) -> str:
    mapping = {
        "HUB": "HUB",
        "DEPOT": "DEPOT",
        "GATEWAY": "GATEWAY",
        "OVERFLOW_YARD": "YARD",
        "REPLENISHMENT_NODE": "PARTNER_NODE",
    }
    return mapping.get(facility_type, facility_type or "UNKNOWN")


def _lane_display_type(lane_type: str) -> str:
    mapping = {
        "LINEHAUL": "LINEHAUL",
        "FEEDER": "FEEDER",
        "CROSS_DOCK": "TRANSFER",
        "DIRECT": "TRANSFER",
        "OVERFLOW": "REVERSE",
    }
    return mapping.get(lane_type, lane_type or "OTHER")


def _sorter_status_label(facility: dict[str, Any]) -> str:
    has_sorter = bool(facility.get("hasAutomatedSorter"))
    sorter_active = bool(facility.get("sorterIsActive"))
    if not has_sorter:
        return "No sorter"
    if sorter_active:
        return "Sorter active"
    return "Sorter configured, inactive"

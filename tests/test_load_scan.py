"""Integration tests for the outbound load scan execution page."""
import sys
from datetime import datetime

from bson import ObjectId

sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db

    db = get_db()
    db.exception_cases.delete_many({})
    db.load_sessions.delete_many({})
    db.handling_events.delete_many({})
    db.load_unit_items.delete_many({})
    db.load_units.delete_many({})
    db.gate_assignments.delete_many({})
    db.gates.delete_many({})
    db.trip_execution_checks.delete_many({})
    db.audit_logs.delete_many({})
    db.trips.delete_many({})
    db.trip_plans.delete_many({})
    db.planning_cycles.delete_many({})
    db.lanes.delete_many({})
    db.facilities.delete_many({})

errors = []


def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


print("\n-- 0. Seed load scan references --")
r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "BRA-HUB",
        "name": "Brasov Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Brasov",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create origin facility -> 302", r.status_code == 302, r.status_code)
origin_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "CTA-HUB",
        "name": "Constanta Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Constanta",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create destination facility -> 302", r.status_code == 302, r.status_code)
destination_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "SBU-HUB",
        "name": "Sibiu Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Sibiu",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create alternate destination -> 302", r.status_code == 302, r.status_code)
alt_destination_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/lanes/new",
    data={
        "laneCode": "BRA-CTA-LH",
        "laneType": "LINEHAUL",
        "isActive": "on",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "defaultDistanceKm": "240",
        "defaultDurationMin": "230",
    },
    follow_redirects=False,
)
check("Create lane -> 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/planning/cycles/new",
    data={
        "cycleCode": "NIGHTLY-LOAD-2026-03-24",
        "cycleType": "NIGHTLY",
        "planningDate": "2026-03-24",
        "status": "IN_PROGRESS",
    },
    follow_redirects=False,
)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/planning/cycles/{cycle_id}/trip-plans/new",
    data={
        "tripPlanCode": "TP-LOAD-001",
        "planningCycleId": cycle_id,
        "laneId": lane_id,
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "plannedDepartureAt": "2026-03-24T20:30",
        "plannedArrivalAt": "2026-03-25T01:00",
        "serviceStrategy": "MIXED",
        "plannedLoadUnits": "3",
        "status": "APPROVED",
    },
    follow_redirects=False,
)
check("Create trip plan 1 -> 302", r.status_code == 302, r.status_code)
trip_plan_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/dispatch/trips/new/from-trip-plan/{trip_plan_1_id}",
    data={
        "tripPlanId": trip_plan_1_id,
        "tripCode": "TRIP-LOAD-001",
        "assignedVehicleCode": "BV-321-LD",
        "driverName": "Sorin Vlaicu",
    },
    follow_redirects=False,
)
check("Create trip 1 -> 302", r.status_code == 302, r.status_code)
trip_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/planning/cycles/{cycle_id}/trip-plans/new",
    data={
        "tripPlanCode": "TP-LOAD-002",
        "planningCycleId": cycle_id,
        "laneId": lane_id,
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "plannedDepartureAt": "2026-03-24T22:00",
        "plannedArrivalAt": "2026-03-25T02:10",
        "serviceStrategy": "MIXED",
        "status": "APPROVED",
    },
    follow_redirects=False,
)
check("Create trip plan 2 -> 302", r.status_code == 302, r.status_code)
trip_plan_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/dispatch/trips/new/from-trip-plan/{trip_plan_2_id}",
    data={
        "tripPlanId": trip_plan_2_id,
        "tripCode": "TRIP-LOAD-002",
        "assignedVehicleCode": "BV-322-LD",
        "driverName": "Ionut Dima",
    },
    follow_redirects=False,
)
check("Create trip 2 -> 302", r.status_code == 302, r.status_code)
trip_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/hub-ops/gates/new",
    data={
        "gateCode": "OUT-04",
        "facilityId": origin_id,
        "gateType": "OUTBOUND",
        "status": "AVAILABLE",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create outbound gate -> 302", r.status_code == 302, r.status_code)
gate_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-LOAD-001",
        "loadUnitType": "PALLET",
        "handlingMode": "GROUPED",
        "currentStatus": "ALLOCATED_TO_TRIP",
        "groupBarcode": "GRP-LOAD-001",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "tripId": trip_1_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create expected load unit 1 -> 302", r.status_code == 302, r.status_code)
load_unit_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-LOAD-002",
        "loadUnitType": "ROLL_CONTAINER",
        "handlingMode": "GROUPED",
        "currentStatus": "DAMAGED",
        "groupBarcode": "GRP-LOAD-002",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "tripId": trip_1_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create expected damaged load unit -> 302", r.status_code == 302, r.status_code)
load_unit_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-LOAD-003",
        "loadUnitType": "CAGE",
        "handlingMode": "GROUPED",
        "currentStatus": "CREATED",
        "groupBarcode": "GRP-LOAD-003",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create unassigned matching load unit -> 302", r.status_code == 302, r.status_code)
load_unit_3_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-LOAD-WRONGTRIP",
        "loadUnitType": "PALLET",
        "handlingMode": "GROUPED",
        "currentStatus": "IN_TRANSIT",
        "groupBarcode": "GRP-LOAD-WRONGTRIP",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "tripId": trip_2_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create wrong-trip load unit -> 302", r.status_code == 302, r.status_code)

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-LOAD-WRONGDEST",
        "loadUnitType": "PALLET",
        "handlingMode": "GROUPED",
        "currentStatus": "CREATED",
        "groupBarcode": "GRP-LOAD-WRONGDEST",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": alt_destination_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create wrong-destination load unit -> 302", r.status_code == 302, r.status_code)

with app.app_context():
    from app.extensions import get_db

    db = get_db()
    db.gate_assignments.insert_one(
        {
            "tripId": ObjectId(trip_1_id),
            "gateId": ObjectId(gate_id),
            "assignmentType": "OUTBOUND",
            "status": "ACTIVE",
            "plannedStartAt": datetime(2026, 3, 24, 20, 0),
            "plannedEndAt": datetime(2026, 3, 24, 21, 0),
            "actualStartAt": datetime(2026, 3, 24, 20, 10),
            "actualEndAt": None,
            "notes": "Outbound loading window",
            "createdAt": datetime(2026, 3, 24, 20, 0),
            "updatedAt": datetime(2026, 3, 24, 20, 10),
        }
    )

print("\n-- 1. Open load scan page and start load --")
r = client.get(f"/hub-ops/trips/{trip_1_id}/load-scan")
check("Load scan page -> 200", r.status_code == 200, r.status_code)
check("Page shows operator screen title", b"Load Scan / TRIP-LOAD-001" in r.data)
check("Page shows outbound gate", b"OUT-04" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "start",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "sessionNotes": "Outbound night shift",
    },
    follow_redirects=True,
)
check("Start load returns 200", r.status_code == 200, r.status_code)
check("Start load feedback visible", b"Load started" in r.data)
check("Active load session shown", b"ACTIVE" in r.data)

print("\n-- 2. Scan outcomes --")
r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "GRP-LOAD-001",
    },
    follow_redirects=True,
)
check("Expected group barcode accepted", b"Load unit accepted" in r.data)
check("Accepted unit code shown", b"LU-LOAD-001" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "GRP-LOAD-001",
    },
    follow_redirects=True,
)
check("Duplicate scan warns", b"Duplicate scan" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "TRIP-LOAD-001",
    },
    follow_redirects=True,
)
check("Trip code scan warns", b"Trip confirmed" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "BAD-LOAD-UNKNOWN",
    },
    follow_redirects=True,
)
check("Unknown code fails", b"Unknown code" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "LU-LOAD-WRONGTRIP",
    },
    follow_redirects=True,
)
check("Wrong-trip load unit fails", b"Wrong trip" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "LU-LOAD-WRONGDEST",
    },
    follow_redirects=True,
)
check("Destination mismatch fails", b"Destination mismatch" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "LU-LOAD-002",
    },
    follow_redirects=True,
)
check("Damaged unit accepted with warning", b"Accepted with warning" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "scan",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "scanCode": "LU-LOAD-003",
    },
    follow_redirects=True,
)
check("Unassigned but matching load unit accepted", b"Load unit accepted" in r.data)

print("\n-- 3. Flag exception and complete load --")
r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "flag_exception",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "summary": "Unexpected damaged cage during loading",
        "details": "Damage was visible before final staging.",
        "scannedCode": "LU-LOAD-002",
        "loadUnitId": load_unit_2_id,
        "rootCauseCode": "DAMAGE_OBSERVED",
    },
    follow_redirects=True,
)
check("Exception action returns 200", r.status_code == 200, r.status_code)
check("Exception opened feedback shown", b"Exception case opened" in r.data)

r = client.post(
    f"/hub-ops/trips/{trip_1_id}/load-scan",
    data={
        "actionType": "complete",
        "operatorName": "Costin Muresan",
        "operatorCode": "OP-220",
        "deviceCode": "LOAD-SCAN-01",
        "gateId": gate_id,
        "sessionNotes": "Closed with one destination mismatch not loaded.",
    },
    follow_redirects=True,
)
check("Complete load returns 200", r.status_code == 200, r.status_code)
check("Completion headline shown", b"Load completed" in r.data)
check("Completion without discrepancy warning", b"Count discrepancy remains open" not in r.data)

print("\n-- 4. Database assertions --")
with app.app_context():
    from app.extensions import get_db

    db = get_db()
    session_doc = db.load_sessions.find_one({"tripId": ObjectId(trip_1_id)})
    trip_doc = db.trips.find_one({"_id": ObjectId(trip_1_id)})
    load_unit_1 = db.load_units.find_one({"_id": ObjectId(load_unit_1_id)})
    load_unit_2 = db.load_units.find_one({"_id": ObjectId(load_unit_2_id)})
    load_unit_3 = db.load_units.find_one({"_id": ObjectId(load_unit_3_id)})
    load_started = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "LOAD_STARTED"})
    load_completed = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "LOAD_COMPLETED"})
    accepted_scan = db.handling_events.find_one(
        {
            "tripId": ObjectId(trip_1_id),
            "loadUnitId": ObjectId(load_unit_1_id),
            "notes": {"$regex": r"^Accepted load scan"},
        }
    )
    exception_event = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "SENT_TO_EXCEPTION"})
    execution_check = db.trip_execution_checks.find_one({"tripId": ObjectId(trip_1_id)})
    exception_case = db.exception_cases.find_one({"tripId": ObjectId(trip_1_id)})
    load_audit = db.audit_logs.find_one({"action": "load_session.created", "entity_type": "LoadSession"})

check("Load session created", session_doc is not None)
check("Load session completed status stored", session_doc is not None and session_doc.get("status") == "COMPLETED")
check(
    "Load session scanned count stored",
    session_doc is not None and session_doc.get("scannedLoadUnitCount") == 3,
    session_doc.get("scannedLoadUnitCount") if session_doc else "none",
)
check("Trip progressed to READY_TO_DISPATCH", trip_doc is not None and trip_doc.get("status") == "READY_TO_DISPATCH", trip_doc.get("status") if trip_doc else "none")
check("Accepted load unit 1 moved to LOADED", load_unit_1 is not None and load_unit_1.get("currentStatus") == "LOADED", load_unit_1.get("currentStatus") if load_unit_1 else "none")
check("Accepted load unit 3 linked to trip", load_unit_3 is not None and str(load_unit_3.get("tripId")) == trip_1_id, str(load_unit_3.get("tripId")) if load_unit_3 else "none")
check("Damaged load unit kept warning status", load_unit_2 is not None and load_unit_2.get("currentStatus") == "DAMAGED", load_unit_2.get("currentStatus") if load_unit_2 else "none")
check("Load started handling event exists", load_started is not None)
check("Load completed handling event exists", load_completed is not None)
check("Accepted load scan event exists", accepted_scan is not None)
check("Sent to exception event exists", exception_event is not None)
check(
    "Execution check updated to complete",
    execution_check is not None and execution_check.get("loadCompletenessStatus") == "COMPLETE",
    execution_check,
)
check("Exception case created", exception_case is not None)
check("Load session audit created", load_audit is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")

"""Integration tests for the inbound unload scan execution page."""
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
    db.unload_sessions.delete_many({})
    db.handling_events.delete_many({})
    db.load_unit_items.delete_many({})
    db.load_units.delete_many({})
    db.gate_assignments.delete_many({})
    db.gates.delete_many({})
    db.trip_reconciliations.delete_many({})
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


print("\n-- 0. Seed unload scan references --")
r = client.post("/network/facilities/new", data={
    "facilityCode": "ISB-HUB",
    "name": "Iasi Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Iasi",
    "isActive": "on",
}, follow_redirects=False)
check("Create origin facility -> 302", r.status_code == 302, r.status_code)
origin_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/facilities/new", data={
    "facilityCode": "TSR-HUB",
    "name": "Timisoara Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Timisoara",
    "isActive": "on",
}, follow_redirects=False)
check("Create destination facility -> 302", r.status_code == 302, r.status_code)
destination_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/lanes/new", data={
    "laneCode": "ISB-TSR-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "defaultDistanceKm": "410",
    "defaultDurationMin": "360",
}, follow_redirects=False)
check("Create lane -> 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-UNLOAD-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-UNLOAD-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "plannedDepartureAt": "2026-03-24T19:00",
    "plannedArrivalAt": "2026-03-25T01:00",
    "serviceStrategy": "MIXED",
    "plannedLoadUnits": "3",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create trip plan 1 -> 302", r.status_code == 302, r.status_code)
trip_plan_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_1_id}", data={
    "tripPlanId": trip_plan_1_id,
    "tripCode": "TRIP-UNLOAD-001",
    "assignedVehicleCode": "B-401-UNL",
    "driverName": "Radu Ion",
}, follow_redirects=False)
check("Create trip 1 -> 302", r.status_code == 302, r.status_code)
trip_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-UNLOAD-002",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "plannedDepartureAt": "2026-03-24T20:00",
    "plannedArrivalAt": "2026-03-25T02:00",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create trip plan 2 -> 302", r.status_code == 302, r.status_code)
trip_plan_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_2_id}", data={
    "tripPlanId": trip_plan_2_id,
    "tripCode": "TRIP-UNLOAD-002",
    "assignedVehicleCode": "B-402-UNL",
    "driverName": "Mihai Pop",
}, follow_redirects=False)
check("Create trip 2 -> 302", r.status_code == 302, r.status_code)
trip_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/hub-ops/gates/new", data={
    "gateCode": "IN-07",
    "facilityId": destination_id,
    "gateType": "INBOUND",
    "status": "AVAILABLE",
    "isActive": "on",
}, follow_redirects=False)
check("Create inbound gate -> 302", r.status_code == 302, r.status_code)
gate_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-UNLOAD-001",
    "loadUnitType": "PALLET",
    "handlingMode": "GROUPED",
    "currentStatus": "IN_TRANSIT",
    "groupBarcode": "GRP-UNLOAD-001",
    "groupLabelStatus": "PRINTED",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "tripId": trip_1_id,
}, follow_redirects=False)
check("Create expected load unit 1 -> 302", r.status_code == 302, r.status_code)
load_unit_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-UNLOAD-002",
    "loadUnitType": "ROLL_CONTAINER",
    "handlingMode": "GROUPED",
    "currentStatus": "DAMAGED",
    "groupBarcode": "GRP-UNLOAD-002",
    "groupLabelStatus": "PRINTED",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "tripId": trip_1_id,
}, follow_redirects=False)
check("Create expected damaged load unit -> 302", r.status_code == 302, r.status_code)
load_unit_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-UNLOAD-003",
    "loadUnitType": "CAGE",
    "handlingMode": "GROUPED",
    "currentStatus": "IN_TRANSIT",
    "groupBarcode": "GRP-UNLOAD-003",
    "groupLabelStatus": "PRINTED",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "tripId": trip_1_id,
}, follow_redirects=False)
check("Create expected load unit 3 -> 302", r.status_code == 302, r.status_code)

r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-OTHER-001",
    "loadUnitType": "PALLET",
    "handlingMode": "GROUPED",
    "currentStatus": "IN_TRANSIT",
    "groupBarcode": "GRP-OTHER-001",
    "groupLabelStatus": "PRINTED",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "tripId": trip_2_id,
}, follow_redirects=False)
check("Create other-trip load unit -> 302", r.status_code == 302, r.status_code)

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.trips.update_one(
        {"_id": ObjectId(trip_1_id)},
        {"$set": {"status": "ARRIVED", "actualArrivalAt": datetime(2026, 3, 25, 1, 10), "updatedAt": datetime(2026, 3, 25, 1, 10)}},
    )
    db.gate_assignments.insert_one({
        "tripId": ObjectId(trip_1_id),
        "gateId": ObjectId(gate_id),
        "assignmentType": "INBOUND",
        "status": "ACTIVE",
        "plannedStartAt": datetime(2026, 3, 25, 1, 5),
        "plannedEndAt": datetime(2026, 3, 25, 2, 0),
        "actualStartAt": datetime(2026, 3, 25, 1, 7),
        "actualEndAt": None,
        "notes": "Inbound unload window",
        "createdAt": datetime(2026, 3, 25, 1, 5),
        "updatedAt": datetime(2026, 3, 25, 1, 7),
    })

print("\n-- 1. Open unload scan page and start unload --")
r = client.get(f"/hub-ops/trips/{trip_1_id}/unload-scan")
check("Unload scan page -> 200", r.status_code == 200, r.status_code)
check("Page shows operator screen title", b"Unload Scan / TRIP-UNLOAD-001" in r.data)
check("Page shows gate", b"IN-07" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "start",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "sessionNotes": "Night unload shift",
}, follow_redirects=True)
check("Start unload returns 200", r.status_code == 200, r.status_code)
check("Start unload feedback visible", b"Unload started" in r.data)
check("Active session shown", b"ACTIVE" in r.data)

print("\n-- 2. Scan outcomes --")
r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "GRP-UNLOAD-001",
}, follow_redirects=True)
check("Expected group barcode accepted", b"Load unit accepted" in r.data)
check("Accepted unit code shown", b"LU-UNLOAD-001" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "GRP-UNLOAD-001",
}, follow_redirects=True)
check("Duplicate scan warns", b"Duplicate scan" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "TRIP-UNLOAD-001",
}, follow_redirects=True)
check("Trip code scan warns", b"Trip confirmed" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "BAD-UNKNOWN-01",
}, follow_redirects=True)
check("Unknown code fails", b"Unknown code" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "LU-OTHER-001",
}, follow_redirects=True)
check("Wrong trip scan fails", b"Wrong trip" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "scan",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "scanCode": "LU-UNLOAD-002",
}, follow_redirects=True)
check("Damaged unit accepted with warning", b"Accepted with warning" in r.data)

print("\n-- 3. Exception flag and completion --")
r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "flag_exception",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "summary": "Unknown barcode at inbound gate",
    "details": "Operator scanned an unreadable label and needs investigation.",
    "scannedCode": "BAD-UNKNOWN-01",
    "loadUnitId": load_unit_1_id,
    "rootCauseCode": "OTHER",
}, follow_redirects=True)
check("Exception action returns 200", r.status_code == 200, r.status_code)
check("Exception opened feedback shown", b"Exception case opened" in r.data)

r = client.post(f"/hub-ops/trips/{trip_1_id}/unload-scan", data={
    "actionType": "complete",
    "operatorName": "Alin Popescu",
    "operatorCode": "OP-100",
    "deviceCode": "SCAN-01",
    "gateId": gate_id,
    "sessionNotes": "Stopped after damaged unit review.",
    "confirmCompletion": "on",
}, follow_redirects=True)
check("Complete unload returns 200", r.status_code == 200, r.status_code)
check("Completion headline shown", b"Unload completed" in r.data)
check("Completion discrepancy warning shown", b"Count discrepancy remains open" in r.data)

print("\n-- 4. Database assertions --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    session_doc = db.unload_sessions.find_one({"tripId": ObjectId(trip_1_id)})
    trip_doc = db.trips.find_one({"_id": ObjectId(trip_1_id)})
    load_unit_1 = db.load_units.find_one({"_id": ObjectId(load_unit_1_id)})
    load_unit_2 = db.load_units.find_one({"_id": ObjectId(load_unit_2_id)})
    unload_started = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "UNLOAD_STARTED"})
    unload_completed = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "UNLOAD_COMPLETED"})
    accepted_scan = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "loadUnitId": ObjectId(load_unit_1_id), "notes": {"$regex": r"^Accepted unload scan"}})
    exception_event = db.handling_events.find_one({"tripId": ObjectId(trip_1_id), "eventType": "SENT_TO_EXCEPTION"})
    reconciliation = db.trip_reconciliations.find_one({"tripId": ObjectId(trip_1_id)})
    exception_case = db.exception_cases.find_one({"tripId": ObjectId(trip_1_id)})
    unload_audit = db.audit_logs.find_one({"action": "unload_session.created", "entity_type": "UnloadSession"})
check("Unload session created", session_doc is not None)
check("Unload session completed status stored", session_doc is not None and session_doc.get("status") == "COMPLETED")
check("Unload session scanned count stored", session_doc is not None and session_doc.get("scannedLoadUnitCount") == 2, session_doc.get("scannedLoadUnitCount") if session_doc else "none")
check("Trip moved to COMPLETED", trip_doc is not None and trip_doc.get("status") == "COMPLETED", trip_doc.get("status") if trip_doc else "none")
check("Accepted load unit moved to UNLOADED", load_unit_1 is not None and load_unit_1.get("currentStatus") == "UNLOADED", load_unit_1.get("currentStatus") if load_unit_1 else "none")
check("Accepted load unit moved to destination facility", load_unit_1 is not None and str(load_unit_1.get("currentFacilityId")) == destination_id, str(load_unit_1.get("currentFacilityId")) if load_unit_1 else "none")
check("Damaged load unit kept warning status", load_unit_2 is not None and load_unit_2.get("currentStatus") == "DAMAGED", load_unit_2.get("currentStatus") if load_unit_2 else "none")
check("Unload started handling event exists", unload_started is not None)
check("Unload completed handling event exists", unload_completed is not None)
check("Accepted unload scan event exists", accepted_scan is not None)
check("Sent to exception event exists", exception_event is not None)
check("Reconciliation discrepancy created", reconciliation is not None and reconciliation.get("discrepancyFlag") is True, reconciliation)
check("Exception case created", exception_case is not None)
check("Unload session audit created", unload_audit is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")
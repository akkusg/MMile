"""Integration tests for handling event foundation in Hub Ops."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.handling_events.delete_many({})
    db.load_unit_items.delete_many({})
    db.load_units.delete_many({})
    db.gate_assignments.delete_many({})
    db.gates.delete_many({})
    db.trip_execution_checks.delete_many({})
    db.trip_reconciliations.delete_many({})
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


print("\n-- 0. Seed references --")
r = client.post("/network/facilities/new", data={
    "facilityCode": "BUH-HUB",
    "name": "Bucharest Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "isActive": "on",
}, follow_redirects=False)
check("Create origin facility -> 302", r.status_code == 302, r.status_code)
origin_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/facilities/new", data={
    "facilityCode": "CND-HUB",
    "name": "Cluj Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Cluj-Napoca",
    "isActive": "on",
}, follow_redirects=False)
check("Create destination facility -> 302", r.status_code == 302, r.status_code)
destination_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/lanes/new", data={
    "laneCode": "BUH-CND-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "defaultDistanceKm": "450",
    "defaultDurationMin": "420",
}, follow_redirects=False)
check("Create lane -> 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-EVENT-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-EVT-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "plannedDepartureAt": "2026-03-24T21:30",
    "plannedArrivalAt": "2026-03-25T04:30",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create trip plan -> 302", r.status_code == 302, r.status_code)
trip_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}", data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-EVT-001",
    "assignedVehicleCode": "B-123-EVT",
    "driverName": "Ovidiu Manea",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]
trip_detail_url = r.headers.get("Location", "")

r = client.post("/hub-ops/gates/new", data={
    "gateCode": "OUT-11",
    "facilityId": origin_id,
    "gateType": "OUTBOUND",
    "status": "AVAILABLE",
    "isActive": "on",
}, follow_redirects=False)
check("Create gate -> 302", r.status_code == 302, r.status_code)
gate_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-EVT-001",
    "loadUnitType": "PALLET",
    "handlingMode": "GROUPED",
    "currentStatus": "CREATED",
    "groupBarcode": "GRP-EVT-001",
    "groupLabelStatus": "PRINTED",
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "tripId": trip_id,
    "parcelCount": "40",
}, follow_redirects=False)
check("Create load unit -> 302", r.status_code == 302, r.status_code)
load_unit_detail_url = r.headers.get("Location", "")
load_unit_id = load_unit_detail_url.rstrip("/").split("/")[-1]

print("\n-- 1. Handling event create/list/detail --")
r = client.get("/hub-ops/handling-events")
check("Handling events list -> 200", r.status_code == 200, r.status_code)

r = client.get(f"/hub-ops/handling-events/new?tripId={trip_id}&loadUnitId={load_unit_id}&facilityId={origin_id}&gateId={gate_id}")
check("Handling event new page -> 200", r.status_code == 200, r.status_code)

r = client.post("/hub-ops/handling-events/new", data={
    "eventCode": "HE-0001",
    "eventType": "LOAD_UNIT_UNLOADED",
    "facilityId": origin_id,
    "tripId": trip_id,
    "loadUnitId": load_unit_id,
    "gateId": gate_id,
    "chuteId": "",
    "operatorName": "Marius Pop",
    "operatorCode": "OP-44",
    "deviceCode": "DEV-TERM-01",
    "scannedCode": "GRP-EVT-001",
    "eventAt": "2026-03-24T22:15",
    "resultStatus": "SUCCESS",
    "notes": "Unload scan done manually",
}, follow_redirects=False)
check("Create handling event -> 302", r.status_code == 302, r.status_code)
event_detail_url = r.headers.get("Location", "")
event_id = event_detail_url.rstrip("/").split("/")[-1]

r = client.get(event_detail_url)
check("Handling event detail -> 200", r.status_code == 200, r.status_code)
check("Detail shows event code", b"HE-0001" in r.data)
check("Detail shows event type", b"LOAD_UNIT_UNLOADED" in r.data)
check("Detail shows scanned code", b"GRP-EVT-001" in r.data)

r = client.get("/hub-ops/handling-events?eventType=LOAD_UNIT_UNLOADED&resultStatus=SUCCESS&tripId=" + trip_id)
check("Handling event list filters -> 200", r.status_code == 200, r.status_code)
check("List contains created event", b"HE-0001" in r.data)

print("\n-- 2. Validation checks --")
r = client.post("/hub-ops/handling-events/new", data={
    "eventCode": "HE-0002",
    "eventType": "UNLOAD_STARTED",
    "resultStatus": "SUCCESS",
    "eventAt": "2026-03-24T22:20",
}, follow_redirects=True)
check("Missing operational reference rejected", b"At least one operational reference is required" in r.data)

r = client.post("/hub-ops/handling-events/new", data={
    "eventCode": "HE-0001",
    "eventType": "UNLOAD_STARTED",
    "facilityId": origin_id,
    "resultStatus": "SUCCESS",
    "eventAt": "2026-03-24T22:21",
}, follow_redirects=True)
check("Duplicate eventCode rejected", b"already in use" in r.data)

r = client.post("/hub-ops/handling-events/new", data={
    "eventCode": "HE-0003",
    "eventType": "UNLOAD_STARTED",
    "facilityId": origin_id,
    "resultStatus": "DONE",
    "eventAt": "2026-03-24T22:22",
}, follow_redirects=True)
check("Invalid resultStatus rejected", b"Invalid resultStatus" in r.data)

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}", data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-EVT-002",
}, follow_redirects=False)
check("Duplicate trip from same trip plan blocked", r.status_code == 302, r.status_code)

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    second_trip = db.trips.find_one({"tripCode": "TRIP-EVT-001"})
    second_trip_id = str(second_trip["_id"])

r = client.post("/hub-ops/handling-events/new", data={
    "eventCode": "HE-0004",
    "eventType": "LOAD_UNIT_LOADED",
    "tripId": second_trip_id,
    "loadUnitId": load_unit_id,
    "facilityId": origin_id,
    "resultStatus": "SUCCESS",
    "eventAt": "2026-03-24T22:23",
}, follow_redirects=True)
check("Trip-load unit linkage stays valid for same trip", b"Handling event created" in r.data)

print("\n-- 3. Trip and load unit history visibility --")
r = client.get(trip_detail_url)
check("Trip detail includes handling events section", b"Handling Events" in r.data)
check("Trip detail includes event type", b"LOAD_UNIT_UNLOADED" in r.data)

r = client.get(load_unit_detail_url)
check("Load unit detail includes handling events section", b"Handling Events" in r.data)
check("Load unit detail includes event type", b"LOAD_UNIT_UNLOADED" in r.data)

print("\n-- 4. Audit log --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    created_audit = db.audit_logs.find_one({"action": "handling_event.created", "entity_type": "HandlingEvent", "entity_id": event_id})
check("Handling event create audit exists", created_audit is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")

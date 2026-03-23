"""Integration tests for Hub Operations outbound gate foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.gate_assignments.delete_many({})
    db.gates.delete_many({})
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


print("\n-- 0. Seed outbound trip --")
r = client.post("/network/facilities/new", data={
    "facilityCode": "BUH-HUB",
    "name": "Bucharest Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "address": "Soseaua de Centura 1",
    "timezone": "Europe/Bucharest",
    "latitude": "44.43",
    "longitude": "26.10",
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
    "address": "Str. Fabricii 12",
    "timezone": "Europe/Bucharest",
    "latitude": "46.77",
    "longitude": "23.59",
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
    "cycleCode": "NIGHTLY-GATE-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-GATE-001",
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
    "tripCode": "TRIP-GATE-001",
    "assignedVehicleCode": "B-999-FAN",
    "carrierName": "FAN Courier Fleet",
    "driverName": "Andrei Ionescu",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

print("\n-- 1. Gate management --")
r = client.get("/hub-ops/gates/")
check("GET gates list -> 200", r.status_code == 200, r.status_code)

r = client.post("/hub-ops/gates/new", data={
    "gateCode": "OUT-01",
    "facilityId": origin_id,
    "gateType": "OUTBOUND",
    "zone": "A",
    "status": "AVAILABLE",
    "supportsSorterFeed": "on",
    "isActive": "on",
}, follow_redirects=False)
check("Create gate -> 302", r.status_code == 302, r.status_code)
gate_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.get(f"/hub-ops/gates/{gate_id}")
check("Gate detail -> 200", r.status_code == 200, r.status_code)
check("Gate detail shows code", b"OUT-01" in r.data)

print("\n-- 2. Outbound board and gate assignment --")
r = client.get("/hub-ops/outbound")
check("GET outbound board -> 200", r.status_code == 200, r.status_code)
check("Outbound board shows trip", b"TRIP-GATE-001" in r.data)
check("Outbound board shows no gate assigned", b"No gate assigned" in r.data)

r = client.post("/hub-ops/gate-assignments/new?tripId=" + trip_id, data={
    "tripId": trip_id,
    "gateId": gate_id,
    "assignmentType": "OUTBOUND",
    "plannedStartAt": "2026-03-24T20:45",
    "plannedEndAt": "2026-03-24T21:25",
    "actualStartAt": "",
    "actualEndAt": "",
    "status": "PLANNED",
    "notes": "Stage outbound linehaul at gate.",
}, follow_redirects=False)
check("Create gate assignment -> 302", r.status_code == 302, r.status_code)
assignment_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.get(f"/hub-ops/gate-assignments/{assignment_id}")
check("Assignment detail -> 200", r.status_code == 200, r.status_code)
check("Assignment detail shows gate code", b"OUT-01" in r.data)

r = client.get("/hub-ops/outbound?gateAssigned=assigned")
check("Outbound board assigned filter -> 200", r.status_code == 200, r.status_code)
check("Assigned filter keeps trip", b"TRIP-GATE-001" in r.data)

print("\n-- 3. Trip detail shows gate assignment --")
r = client.get(f"/dispatch/trips/{trip_id}")
check("Dispatch trip detail -> 200", r.status_code == 200, r.status_code)
check("Trip detail shows outbound gate card", b"Outbound Gate Assignment" in r.data)
check("Trip detail shows gate code", b"OUT-01" in r.data)

print("\n-- 4. Block invalid gate assignment --")
r = client.post(f"/hub-ops/gates/{gate_id}/edit", data={
    "gateCode": "OUT-01",
    "facilityId": origin_id,
    "gateType": "OUTBOUND",
    "zone": "A",
    "status": "MAINTENANCE",
    "supportsSorterFeed": "on",
    "isActive": "on",
}, follow_redirects=False)
check("Update gate to maintenance -> 302", r.status_code == 302, r.status_code)

r = client.post("/hub-ops/gate-assignments/new?tripId=" + trip_id, data={
    "tripId": trip_id,
    "gateId": gate_id,
    "assignmentType": "OUTBOUND",
    "plannedStartAt": "2026-03-24T21:30",
    "plannedEndAt": "2026-03-24T22:00",
    "status": "ACTIVE",
    "notes": "Should fail",
}, follow_redirects=True)
check("Maintenance gate assignment blocked", b"cannot be assigned" in r.data.lower())

print("\n-- 5. Audit records exist --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    gate_audit = db.audit_logs.find_one({"action": "gate.created"})
    assignment_audit = db.audit_logs.find_one({"action": "gate_assignment.created"})
check("Gate audit exists", gate_audit is not None)
check("Gate assignment audit exists", assignment_audit is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")
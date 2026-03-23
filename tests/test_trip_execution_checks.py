"""Integration tests for outbound trip execution readiness checks."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.trip_execution_checks.delete_many({})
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


print("\n-- 0. Seed trip --")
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
    "cycleCode": "NIGHTLY-EXEC-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-EXEC-001",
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
    "tripCode": "TRIP-EXEC-001",
    "assignedVehicleCode": "B-111-AAA",
    "driverName": "Mihai Pop",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/hub-ops/gates/new", data={
    "gateCode": "OUT-10",
    "facilityId": origin_id,
    "gateType": "OUTBOUND",
    "zone": "A",
    "status": "AVAILABLE",
    "isActive": "on",
}, follow_redirects=False)
check("Create gate -> 302", r.status_code == 302, r.status_code)
gate_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/hub-ops/gate-assignments/new?tripId=" + trip_id, data={
    "tripId": trip_id,
    "gateId": gate_id,
    "assignmentType": "OUTBOUND",
    "plannedStartAt": "2026-03-24T20:45",
    "plannedEndAt": "2026-03-24T21:25",
    "status": "PLANNED",
}, follow_redirects=False)
check("Create gate assignment -> 302", r.status_code == 302, r.status_code)

print("\n-- 1. Trip detail readiness section --")
r = client.get(f"/dispatch/trips/{trip_id}")
check("Trip detail -> 200", r.status_code == 200, r.status_code)
check("Readiness section visible", b"Outbound Readiness" in r.data)
check("Initial readiness shown", (b"NOT_READY" in r.data) or (b"PARTIALLY_READY" in r.data))

print("\n-- 2. Save ready execution check --")
r = client.post(f"/dispatch/trips/{trip_id}/execution-check", data={
    "vehicleReady": "on",
    "driverReady": "on",
    "gateReady": "on",
    "documentsReady": "on",
    "sealApplied": "on",
    "manifestClosureStatus": "CLOSED",
    "loadCompletenessStatus": "COMPLETE",
    "check_VEHICLE_ASSIGNED": "on",
    "check_DRIVER_ASSIGNED": "on",
    "check_GATE_ASSIGNED": "on",
    "check_LOAD_COMPLETED": "on",
    "check_MANIFEST_CLOSED": "on",
    "check_SEAL_APPLIED": "on",
    "check_DOCUMENTS_READY": "on",
    "notes": "Ready for departure",
}, follow_redirects=True)
check("Save execution check -> 200", r.status_code == 200, r.status_code)
check("Ready status visible", b"READY_FOR_DISPATCH" in r.data)

print("\n-- 3. Discrepancy blocks readiness --")
r = client.post(f"/dispatch/trips/{trip_id}/execution-check", data={
    "vehicleReady": "on",
    "driverReady": "on",
    "gateReady": "on",
    "documentsReady": "on",
    "sealApplied": "on",
    "manifestClosureStatus": "CLOSED",
    "loadCompletenessStatus": "DISCREPANCY",
    "notes": "Manifest mismatch",
}, follow_redirects=True)
check("Update to discrepancy -> 200", r.status_code == 200, r.status_code)
check("Blocked status visible", b"BLOCKED" in r.data)

print("\n-- 4. Board visibility --")
r = client.get("/dispatch/board")
check("Dispatch board -> 200", r.status_code == 200, r.status_code)
check("Dispatch board shows readiness column", b"Outbound Readiness" in r.data)
check("Dispatch board shows blocked", b"BLOCKED" in r.data)

r = client.get("/hub-ops/outbound")
check("Outbound board -> 200", r.status_code == 200, r.status_code)
check("Outbound board shows readiness", b"Readiness" in r.data)
check("Outbound board shows blocked", b"BLOCKED" in r.data)

print("\n-- 5. Lock behavior for dispatched trip (notes-only) --")
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "ASSIGNED"}, follow_redirects=False)
check("Trip -> ASSIGNED", r.status_code == 302, r.status_code)
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "LOADING"}, follow_redirects=False)
check("Trip -> LOADING", r.status_code == 302, r.status_code)
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "LOADED"}, follow_redirects=False)
check("Trip -> LOADED", r.status_code == 302, r.status_code)
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "READY_TO_DISPATCH"}, follow_redirects=False)
check("Trip -> READY_TO_DISPATCH", r.status_code == 302, r.status_code)
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "DISPATCHED"}, follow_redirects=False)
check("Trip -> DISPATCHED", r.status_code == 302, r.status_code)

r = client.post(f"/dispatch/trips/{trip_id}/execution-check", data={
    "vehicleReady": "",
    "driverReady": "",
    "gateReady": "",
    "manifestClosureStatus": "NOT_STARTED",
    "loadCompletenessStatus": "NOT_STARTED",
    "notes": "Post-dispatch note",
}, follow_redirects=True)
check("Post-dispatch update accepted", r.status_code == 200, r.status_code)
check("Post-dispatch note appears", b"Post-dispatch note" in r.data)
check("Read-only warning visible", b"Readiness is locked" in r.data)

print("\n-- 6. Audit logs --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    created = db.audit_logs.find_one({"action": "trip_execution_check.created"})
    updated = db.audit_logs.find_one({"action": "trip_execution_check.updated"})
check("Execution check created audit exists", created is not None)
check("Execution check updated audit exists", updated is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")

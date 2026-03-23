"""Integration tests for Planning -> Dispatch handoff (Trip creation)."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.trips.delete_many({})
    db.trip_plans.delete_many({})
    db.planning_cycles.delete_many({})
    db.lanes.delete_many({})
    db.facilities.delete_many({})
    db.audit_logs.delete_many({})

errors = []


def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


print("\n── 0. Seed facilities and lane ──")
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
check("Create origin facility → 302", r.status_code == 302, r.status_code)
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
check("Create destination facility → 302", r.status_code == 302, r.status_code)
dest_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/lanes/new", data={
    "laneCode": "BUH-CND-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "defaultDistanceKm": "450",
    "defaultDurationMin": "420",
    "defaultMinLoadFactor": "0.75",
}, follow_redirects=False)
check("Create lane → 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

print("\n── 1. Seed planning cycle and trip plan ──")
r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-RO-2026-03-23",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-23",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create planning cycle → 302", r.status_code == 302, r.status_code)
cycle_url = r.headers.get("Location", "")
cycle_id = cycle_url.rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-BUH-CND-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "plannedDepartureAt": "2026-03-23T21:30",
    "plannedArrivalAt": "2026-03-24T04:30",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
    "plannedParcelCount": "5200",
    "plannedLoadUnits": "68",
    "plannedWeightKg": "9800",
}, follow_redirects=False)
check("Create trip plan → 302", r.status_code == 302, r.status_code)
trip_plan_url = r.headers.get("Location", "")
trip_plan_id = trip_plan_url.rstrip("/").split("/")[-1]

print("\n── 2. Create Trip form prefill ──")
create_url = f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}"
r = client.get(create_url)
check("GET create-trip form → 200", r.status_code == 200, r.status_code)
check("Form shows trip plan code", b"TP-BUH-CND-001" in r.data)
check("Form pre-fills tripCode", b"TP-BUH-CND-001-RUN" in r.data)
check("Shows route from plan", b"BUH-HUB" in r.data and b"CND-HUB" in r.data)

print("\n── 3. Submit Create Trip ──")
r = client.post(create_url, data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-BUH-CND-001",
    "assignedVehicleCode": "B-123-FAN",
    "assignedTrailerCode": "TR-7788",
    "carrierName": "FAN Courier Fleet",
    "driverName": "Mihai Popescu",
    "driverPhone": "+40722111222",
    "sealNo": "SEAL-44091",
}, follow_redirects=False)
check("POST create-trip → 302", r.status_code == 302, r.status_code)
trip_url = r.headers.get("Location", "")
trip_id = trip_url.rstrip("/").split("/")[-1]
check("Redirect to trip detail", f"/dispatch/trips/{trip_id}" in trip_url, trip_url)

print("\n── 4. Trip detail and inherited fields ──")
r = client.get(trip_url)
check("GET trip detail → 200", r.status_code == 200, r.status_code)
check("Trip code visible", b"TRIP-BUH-CND-001" in r.data)
check("Status defaults to PLANNED", b"PLANNED" in r.data or b"Planned" in r.data)
check("Live status defaults to ON_SCHEDULE", b"ON_SCHEDULE" in r.data or b"On Schedule" in r.data)
check("Assigned vehicle visible", b"B-123-FAN" in r.data)
check("Trip plan linkage visible", b"TP-BUH-CND-001" in r.data)

print("\n── 5. Trips list ──")
r = client.get("/dispatch/trips/")
check("GET trips list → 200", r.status_code == 200, r.status_code)
check("List shows trip code", b"TRIP-BUH-CND-001" in r.data)
check("List shows origin/destination", b"BUH-HUB" in r.data and b"CND-HUB" in r.data)

print("\n── 6. Prevent duplicate trip for same trip plan ──")
r = client.get(create_url, follow_redirects=False)
check("Second create attempt redirects", r.status_code == 302, r.status_code)

print("\n── 7. TripPlan detail shows created trip ──")
r = client.get(trip_plan_url)
check("GET trip plan detail → 200", r.status_code == 200, r.status_code)
check("Trip handoff shows created", b"Trip Created" in r.data)
check("Trip code shown on planning page", b"TRIP-BUH-CND-001" in r.data)

print("\n── 8. Planning board row action links to Trip ──")
r = client.get(f"/planning/cycles/{cycle_id}/board")
check("GET board → 200", r.status_code == 200, r.status_code)
check("Board shows trip-view action", b"View Trip" in r.data)

print("\n── 9. Audit log written for trip.created ──")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    entry = db.audit_logs.find_one({"action": "trip.created", "entity_id": trip_id})
check("Audit log has trip.created", entry is not None)

print("\n── 10. Invalid transition is rejected ──")
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={
    "targetStatus": "DISPATCHED",
}, follow_redirects=True)
check("Invalid transition request returns 200", r.status_code == 200, r.status_code)
check("Invalid transition message shown", b"Invalid transition" in r.data)

print("\n── 11. Full normal lifecycle transitions ──")
sequence = [
    "ASSIGNED",
    "LOADING",
    "LOADED",
    "READY_TO_DISPATCH",
    "DISPATCHED",
    "IN_TRANSIT",
    "ARRIVED",
    "AWAITING_DOCK",
    "UNLOADING",
    "COMPLETED",
]
for target in sequence:
    r = client.post(f"/dispatch/trips/{trip_id}/transition", data={
        "targetStatus": target,
    }, follow_redirects=False)
    check(f"Transition -> {target} returns 302", r.status_code == 302, r.status_code)

r = client.get(trip_url)
check("Trip reaches COMPLETED", b"COMPLETED" in r.data or b"Completed" in r.data)

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    t = db.trips.find_one({"_id": db.trips.find_one({"tripCode": "TRIP-BUH-CND-001"})["_id"]})

check("actualLoadingStartedAt populated", t.get("actualLoadingStartedAt") is not None)
check("actualLoadingCompletedAt populated", t.get("actualLoadingCompletedAt") is not None)
check("actualDepartureAt populated", t.get("actualDepartureAt") is not None)
check("actualArrivalAt populated", t.get("actualArrivalAt") is not None)
check("actualUnloadingStartedAt populated", t.get("actualUnloadingStartedAt") is not None)
check("actualUnloadingCompletedAt populated", t.get("actualUnloadingCompletedAt") is not None)

print("\n── 12. Completed trip cannot transition further ──")
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={
    "targetStatus": "EXCEPTION",
    "reason": "late issue",
}, follow_redirects=True)
check("Transition from COMPLETED blocked", b"Invalid transition" in r.data)

print("\n── 13. Live execution status update ──")
r = client.post(f"/dispatch/trips/{trip_id}/live-status", data={
    "liveExecutionStatus": "MINOR_RISK",
}, follow_redirects=True)
check("Live status update accepted", r.status_code == 200, r.status_code)
check("Live status visible", b"MINOR_RISK" in r.data or b"Minor Risk" in r.data)

print("\n── 14. Exception transition requires reason ──")
r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-BUH-CND-002",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "plannedDepartureAt": "2026-03-23T22:00",
    "plannedArrivalAt": "2026-03-24T05:00",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create second trip plan → 302", r.status_code == 302, r.status_code)
trip_plan_2_url = r.headers.get("Location", "")
trip_plan_2_id = trip_plan_2_url.rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_2_id}", data={
    "tripPlanId": trip_plan_2_id,
    "tripCode": "TRIP-BUH-CND-002",
}, follow_redirects=False)
check("Create second trip -> 302", r.status_code == 302, r.status_code)
trip_2_url = r.headers.get("Location", "")
trip_2_id = trip_2_url.rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/{trip_2_id}/transition", data={"targetStatus": "ASSIGNED"}, follow_redirects=False)
check("Trip2 -> ASSIGNED", r.status_code == 302, r.status_code)
r = client.post(f"/dispatch/trips/{trip_2_id}/transition", data={"targetStatus": "LOADING"}, follow_redirects=False)
check("Trip2 -> LOADING", r.status_code == 302, r.status_code)

r = client.post(f"/dispatch/trips/{trip_2_id}/transition", data={"targetStatus": "EXCEPTION"}, follow_redirects=True)
check("Trip2 EXCEPTION without reason blocked", b"Reason is required" in r.data)

r = client.post(f"/dispatch/trips/{trip_2_id}/transition", data={
    "targetStatus": "EXCEPTION",
    "reason": "Loading bay incident",
}, follow_redirects=True)
check("Trip2 EXCEPTION with reason accepted", b"Trip moved to EXCEPTION" in r.data or b"EXCEPTION" in r.data)

print("\n── 15. Cancelled trip is terminal ──")
r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-BUH-CND-003",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "plannedDepartureAt": "2026-03-23T23:00",
    "plannedArrivalAt": "2026-03-24T06:00",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create third trip plan → 302", r.status_code == 302, r.status_code)
trip_plan_3_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_3_id}", data={
    "tripPlanId": trip_plan_3_id,
    "tripCode": "TRIP-BUH-CND-003",
}, follow_redirects=False)
check("Create third trip -> 302", r.status_code == 302, r.status_code)
trip_3_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/{trip_3_id}/transition", data={
    "targetStatus": "CANCELLED",
    "reason": "Carrier no-show",
}, follow_redirects=False)
check("Trip3 -> CANCELLED", r.status_code == 302, r.status_code)

r = client.post(f"/dispatch/trips/{trip_3_id}/transition", data={
    "targetStatus": "ASSIGNED",
}, follow_redirects=True)
check("Transition from CANCELLED blocked", b"Invalid transition" in r.data)

print("\n── 16. Dispatch board operational view ──")
r = client.get("/dispatch/board")
check("GET dispatch board → 200", r.status_code == 200, r.status_code)
check("Board title visible", b"Dispatch Board" in r.data)
check("Board shows summary cards", b"Total Trips" in r.data and b"Attention" in r.data)
check("Board shows action links", b"Continue" in r.data or b"View" in r.data)

r = client.get("/dispatch/board?status=EXCEPTION")
check("Board status filter EXCEPTION → 200", r.status_code == 200, r.status_code)
check("EXCEPTION trip visible", b"TRIP-BUH-CND-002" in r.data)
check("Completed trip hidden by EXCEPTION filter", b"TRIP-BUH-CND-001" not in r.data)

r = client.get("/dispatch/board?liveExecutionStatus=MINOR_RISK")
check("Board live filter MINOR_RISK → 200", r.status_code == 200, r.status_code)
check("MINOR_RISK trip visible", b"TRIP-BUH-CND-001" in r.data)
check("Other trips hidden by MINOR_RISK filter", b"TRIP-BUH-CND-002" not in r.data)

r = client.get("/dispatch/board?sortBy=status&sortDir=asc")
check("Board sort by status → 200", r.status_code == 200, r.status_code)
check("Sort request still shows rows", b"TRIP-BUH-CND-001" in r.data or b"TRIP-BUH-CND-002" in r.data)

check("Attention highlighting present", b"Critical" in r.data or b"At Risk" in r.data or b"Missing Assignment" in r.data)

print(f"\n{'─'*40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  • {e}")
    sys.exit(1)
else:
    print("All checks passed.")

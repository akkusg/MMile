"""Integration tests for Monitoring module foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.trip_positions.delete_many({})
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


print("\n-- 0. Seed facilities, lane, plan, and trip --")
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
    "cycleCode": "NIGHTLY-MON-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create planning cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-MON-001",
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
    "tripCode": "TRIP-MON-001",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_url = r.headers.get("Location", "")
trip_id = trip_url.rstrip("/").split("/")[-1]

print("\n-- 1. Monitoring board and detail pages --")
r = client.get("/monitoring/")
check("GET /monitoring/ -> 200", r.status_code == 200, r.status_code)
check("Monitoring board shows trip", b"TRIP-MON-001" in r.data)

r = client.get(f"/monitoring/trips/{trip_id}")
check("GET trip monitoring detail -> 200", r.status_code == 200, r.status_code)
check("Detail has manual form", b"Add Position Manually" in r.data)

print("\n-- 2. Manual trip position creation --")
r = client.post(f"/monitoring/trips/{trip_id}/positions/new", data={
    "recordedAt": "2026-03-24T22:05",
    "latitude": "44.5001",
    "longitude": "26.1402",
    "speedKmh": "62.5",
    "heading": "85",
    "sourceType": "MANUAL",
    "notes": "Checkpoint near A3 interchange",
}, follow_redirects=True)
check("Create position redirects to detail 200", r.status_code == 200, r.status_code)
check("Success message visible", b"Trip position recorded" in r.data)
check("Position appears in history", b"44.5001" in r.data and b"26.1402" in r.data)

r = client.get("/monitoring/")
check("Board shows latest position", b"44.5001" in r.data and b"26.1402" in r.data)

print("\n-- 3. Validation for invalid coordinates --")
r = client.post(f"/monitoring/trips/{trip_id}/positions/new", data={
    "recordedAt": "2026-03-24T22:10",
    "latitude": "999",
    "longitude": "26.2",
    "sourceType": "MANUAL",
}, follow_redirects=True)
check("Invalid position request returns 200", r.status_code == 200, r.status_code)
check("Validation message shown", b"latitude must be between -90 and 90" in r.data)

print("\n-- 4. At-risk listing --")
r = client.post(f"/dispatch/trips/{trip_id}/live-status", data={
    "liveExecutionStatus": "AT_RISK",
}, follow_redirects=False)
check("Set trip live status to AT_RISK -> 302", r.status_code == 302, r.status_code)

r = client.get("/monitoring/at-risk")
check("GET /monitoring/at-risk -> 200", r.status_code == 200, r.status_code)
check("At-risk page includes trip", b"TRIP-MON-001" in r.data)

print("\n-- 5. Audit log for trip position create --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    entry = db.audit_logs.find_one({"action": "trip_position.created"})
check("Audit entry exists", entry is not None)

print(f"\n{'-'*40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("All checks passed.")

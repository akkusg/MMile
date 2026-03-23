"""Integration tests for Exceptions module foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.exception_cases.delete_many({})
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


print("\n── 0. Seed facilities/lane/planning/trip for linking ──")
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
}, follow_redirects=False)
check("Create lane → 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-EXC-2026-03-23",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-23",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create planning cycle → 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-EXC-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "plannedDepartureAt": "2026-03-23T21:30",
    "plannedArrivalAt": "2026-03-24T04:30",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create trip plan → 302", r.status_code == 302, r.status_code)
trip_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}", data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-EXC-001",
}, follow_redirects=False)
check("Create trip → 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

print("\n── 1. Exceptions list and create form ──")
r = client.get("/exceptions/")
check("GET /exceptions/ → 200", r.status_code == 200, r.status_code)
check("List page title visible", b"Exception Cases" in r.data)

r = client.get("/exceptions/new")
check("GET /exceptions/new → 200", r.status_code == 200, r.status_code)
check("Create form has caseCode", b"caseCode" in r.data)
check("Create form contains trip option", b"TRIP-EXC-001" in r.data)
check("Create form contains facility option", b"BUH-HUB" in r.data)

print("\n── 2. Manual exception create ──")
r = client.post("/exceptions/new", data={
    "caseCode": "EXC-20260323-001",
    "caseType": "OFF_ROUTE",
    "severity": "HIGH",
    "status": "OPEN",
    "facilityId": origin_id,
    "tripId": trip_id,
    "detectedAt": "2026-03-23T22:10",
    "detectedByType": "USER",
    "assignedTo": "Control Tower 1",
    "summary": "Trip deviated from planned corridor",
    "details": "Observed unexpected path near Ploiesti ring road.",
    "rootCauseCode": "NAVIGATION_DRIFT",
}, follow_redirects=False)
check("POST /exceptions/new → 302", r.status_code == 302, r.status_code)
case_url = r.headers.get("Location", "")
case_id = case_url.rstrip("/").split("/")[-1]

print("\n── 3. Exception detail view ──")
r = client.get(case_url)
check("GET detail → 200", r.status_code == 200, r.status_code)
check("Shows case code", b"EXC-20260323-001" in r.data)
check("Shows linked trip", b"TRIP-EXC-001" in r.data)
check("Shows linked facility", b"BUH-HUB" in r.data)
check("Shows summary", b"Trip deviated from planned corridor" in r.data)

print("\n── 4. Duplicate case code rejected ──")
r = client.post("/exceptions/new", data={
    "caseCode": "EXC-20260323-001",
    "caseType": "OFF_ROUTE",
    "severity": "HIGH",
    "status": "OPEN",
    "detectedAt": "2026-03-23T22:11",
    "detectedByType": "USER",
    "summary": "Duplicate test",
}, follow_redirects=True)
check("Duplicate case code returns 200", r.status_code == 200, r.status_code)
check("Duplicate error shown", b"already in use" in r.data.lower())

print("\n── 5. List filters and sorting ──")
r = client.get("/exceptions/?caseType=OFF_ROUTE")
check("Filter by caseType → 200", r.status_code == 200, r.status_code)
check("Case visible under caseType filter", b"EXC-20260323-001" in r.data)

r = client.get("/exceptions/?severity=CRITICAL")
check("Filter by severity → 200", r.status_code == 200, r.status_code)
check("Case hidden under unmatched severity", b"EXC-20260323-001" not in r.data)

r = client.get("/exceptions/?sortBy=status&sortDir=asc")
check("Sort by status → 200", r.status_code == 200, r.status_code)

print("\n── 6. Status update and resolution requirement ──")
r = client.post(f"/exceptions/{case_id}/status", data={
    "status": "RESOLVED",
    "resolutionSummary": "",
}, follow_redirects=True)
check("RESOLVED without summary blocked", b"Resolution summary is required" in r.data)

r = client.post(f"/exceptions/{case_id}/status", data={
    "status": "ANALYZING",
}, follow_redirects=True)
check("Status ANALYZING update works", b"Exception status updated" in r.data)

r = client.post(f"/exceptions/{case_id}/status", data={
    "status": "RESOLVED",
    "resolutionSummary": "Driver rerouted to planned corridor and resumed normal movement.",
}, follow_redirects=True)
check("RESOLVED with summary works", b"Exception status updated" in r.data)
check("Resolved section visible", b"Resolution" in r.data)

print("\n── 7. Audit logs for create/update ──")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    created = db.audit_logs.find_one({"action": "exception_case.created", "entity_id": case_id})
    updated = db.audit_logs.find_one({"action": "exception_case.updated", "entity_id": case_id})
check("Audit create exists", created is not None)
check("Audit update exists", updated is not None)

print(f"\n{'─'*40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  • {e}")
    sys.exit(1)
else:
    print("All checks passed.")

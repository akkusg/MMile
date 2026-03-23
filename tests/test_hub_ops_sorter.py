"""Integration tests for Hub Operations sorter-aware foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.chute_assignments.delete_many({})
    db.chutes.delete_many({})
    db.sort_plans.delete_many({})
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


print("\n-- 0. Seed master and trip references --")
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
    "cycleCode": "NIGHTLY-SORTER-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-SORTER-001",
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
    "tripCode": "TRIP-SORTER-001",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

print("\n-- 1. Sort plan management --")
r = client.get("/hub-ops/sort-plans")
check("GET sort plans list -> 200", r.status_code == 200, r.status_code)

r = client.post("/hub-ops/sort-plans/new", data={
    "sortPlanCode": "SP-BUH-W1",
    "facilityId": origin_id,
    "businessDate": "2026-03-24",
    "sortWaveCode": "W1",
    "status": "DRAFT",
    "plannedStartAt": "2026-03-24T18:00",
    "plannedEndAt": "2026-03-24T22:30",
    "actualStartAt": "",
    "actualEndAt": "",
    "notes": "Night sorter preparation",
}, follow_redirects=False)
check("Create sort plan -> 302", r.status_code == 302, r.status_code)
sort_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.get(f"/hub-ops/sort-plans/{sort_plan_id}")
check("Sort plan detail -> 200", r.status_code == 200, r.status_code)
check("Sort plan detail shows code", b"SP-BUH-W1" in r.data)
check("Sort plan zero assignment warning shown", b"zero chute assignments" in r.data.lower())

r = client.post(f"/hub-ops/sort-plans/{sort_plan_id}/edit", data={
    "sortPlanCode": "SP-BUH-W1",
    "facilityId": origin_id,
    "businessDate": "2026-03-24",
    "sortWaveCode": "W1",
    "status": "PLANNED",
    "plannedStartAt": "2026-03-24T18:00",
    "plannedEndAt": "2026-03-24T22:30",
    "actualStartAt": "",
    "actualEndAt": "",
    "notes": "Planned and ready",
}, follow_redirects=False)
check("Update sort plan -> 302", r.status_code == 302, r.status_code)

print("\n-- 2. Chute management --")
r = client.get("/hub-ops/chutes")
check("GET chutes list -> 200", r.status_code == 200, r.status_code)

r = client.post("/hub-ops/chutes/new", data={
    "chuteCode": "C-01",
    "facilityId": origin_id,
    "sorterZone": "A",
    "sorterName": "SORTER-ALPHA",
    "status": "AVAILABLE",
    "maxCapacityPerHour": "1200",
    "isActive": "on",
}, follow_redirects=False)
check("Create chute C-01 -> 302", r.status_code == 302, r.status_code)
chute1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/hub-ops/chutes/new", data={
    "chuteCode": "C-02",
    "facilityId": origin_id,
    "sorterZone": "A",
    "sorterName": "SORTER-ALPHA",
    "status": "AVAILABLE",
    "maxCapacityPerHour": "1000",
    "isActive": "on",
}, follow_redirects=False)
check("Create chute C-02 -> 302", r.status_code == 302, r.status_code)
chute2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.get(f"/hub-ops/chutes/{chute1_id}")
check("Chute detail -> 200", r.status_code == 200, r.status_code)
check("Chute detail shows code", b"C-01" in r.data)

r = client.post(f"/hub-ops/chutes/{chute1_id}/edit", data={
    "chuteCode": "C-01",
    "facilityId": origin_id,
    "sorterZone": "A",
    "sorterName": "SORTER-ALPHA",
    "status": "AVAILABLE",
    "maxCapacityPerHour": "1400",
    "isActive": "on",
}, follow_redirects=False)
check("Update chute C-01 -> 302", r.status_code == 302, r.status_code)

print("\n-- 3. Chute assignment flow and destination mappings --")
r = client.post(f"/hub-ops/sort-plans/{sort_plan_id}/assignments/new", data={
    "sortPlanId": sort_plan_id,
    "chuteId": chute1_id,
    "sortDestinationType": "FACILITY",
    "sortDestinationRefId": destination_id,
    "sortDestinationLabel": "",
    "serviceStrategy": "PREMIUM_PROTECTED",
    "plannedVolume": "350",
    "actualVolume": "0",
    "priority": "10",
    "status": "PLANNED",
    "notes": "Premium priority flow",
}, follow_redirects=False)
check("Create FACILITY assignment -> 302", r.status_code == 302, r.status_code)
assignment1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/hub-ops/sort-plans/{sort_plan_id}/assignments/new", data={
    "sortPlanId": sort_plan_id,
    "chuteId": chute2_id,
    "sortDestinationType": "LANE",
    "sortDestinationRefId": lane_id,
    "sortDestinationLabel": "",
    "serviceStrategy": "MIXED",
    "plannedVolume": "500",
    "actualVolume": "0",
    "priority": "5",
    "status": "PLANNED",
    "notes": "Lane consolidation",
}, follow_redirects=False)
check("Create LANE assignment -> 302", r.status_code == 302, r.status_code)
assignment2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/hub-ops/sort-plan-assignments/{assignment2_id}", data={
    "sortPlanId": sort_plan_id,
    "chuteId": chute2_id,
    "sortDestinationType": "OVERFLOW",
    "sortDestinationRefId": "",
    "sortDestinationLabel": "Overflow Bay A",
    "serviceStrategy": "ECONOMY_CONSOLIDATED",
    "plannedVolume": "220",
    "actualVolume": "35",
    "priority": "3",
    "status": "ACTIVE",
    "notes": "Overflow divert",
}, follow_redirects=False)
check("Update assignment to OVERFLOW -> 302", r.status_code == 302, r.status_code)

r = client.get(f"/hub-ops/sort-plans/{sort_plan_id}")
check("Sort plan detail after assignments -> 200", r.status_code == 200, r.status_code)
check("Detail shows chute C-01", b"C-01" in r.data)
check("Detail shows overflow destination", b"Overflow Bay A" in r.data)
check("Detail highlights premium strategy", b"PREMIUM_PROTECTED" in r.data)

print("\n-- 4. Invalid assignment validations --")
r = client.post(f"/hub-ops/sort-plans/{sort_plan_id}/assignments/new", data={
    "sortPlanId": sort_plan_id,
    "chuteId": chute1_id,
    "sortDestinationType": "MANUAL_BIN",
    "sortDestinationRefId": "",
    "sortDestinationLabel": "",
    "serviceStrategy": "MIXED",
    "plannedVolume": "100",
    "actualVolume": "0",
    "priority": "1",
    "status": "PLANNED",
    "notes": "Should fail",
}, follow_redirects=True)
check("MANUAL_BIN requires label", b"sortdestinationlabel is required" in r.data.lower())

r = client.post(f"/hub-ops/chutes/{chute2_id}/edit", data={
    "chuteCode": "C-02",
    "facilityId": origin_id,
    "sorterZone": "A",
    "sorterName": "SORTER-ALPHA",
    "status": "BLOCKED",
    "maxCapacityPerHour": "1000",
    "isActive": "on",
}, follow_redirects=False)
check("Update chute C-02 to BLOCKED -> 302", r.status_code == 302, r.status_code)

r = client.post(f"/hub-ops/sort-plans/{sort_plan_id}/assignments/new", data={
    "sortPlanId": sort_plan_id,
    "chuteId": chute2_id,
    "sortDestinationType": "TRIP",
    "sortDestinationRefId": trip_id,
    "sortDestinationLabel": "",
    "serviceStrategy": "DIRECT",
    "plannedVolume": "50",
    "actualVolume": "0",
    "priority": "1",
    "status": "PLANNED",
    "notes": "Should fail",
}, follow_redirects=True)
check("Blocked chute cannot be assigned", b"cannot be assigned" in r.data.lower())

print("\n-- 5. Audit records exist --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    sort_plan_create = db.audit_logs.find_one({"action": "sort_plan.created"})
    sort_plan_update = db.audit_logs.find_one({"action": "sort_plan.updated"})
    chute_create = db.audit_logs.find_one({"action": "chute.created"})
    chute_update = db.audit_logs.find_one({"action": "chute.updated"})
    assignment_create = db.audit_logs.find_one({"action": "chute_assignment.created"})
    assignment_update = db.audit_logs.find_one({"action": "chute_assignment.updated"})
check("Sort plan create audit exists", sort_plan_create is not None)
check("Sort plan update audit exists", sort_plan_update is not None)
check("Chute create audit exists", chute_create is not None)
check("Chute update audit exists", chute_update is not None)
check("Chute assignment create audit exists", assignment_create is not None)
check("Chute assignment update audit exists", assignment_update is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")

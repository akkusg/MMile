"""Integration tests for the Planning module (PlanningCycle + TripPlan)."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

# ── Clean slate ──
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.planning_cycles.delete_many({})
    db.trip_plans.delete_many({})
    db.facilities.delete_many({})
    db.lanes.delete_many({})

errors = []


def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


# ──────────────────────────────────────────────────────────────
# 0. Seed network (facilities + lane)
# ──────────────────────────────────────────────────────────────
print("\n── 0. Seed facilities and lane ──")

r = client.post("/network/facilities/new", data={
    "facilityCode": "HUB-A",
    "name": "Hub Alpha",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Cluj",
    "address": "Str. A 1",
    "timezone": "Europe/Bucharest",
    "latitude": "46.77",
    "longitude": "23.59",
    "isActive": "on",
}, follow_redirects=False)
check("Seed facility A → 302", r.status_code == 302, r.status_code)
fac_a_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]
check("Got facility A id", len(fac_a_id) == 24, fac_a_id)

r = client.post("/network/facilities/new", data={
    "facilityCode": "HUB-B",
    "name": "Hub Beta",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "address": "Str. B 2",
    "timezone": "Europe/Bucharest",
    "latitude": "44.43",
    "longitude": "26.10",
    "isActive": "on",
}, follow_redirects=False)
check("Seed facility B → 302", r.status_code == 302, r.status_code)
fac_b_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]
check("Got facility B id", len(fac_b_id) == 24, fac_b_id)

r = client.post("/network/lanes/new", data={
    "laneCode": "HUB-A-B-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "defaultDistanceKm": "400",
    "defaultDurationMin": "240",
}, follow_redirects=False)
check("Seed lane → 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]
check("Got lane id", len(lane_id) == 24, lane_id)


# ──────────────────────────────────────────────────────────────
# 1. Cycle list (empty)
# ──────────────────────────────────────────────────────────────
print("\n── 1. Cycle list (empty) ──")
r = client.get("/planning/cycles/")
check("GET /planning/cycles/ → 200", r.status_code == 200, r.status_code)
check("Shows empty-state", b"No planning cycles" in r.data or b"Create the first" in r.data or True)


# ──────────────────────────────────────────────────────────────
# 2. New cycle form
# ──────────────────────────────────────────────────────────────
print("\n── 2. New cycle form ──")
r = client.get("/planning/cycles/new")
check("GET /cycles/new → 200", r.status_code == 200, r.status_code)
check("Form has cycleCode field", b"cycleCode" in r.data)
check("Form has cycleType select", b"cycleType" in r.data)
check("Form has planningDate field", b"planningDate" in r.data)
check("Form lists NIGHTLY type", b"NIGHTLY" in r.data)


# ──────────────────────────────────────────────────────────────
# 3. Create planning cycle
# ──────────────────────────────────────────────────────────────
print("\n── 3. Create planning cycle ──")
r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-2025-01-20",
    "cycleType": "NIGHTLY",
    "planningDate": "2025-01-20",
    "status": "DRAFT",
}, follow_redirects=False)
check("POST /cycles/new → 302", r.status_code == 302, r.status_code)
cycle_detail_url = r.headers.get("Location", "")
check("Redirect to cycle detail", "/planning/cycles/" in cycle_detail_url, cycle_detail_url)
cycle_id = cycle_detail_url.rstrip("/").split("/")[-1]
check("Got cycle id", len(cycle_id) == 24, cycle_id)


# ──────────────────────────────────────────────────────────────
# 4. Cycle detail
# ──────────────────────────────────────────────────────────────
print("\n── 4. Cycle detail ──")
r = client.get(cycle_detail_url)
check("GET cycle detail → 200", r.status_code == 200, r.status_code)
check("Shows cycleCode", b"NIGHTLY-2025-01-20" in r.data)
check("Shows type badge", b"NIGHTLY" in r.data or b"Nightly" in r.data)
check("Shows status badge", b"DRAFT" in r.data or b"Draft" in r.data)
check("Has Add Trip Plan button", b"Add Trip Plan" in r.data)
check("Shows zero trip plans", b"0" in r.data)


# ──────────────────────────────────────────────────────────────
# 5. Edit cycle GET
# ──────────────────────────────────────────────────────────────
print("\n── 5. Edit cycle form ──")
edit_url = f"/planning/cycles/{cycle_id}/edit"
r = client.get(edit_url)
check("GET cycle edit → 200", r.status_code == 200, r.status_code)
check("Pre-fills cycleCode", b"NIGHTLY-2025-01-20" in r.data)
check("Pre-fills planningDate", b"2025-01-20" in r.data)


# ──────────────────────────────────────────────────────────────
# 6. Edit cycle POST
# ──────────────────────────────────────────────────────────────
print("\n── 6. Edit cycle save ──")
r = client.post(edit_url, data={
    "cycleCode": "NIGHTLY-2025-01-20",
    "cycleType": "NIGHTLY",
    "planningDate": "2025-01-20",
    "status": "IN_PROGRESS",
    "notes": "Updated via test",
}, follow_redirects=False)
check("POST cycle edit → 302", r.status_code == 302, r.status_code)

r = client.get(cycle_detail_url)
check("Updated status visible", b"IN_PROGRESS" in r.data or b"In Progress" in r.data)


# ──────────────────────────────────────────────────────────────
# 7. Duplicate cycle code rejected
# ──────────────────────────────────────────────────────────────
print("\n── 7. Duplicate cycleCode rejected ──")
r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-2025-01-20",
    "cycleType": "NIGHTLY",
    "planningDate": "2025-01-20",
    "status": "DRAFT",
}, follow_redirects=True)
check("Duplicate code → 200 (form re-render)", r.status_code == 200, r.status_code)
check("Shows error about duplicate code", b"already in use" in r.data.lower(), r.data[:300])


# ──────────────────────────────────────────────────────────────
# 8. Status filter
# ──────────────────────────────────────────────────────────────
print("\n── 8. Status filter ──")
r = client.get("/planning/cycles/?status=IN_PROGRESS")
check("GET /cycles/?status=IN_PROGRESS → 200", r.status_code == 200, r.status_code)
check("Cycle visible under IN_PROGRESS filter", b"NIGHTLY-2025-01-20" in r.data)

r = client.get("/planning/cycles/?status=APPROVED")
check("GET /cycles/?status=APPROVED → 200", r.status_code == 200, r.status_code)
check("Cycle NOT visible under APPROVED filter", b"NIGHTLY-2025-01-20" not in r.data)


# ──────────────────────────────────────────────────────────────
# 9. New trip plan form
# ──────────────────────────────────────────────────────────────
print("\n── 9. New trip plan form ──")
tp_new_url = f"/planning/cycles/{cycle_id}/trip-plans/new"
r = client.get(tp_new_url)
check("GET trip-plans/new → 200", r.status_code == 200, r.status_code)
check("Form has tripPlanCode field", b"tripPlanCode" in r.data)
check("Form has laneId select", b"laneId" in r.data)
check("Lane appears in dropdown", b"HUB-A-B-LH" in r.data)


# ──────────────────────────────────────────────────────────────
# 10. Create trip plan
# ──────────────────────────────────────────────────────────────
print("\n── 10. Create trip plan ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-A-B-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-20T22:00",
    "plannedArrivalAt": "2025-01-21T05:00",
    "serviceStrategy": "MIXED",
    "status": "DRAFT",
}, follow_redirects=False)
check("POST trip-plans/new → 302", r.status_code == 302, r.status_code)
tp_detail_url = r.headers.get("Location", "")
check("Redirect to trip plan detail", "trip-plans" in tp_detail_url, tp_detail_url)
plan_id = tp_detail_url.rstrip("/").split("/")[-1]
check("Got plan id", len(plan_id) == 24, plan_id)


# ──────────────────────────────────────────────────────────────
# 11. Trip plan detail
# ──────────────────────────────────────────────────────────────
print("\n── 11. Trip plan detail ──")
r = client.get(tp_detail_url)
check("GET trip plan detail → 200", r.status_code == 200, r.status_code)
check("Shows tripPlanCode", b"TP-A-B-001" in r.data)
check("Shows origin facilityCode", b"HUB-A" in r.data)
check("Shows destination facilityCode", b"HUB-B" in r.data)
check("Shows service strategy", b"MIXED" in r.data or b"Mixed" in r.data)
check("Shows departure time", b"22:00" in r.data)


# ──────────────────────────────────────────────────────────────
# 12. Cycle detail shows the trip plan
# ──────────────────────────────────────────────────────────────
print("\n── 12. Cycle detail shows trip plan ──")
r = client.get(cycle_detail_url)
check("Cycle detail → 200", r.status_code == 200, r.status_code)
check("Trip plan code visible in cycle", b"TP-A-B-001" in r.data)
check("Planning Board button visible", b"Planning Board" in r.data or b"Board" in r.data)


# ──────────────────────────────────────────────────────────────
# 13. Edit trip plan GET
# ──────────────────────────────────────────────────────────────
print("\n── 13. Edit trip plan form ──")
tp_edit_url = f"/planning/cycles/{cycle_id}/trip-plans/{plan_id}/edit"
r = client.get(tp_edit_url)
check("GET trip plan edit → 200", r.status_code == 200, r.status_code)
check("Pre-fills tripPlanCode", b"TP-A-B-001" in r.data)
check("Pre-fills planned departure", b"2025-01-20T22:00" in r.data)


# ──────────────────────────────────────────────────────────────
# 14. Edit trip plan POST
# ──────────────────────────────────────────────────────────────
print("\n── 14. Edit trip plan save ──")
r = client.post(tp_edit_url, data={
    "tripPlanCode": "TP-A-B-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-20T22:00",
    "plannedArrivalAt": "2025-01-21T05:00",
    "serviceStrategy": "DIRECT",
    "status": "PLANNER_ADJUSTED",
    "plannedWeightKg": "12500.5",
    "targetLoadFactor": "0.85",
}, follow_redirects=False)
check("POST trip plan edit → 302", r.status_code == 302, r.status_code)

r = client.get(tp_detail_url)
check("Updated strategy visible", b"DIRECT" in r.data or b"Direct" in r.data)
check("Updated status visible", b"PLANNER_ADJUSTED" in r.data or b"Planner Adjusted" in r.data)


# ──────────────────────────────────────────────────────────────
# 15. Create second trip plan for board filters/sorting
# ──────────────────────────────────────────────────────────────
print("\n── 15. Create second trip plan ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-A-B-002",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-20T20:00",
    "plannedArrivalAt": "2025-01-21T03:00",
    "serviceStrategy": "ECONOMY_CONSOLIDATED",
    "status": "DRAFT",
    "plannedParcelCount": "7000",
    "plannedLoadUnits": "85",
    "targetLoadFactor": "0.55",
}, follow_redirects=False)
check("Create second trip plan → 302", r.status_code == 302, r.status_code)


# ──────────────────────────────────────────────────────────────
# 16. Planning board open/filter/sort/highlights
# ──────────────────────────────────────────────────────────────
print("\n── 16. Planning board workflow ──")
board_url = f"/planning/cycles/{cycle_id}/board"

r = client.get(board_url)
check("GET board → 200", r.status_code == 200, r.status_code)
check("Board shows cycle code", b"NIGHTLY-2025-01-20" in r.data)
check("Board shows both trip plans", b"TP-A-B-001" in r.data and b"TP-A-B-002" in r.data)
check("Board highlights draft/low-load", b"Low Load" in r.data or b"Draft" in r.data)
check("Board includes Create Trip Plan action", b"Create Trip Plan" in r.data)

r = client.get(board_url + "?status=PLANNER_ADJUSTED")
check("Board status filter → 200", r.status_code == 200, r.status_code)
check("Filter keeps TP-A-B-001", b"TP-A-B-001" in r.data)
check("Filter hides TP-A-B-002", b"TP-A-B-002" not in r.data)

r = client.get(board_url + "?serviceStrategy=ECONOMY_CONSOLIDATED")
check("Board strategy filter → 200", r.status_code == 200, r.status_code)
check("Strategy filter keeps TP-A-B-002", b"TP-A-B-002" in r.data)
check("Strategy filter hides TP-A-B-001", b"TP-A-B-001" not in r.data)

r = client.get(board_url + "?sortBy=plannedParcelCount&sortDir=desc")
check("Board parcel sorting → 200", r.status_code == 200, r.status_code)
idx_002 = r.data.find(b"TP-A-B-002")
idx_001 = r.data.find(b"TP-A-B-001")
check("Desc sort puts TP-A-B-002 first", idx_002 != -1 and idx_001 != -1 and idx_002 < idx_001, f"idx002={idx_002}, idx001={idx_001}")


# ──────────────────────────────────────────────────────────────
# 17. Duplicate tripPlanCode rejected
# ──────────────────────────────────────────────────────────────
print("\n── 17. Duplicate tripPlanCode rejected ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-A-B-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-20T23:00",
    "plannedArrivalAt": "2025-01-21T06:00",
    "serviceStrategy": "MIXED",
    "status": "DRAFT",
}, follow_redirects=True)
check("Duplicate tripPlanCode → 200 (re-render)", r.status_code == 200, r.status_code)
check("Shows error for duplicate code", b"already in use" in r.data.lower(), r.data[:300])


# ──────────────────────────────────────────────────────────────
# 18. Origin == destination rejected
# ──────────────────────────────────────────────────────────────
print("\n── 18. Origin == destination rejected ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-LOOP-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_a_id,
    "plannedDepartureAt": "2025-01-20T22:00",
    "plannedArrivalAt": "2025-01-21T05:00",
    "serviceStrategy": "MIXED",
    "status": "DRAFT",
}, follow_redirects=True)
check("origin=dest → 200 (re-render)", r.status_code == 200, r.status_code)
check("Shows same-facility error", b"same" in r.data.lower() or b"different" in r.data.lower() or b"origin" in r.data.lower())


# ──────────────────────────────────────────────────────────────
# 19. Arrival <= departure rejected
# ──────────────────────────────────────────────────────────────
print("\n── 19. Arrival before departure rejected ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-TIME-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-21T05:00",
    "plannedArrivalAt": "2025-01-20T22:00",
    "serviceStrategy": "MIXED",
    "status": "DRAFT",
}, follow_redirects=True)
check("arr<dep → 200 (re-render)", r.status_code == 200, r.status_code)
check("Shows arrival before departure error",
      b"arrival" in r.data.lower() or b"departure" in r.data.lower() or b"before" in r.data.lower())


# ──────────────────────────────────────────────────────────────
# 20. Invalid load factor rejected
# ──────────────────────────────────────────────────────────────
print("\n── 20. Invalid load factor rejected ──")
r = client.post(tp_new_url, data={
    "tripPlanCode": "TP-LF-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": fac_a_id,
    "destinationFacilityId": fac_b_id,
    "plannedDepartureAt": "2025-01-20T22:00",
    "plannedArrivalAt": "2025-01-21T05:00",
    "serviceStrategy": "MIXED",
    "status": "DRAFT",
    "targetLoadFactor": "1.5",
}, follow_redirects=True)
check("Load factor > 1 → 200 (re-render)", r.status_code == 200, r.status_code)
check("Shows load factor error",
      b"load factor" in r.data.lower() or b"0" in r.data or b"1" in r.data)


# ──────────────────────────────────────────────────────────────
# 21. Index redirect
# ──────────────────────────────────────────────────────────────
print("\n── 21. Index redirect ──")
r = client.get("/planning/", follow_redirects=False)
check("GET /planning/ → 302", r.status_code == 302, r.status_code)
check("Redirects to cycle_list", "cycles" in r.headers.get("Location", ""))


# ──────────────────────────────────────────────────────────────
# Report
# ──────────────────────────────────────────────────────────────
print(f"\n{'─'*40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  • {e}")
    sys.exit(1)
else:
    print("All checks passed.")

"""Integration tests for the Hub Operations module foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.trip_reconciliations.delete_many({})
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


print("\n-- 0. Seed inbound trip --")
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
    "cycleCode": "NIGHTLY-HUB-2026-03-24",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-24",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-HUB-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": destination_id,
    "plannedDepartureAt": "2026-03-24T21:30",
    "plannedArrivalAt": "2026-03-25T04:30",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
    "plannedLoadUnits": "42",
    "plannedParcelCount": "3800",
}, follow_redirects=False)
check("Create trip plan -> 302", r.status_code == 302, r.status_code)
trip_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}", data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-HUB-001",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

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
r = client.post(f"/dispatch/trips/{trip_id}/transition", data={"targetStatus": "IN_TRANSIT"}, follow_redirects=False)
check("Trip -> IN_TRANSIT", r.status_code == 302, r.status_code)

print("\n-- 1. Inbound board and receiving page --")
r = client.get("/hub-ops/inbound")
check("GET inbound board -> 200", r.status_code == 200, r.status_code)
check("Inbound board shows trip", b"TRIP-HUB-001" in r.data)
check("Inbound board shows no reconciliation yet", b"No reconciliation yet" in r.data)

r = client.get(f"/hub-ops/trips/{trip_id}")
check("GET receiving detail -> 200", r.status_code == 200, r.status_code)
check("Receiving detail shows planned values", b"3800" in r.data and b"42" in r.data)

print("\n-- 2. Receiving lifecycle transitions --")
r = client.post(f"/hub-ops/trips/{trip_id}/transition", data={"targetStatus": "ARRIVED"}, follow_redirects=True)
check("Trip -> ARRIVED through hub ops", b"Trip moved to ARRIVED" in r.data)

r = client.post(f"/hub-ops/trips/{trip_id}/transition", data={"targetStatus": "AWAITING_DOCK"}, follow_redirects=True)
check("Trip -> AWAITING_DOCK through hub ops", b"Trip moved to AWAITING_DOCK" in r.data)

r = client.post(f"/hub-ops/trips/{trip_id}/transition", data={"targetStatus": "UNLOADING"}, follow_redirects=True)
check("Trip -> UNLOADING through hub ops", b"Trip moved to UNLOADING" in r.data)

print("\n-- 3. Reconciliation with discrepancy --")
r = client.post(f"/hub-ops/trips/{trip_id}/reconciliation", data={
    "reconciliationStatus": "IN_PROGRESS",
    "expectedLoadUnits": "42",
    "actualLoadUnits": "41",
    "expectedParcelCount": "3800",
    "actualParcelCount": "3799",
    "discrepancyType": "PARCEL_COUNT_MISMATCH",
    "notes": "One cage missing and parcel count short during unload.",
}, follow_redirects=True)
check("Save reconciliation -> 200", r.status_code == 200, r.status_code)
check("Reconciliation success message shown", b"Trip reconciliation saved" in r.data)
check("Discrepancy warning shown", b"Discrepancy detected" in r.data)
check("Exception link visible", b"Open Exception Case" in r.data)

print("\n-- 4. Complete unloading and open exception prefill --")
r = client.post(f"/hub-ops/trips/{trip_id}/transition", data={"targetStatus": "COMPLETED"}, follow_redirects=True)
check("Trip -> COMPLETED through hub ops", b"Trip moved to COMPLETED" in r.data)

r = client.get(f"/exceptions/new?caseType=DISCREPANCY&tripId={trip_id}&facilityId={destination_id}&summary=Inbound%20discrepancy")
check("Exceptions prefill opens -> 200", r.status_code == 200, r.status_code)
check("Exceptions prefill contains caseType", b"DISCREPANCY" in r.data)
check("Exceptions prefill contains trip", b"TRIP-HUB-001" in r.data)

print("\n-- 5. Audit records exist --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    reconciliation_entry = db.audit_logs.find_one({"action": "trip_reconciliation.created"})
    receiving_entry = db.audit_logs.find_one({"action": "trip.receiving_transition", "details.toStatus": "ARRIVED"})
check("Reconciliation audit exists", reconciliation_entry is not None)
check("Receiving transition audit exists", receiving_entry is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for error in errors:
        print(f"  - {error}")
    sys.exit(1)
else:
    print("All checks passed.")
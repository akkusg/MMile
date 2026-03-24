"""Integration tests for operator-facing Exception / Overflow scan handling page."""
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
    db.overflow_bins.delete_many({})
    db.handling_events.delete_many({})
    db.load_unit_items.delete_many({})
    db.load_units.delete_many({})
    db.trip_execution_checks.delete_many({})
    db.gate_assignments.delete_many({})
    db.gates.delete_many({})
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
r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "CLJ-HUB",
        "name": "Cluj Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Cluj",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create origin facility -> 302", r.status_code == 302, r.status_code)
origin_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "IAS-HUB",
        "name": "Iasi Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Iasi",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create destination facility -> 302", r.status_code == 302, r.status_code)
destination_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/lanes/new",
    data={
        "laneCode": "CLJ-IAS-LH",
        "laneType": "LINEHAUL",
        "isActive": "on",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "defaultDistanceKm": "390",
        "defaultDurationMin": "360",
    },
    follow_redirects=False,
)
check("Create lane -> 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/planning/cycles/new",
    data={
        "cycleCode": "NIGHTLY-DIV-2026-03-24",
        "cycleType": "NIGHTLY",
        "planningDate": "2026-03-24",
        "status": "IN_PROGRESS",
    },
    follow_redirects=False,
)
check("Create planning cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/planning/cycles/{cycle_id}/trip-plans/new",
    data={
        "tripPlanCode": "TP-DIV-001",
        "planningCycleId": cycle_id,
        "laneId": lane_id,
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "plannedDepartureAt": "2026-03-24T21:00",
        "plannedArrivalAt": "2026-03-25T02:20",
        "serviceStrategy": "MIXED",
        "plannedLoadUnits": "2",
        "status": "APPROVED",
    },
    follow_redirects=False,
)
check("Create trip plan -> 302", r.status_code == 302, r.status_code)
trip_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}",
    data={
        "tripPlanId": trip_plan_id,
        "tripCode": "TRIP-DIV-001",
        "assignedVehicleCode": "CJ-77-DIV",
        "driverName": "Andrei Pavel",
    },
    follow_redirects=False,
)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-DIV-001",
        "loadUnitType": "PALLET",
        "handlingMode": "GROUPED",
        "currentStatus": "LOADED",
        "groupBarcode": "GRP-DIV-001",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "tripId": trip_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create load unit 1 -> 302", r.status_code == 302, r.status_code)
load_unit_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/dispatch/load-units/new",
    data={
        "loadUnitCode": "LU-DIV-002",
        "loadUnitType": "CAGE",
        "handlingMode": "GROUPED",
        "currentStatus": "ALLOCATED_TO_TRIP",
        "groupBarcode": "GRP-DIV-002",
        "groupLabelStatus": "PRINTED",
        "originFacilityId": origin_id,
        "destinationFacilityId": destination_id,
        "tripId": trip_id,
        "currentFacilityId": origin_id,
    },
    follow_redirects=False,
)
check("Create load unit 2 -> 302", r.status_code == 302, r.status_code)
load_unit_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

with app.app_context():
    from app.extensions import get_db

    db = get_db()
    db.overflow_bins.insert_many(
        [
            {
                "binCode": "OVF-A1",
                "facilityId": ObjectId(origin_id),
                "binType": "OVERFLOW",
                "status": "ACTIVE",
                "notes": "Main overflow lane",
                "createdAt": datetime(2026, 3, 24, 21, 0),
                "updatedAt": datetime(2026, 3, 24, 21, 0),
            },
            {
                "binCode": "OVF-BLK",
                "facilityId": ObjectId(origin_id),
                "binType": "MANUAL_BIN",
                "status": "BLOCKED",
                "notes": "Temporarily blocked",
                "createdAt": datetime(2026, 3, 24, 21, 0),
                "updatedAt": datetime(2026, 3, 24, 21, 0),
            },
        ]
    )

print("\n-- 1. Open page and verify links --")
r = client.get(f"/hub-ops/exception-overflow-scan?tripId={trip_id}")
check("Exception/overflow page -> 200", r.status_code == 200, r.status_code)
check("Page title rendered", b"Exception / Overflow Scan" in r.data)
check("Trip context rendered", b"TRIP-DIV-001" in r.data)

r = client.get(f"/hub-ops/trips/{trip_id}/load-scan")
check("Load scan page -> 200", r.status_code == 200, r.status_code)
check("Load scan includes diversion link", b"Exception / Overflow" in r.data)

r = client.get(f"/hub-ops/trips/{trip_id}/unload-scan")
check("Unload scan page -> 200", r.status_code == 200, r.status_code)
check("Unload scan includes diversion link", b"Exception / Overflow" in r.data)

r = client.get(f"/dispatch/load-units/{load_unit_1_id}")
check("Load unit detail -> 200", r.status_code == 200, r.status_code)
check("Load unit detail includes diversion link", b"Exception / Overflow" in r.data)

r = client.get("/hub-ops/handling-events")
check("Handling events list -> 200", r.status_code == 200, r.status_code)
check("Handling events includes diversion link", b"Exception / Overflow Scan" in r.data)

print("\n-- 2. Unknown code fails with clear feedback --")
r = client.post(
    "/hub-ops/exception-overflow-scan",
    data={
        "tripId": trip_id,
        "operatorName": "Mara Ionescu",
        "operatorCode": "OP-DIV-01",
        "deviceCode": "DV-EDGE-1",
        "scanCode": "NOT-KNOWN-999",
        "diversionAction": "SEND_TO_EXCEPTION",
        "reasonCode": "UNKNOWN_BARCODE",
    },
    follow_redirects=True,
)
check("Unknown code action returns 200", r.status_code == 200, r.status_code)
check("Unknown code feedback shown", b"Unknown code" in r.data)

print("\n-- 3. Send to exception with case creation --")
r = client.post(
    "/hub-ops/exception-overflow-scan",
    data={
        "tripId": trip_id,
        "operatorName": "Mara Ionescu",
        "operatorCode": "OP-DIV-01",
        "deviceCode": "DV-EDGE-1",
        "scanCode": "LU-DIV-001",
        "diversionAction": "SEND_TO_EXCEPTION",
        "reasonCode": "DAMAGED",
        "createExceptionCase": "on",
        "caseSummary": "Damaged pallet discovered",
        "caseDetails": "Outer wrap torn and unstable",
        "actionNotes": "Move to damage hold",
    },
    follow_redirects=True,
)
check("Exception diversion returns 200", r.status_code == 200, r.status_code)
check("Exception diversion feedback shown", b"Sent to exception" in r.data)
check("Created exception case button shown", b"Open Exception Case" in r.data)

print("\n-- 4. Send to overflow with active bin --")
with app.app_context():
    from app.extensions import get_db

    db = get_db()
    active_bin = db.overflow_bins.find_one({"binCode": "OVF-A1"})
    blocked_bin = db.overflow_bins.find_one({"binCode": "OVF-BLK"})

r = client.post(
    "/hub-ops/exception-overflow-scan",
    data={
        "tripId": trip_id,
        "operatorName": "Mara Ionescu",
        "operatorCode": "OP-DIV-01",
        "deviceCode": "DV-EDGE-1",
        "scanCode": "GRP-DIV-002",
        "diversionAction": "SEND_TO_OVERFLOW",
        "reasonCode": "OVERFLOW_CAPACITY",
        "overflowBinId": str(active_bin["_id"]),
        "actionNotes": "No sorter capacity in lane 4",
    },
    follow_redirects=True,
)
check("Overflow diversion returns 200", r.status_code == 200, r.status_code)
check("Overflow diversion feedback shown", b"Sent to overflow" in r.data)
check("Assigned bin appears in message", b"OVF-A1" in r.data)

print("\n-- 5. Blocked bin is rejected --")
r = client.post(
    "/hub-ops/exception-overflow-scan",
    data={
        "tripId": trip_id,
        "operatorName": "Mara Ionescu",
        "operatorCode": "OP-DIV-01",
        "deviceCode": "DV-EDGE-1",
        "scanCode": "LU-DIV-002",
        "diversionAction": "SEND_TO_OVERFLOW",
        "reasonCode": "SORTER_REJECT",
        "overflowBinId": str(blocked_bin["_id"]),
    },
    follow_redirects=True,
)
check("Blocked bin request returns 200", r.status_code == 200, r.status_code)
check("Blocked bin validation visible", b"must be ACTIVE" in r.data)

print("\n-- 6. Database assertions --")
with app.app_context():
    from app.extensions import get_db

    db = get_db()
    lu1 = db.load_units.find_one({"_id": ObjectId(load_unit_1_id)})
    lu2 = db.load_units.find_one({"_id": ObjectId(load_unit_2_id)})
    sent_exception = db.handling_events.find_one(
        {
            "loadUnitId": ObjectId(load_unit_1_id),
            "eventType": "SENT_TO_EXCEPTION",
        }
    )
    sent_overflow = db.handling_events.find_one(
        {
            "loadUnitId": ObjectId(load_unit_2_id),
            "eventType": "SENT_TO_OVERFLOW",
        }
    )
    created_case = db.exception_cases.find_one({"loadUnitId": load_unit_1_id})
    audit_apply = db.audit_logs.find_one({"action": "load_unit.exception_overflow_scan_applied", "entity_id": load_unit_1_id})

check("Load unit 1 moved to EXCEPTION_HOLD", lu1 and lu1.get("currentStatus") == "EXCEPTION_HOLD", lu1.get("currentStatus") if lu1 else None)
check("Load unit 2 moved to EXCEPTION_HOLD", lu2 and lu2.get("currentStatus") == "EXCEPTION_HOLD", lu2.get("currentStatus") if lu2 else None)
check("Sent-to-exception event exists", sent_exception is not None)
check("Sent-to-overflow event exists", sent_overflow is not None)
check("Overflow event note includes bin", sent_overflow and "OVF-A1" in (sent_overflow.get("notes") or ""), sent_overflow.get("notes") if sent_overflow else None)
check("Exception case created", created_case is not None)
check("Audit log exists for diversion", audit_apply is not None)

if errors:
    print("\nFAILED checks:")
    for e in errors:
        print(" -", e)
    raise SystemExit(1)

print("\nAll checks passed.")

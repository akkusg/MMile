"""Integration tests for Dispatch Load Unit grouping and membership foundation."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.load_unit_items.delete_many({})
    db.load_units.delete_many({})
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


print("\n-- 0. Seed facilities, lane and trip --")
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
dest_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/network/facilities/new", data={
    "facilityCode": "TMS-HUB",
    "name": "Timisoara Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Timisoara",
    "address": "Calea Lugojului 33",
    "timezone": "Europe/Bucharest",
    "latitude": "45.75",
    "longitude": "21.23",
    "isActive": "on",
}, follow_redirects=False)
check("Create third facility -> 302", r.status_code == 302, r.status_code)
current_facility_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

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
check("Create lane -> 302", r.status_code == 302, r.status_code)
lane_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post("/planning/cycles/new", data={
    "cycleCode": "NIGHTLY-RO-2026-03-23",
    "cycleType": "NIGHTLY",
    "planningDate": "2026-03-23",
    "status": "IN_PROGRESS",
}, follow_redirects=False)
check("Create planning cycle -> 302", r.status_code == 302, r.status_code)
cycle_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/planning/cycles/{cycle_id}/trip-plans/new", data={
    "tripPlanCode": "TP-BUH-CND-LU-001",
    "planningCycleId": cycle_id,
    "laneId": lane_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "plannedDepartureAt": "2026-03-23T21:30",
    "plannedArrivalAt": "2026-03-24T04:30",
    "serviceStrategy": "MIXED",
    "status": "APPROVED",
}, follow_redirects=False)
check("Create trip plan -> 302", r.status_code == 302, r.status_code)
trip_plan_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/trips/new/from-trip-plan/{trip_plan_id}", data={
    "tripPlanId": trip_plan_id,
    "tripCode": "TRIP-BUH-CND-LU-001",
    "assignedVehicleCode": "B-111-LU",
    "driverName": "Driver LU",
}, follow_redirects=False)
check("Create trip -> 302", r.status_code == 302, r.status_code)
trip_url = r.headers.get("Location", "")
trip_id = trip_url.rstrip("/").split("/")[-1]

print("\n-- 1. Create grouped parent load unit --")
r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-PALLET-001",
    "loadUnitType": "PALLET",
    "handlingMode": "GROUPED",
    "currentStatus": "CREATED",
    "groupBarcode": "GRP-BC-001",
    "groupQrCode": "GRP-QR-001",
    "groupLabelStatus": "PRINTED",
    "groupLabelPrintedAt": "2026-03-23T18:30",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "currentFacilityId": current_facility_id,
    "tripId": trip_id,
    "sealed": "on",
    "weightKg": "450",
    "volumeM3": "2.500",
    "parcelCount": "100",
    "notes": "Grouped pallet",
}, follow_redirects=False)
check("Create grouped parent load unit -> 302", r.status_code == 302, r.status_code)
parent_url = r.headers.get("Location", "")
parent_id = parent_url.rstrip("/").split("/")[-1]

r = client.get(parent_url)
check("Grouped parent detail -> 200", r.status_code == 200, r.status_code)
check("Parent shows barcode", b"GRP-BC-001" in r.data)
check("Parent shows handling mode", b"GROUPED" in r.data)
check("Parent linked trip shown", b"TRIP-BUH-CND-LU-001" in r.data)

print("\n-- 2. Create nested child load unit with parent --")
r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-BAG-001",
    "loadUnitType": "BAG",
    "handlingMode": "NESTED_GROUP",
    "currentStatus": "CREATED",
    "groupBarcode": "GRP-BC-CHILD-001",
    "groupLabelStatus": "ATTACHED",
    "parentLoadUnitId": parent_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "tripId": trip_id,
    "parcelCount": "25",
    "notes": "Child bag",
}, follow_redirects=False)
check("Create nested child load unit -> 302", r.status_code == 302, r.status_code)
child_url = r.headers.get("Location", "")
child_id = child_url.rstrip("/").split("/")[-1]

r = client.get(child_url)
check("Child detail -> 200", r.status_code == 200, r.status_code)
check("Child shows parent", b"LU-PALLET-001" in r.data)

print("\n-- 3. Add membership items to parent --")
r = client.post(f"/dispatch/load-units/{parent_id}/items", data={
    "itemType": "LOAD_UNIT",
    "itemRefId": child_id,
    "quantity": "1",
}, follow_redirects=True)
check("Add LOAD_UNIT membership -> 200", r.status_code == 200, r.status_code)
check("Membership table shows child", b"LU-BAG-001" in r.data)

r = client.post(f"/dispatch/load-units/{parent_id}/items", data={
    "itemType": "SHIPMENT",
    "itemRefId": "SHP-RO-001",
    "quantity": "12",
}, follow_redirects=True)
check("Add SHIPMENT membership -> 200", r.status_code == 200, r.status_code)
check("Membership table shows shipment ref", b"SHP-RO-001" in r.data)

print("\n-- 4. Membership update and delete --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    parent_oid = db.load_units.find_one({"loadUnitCode": "LU-PALLET-001"})["_id"]
    shipment_item = db.load_unit_items.find_one({"loadUnitId": parent_oid, "itemType": "SHIPMENT"})
shipment_item_id = str(shipment_item["_id"])

r = client.post(f"/dispatch/load-units/{parent_id}/items/{shipment_item_id}", data={
    "quantity": "15",
}, follow_redirects=True)
check("Update membership quantity -> 200", r.status_code == 200, r.status_code)
check("Updated quantity visible", b"15" in r.data)

r = client.post(f"/dispatch/load-units/{parent_id}/items/{shipment_item_id}/delete", follow_redirects=True)
check("Delete membership item -> 200", r.status_code == 200, r.status_code)
check("Removed shipment ref from table", b"SHP-RO-001" not in r.data)

print("\n-- 5. Circular and recursive validations --")
r = client.post(f"/dispatch/load-units/{parent_id}/edit", data={
    "loadUnitCode": "LU-PALLET-001",
    "loadUnitType": "PALLET",
    "handlingMode": "GROUPED",
    "currentStatus": "ALLOCATED_TO_TRIP",
    "groupBarcode": "GRP-BC-001",
    "groupQrCode": "GRP-QR-001",
    "groupLabelStatus": "ATTACHED",
    "groupLabelPrintedAt": "2026-03-23T18:30",
    "parentLoadUnitId": child_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "currentFacilityId": current_facility_id,
    "tripId": trip_id,
    "sealed": "on",
    "weightKg": "450",
    "volumeM3": "2.500",
    "parcelCount": "100",
    "notes": "Grouped pallet",
}, follow_redirects=True)
check("Circular parent relation rejected", b"Circular parent-child" in r.data)

r = client.post(f"/dispatch/load-units/{child_id}/items", data={
    "itemType": "LOAD_UNIT",
    "itemRefId": parent_id,
    "quantity": "1",
}, follow_redirects=True)
check("Recursive containment rejected", b"Recursive containment" in r.data)

print("\n-- 6. LOOSE handling cannot contain items --")
r = client.post("/dispatch/load-units/new", data={
    "loadUnitCode": "LU-LOOSE-001",
    "loadUnitType": "BULK",
    "handlingMode": "LOOSE",
    "currentStatus": "CREATED",
    "groupLabelStatus": "NOT_REQUIRED",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "tripId": trip_id,
    "parcelCount": "8",
}, follow_redirects=False)
check("Create loose load unit -> 302", r.status_code == 302, r.status_code)
loose_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(f"/dispatch/load-units/{loose_id}/items", data={
    "itemType": "SHIPMENT",
    "itemRefId": "SHP-LOOSE-001",
    "quantity": "2",
}, follow_redirects=True)
check("Loose membership rejected", b"LOOSE Load Unit cannot contain membership items" in r.data)

r = client.post(f"/dispatch/load-units/{child_id}/edit", data={
    "loadUnitCode": "LU-BAG-001",
    "loadUnitType": "BAG",
    "handlingMode": "NESTED_GROUP",
    "currentStatus": "ALLOCATED_TO_TRIP",
    "groupBarcode": "GRP-BC-CHILD-001",
    "groupLabelStatus": "REPLACED",
    "parentLoadUnitId": parent_id,
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "tripId": trip_id,
    "parcelCount": "30",
    "notes": "Child bag updated",
}, follow_redirects=False)
check("Successful load unit update -> 302", r.status_code == 302, r.status_code)

print("\n-- 7. List filters and indicators --")
r = client.get("/dispatch/load-units?handlingMode=GROUPED&assignment=ASSIGNED&sortBy=loadUnitCode&sortDir=asc")
check("Load units list -> 200", r.status_code == 200, r.status_code)
check("Handling mode filter present", b"Handling Mode" in r.data)
check("Grouped summary card present", b"Grouped" in r.data and b"Nested" in r.data)
check("Label indicator visible", b"Yes" in r.data)
check("Parent indicator shown", b"LU-PALLET-001" in r.data)

print("\n-- 8. Trip detail integration still visible --")
r = client.get(trip_url)
check("Trip detail -> 200", r.status_code == 200, r.status_code)
check("Related load unit section visible", b"Related Load Units" in r.data)
check("Handling mode shown on trip detail", b"GROUPED" in r.data or b"NESTED_GROUP" in r.data)

print("\n-- 9. Audit logs --")
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    parent_doc = db.load_units.find_one({"loadUnitCode": "LU-PALLET-001"})
    created_audit = db.audit_logs.find_one({"action": "load_unit.created", "entity_id": str(parent_doc["_id"])})
    updated_audit = db.audit_logs.find_one({"action": "load_unit.updated"})
    item_create_audit = db.audit_logs.find_one({"action": "load_unit_item.created"})
    item_update_audit = db.audit_logs.find_one({"action": "load_unit_item.updated"})
    item_delete_audit = db.audit_logs.find_one({"action": "load_unit_item.deleted"})

check("Load unit create audit exists", created_audit is not None)
check("Load unit update audit exists", updated_audit is not None)
check("Membership create audit exists", item_create_audit is not None)
check("Membership update audit exists", item_update_audit is not None)
check("Membership delete audit exists", item_delete_audit is not None)

print(f"\n{'-' * 40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  - {e}")
    sys.exit(1)
else:
    print("All checks passed.")

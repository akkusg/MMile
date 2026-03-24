"""Integration tests for overflow bin management pages in Hub Ops."""
import sys

sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

with app.app_context():
    from app.extensions import get_db

    db = get_db()
    db.overflow_bins.delete_many({})
    db.audit_logs.delete_many({})
    db.facilities.delete_many({})

errors = []


def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


print("\n-- 0. Seed facilities --")
r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "BAY-HUB",
        "name": "Baia Mare Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Baia Mare",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create facility 1 -> 302", r.status_code == 302, r.status_code)
facility_1_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

r = client.post(
    "/network/facilities/new",
    data={
        "facilityCode": "ORA-HUB",
        "name": "Oradea Hub",
        "facilityType": "HUB",
        "countryCode": "RO",
        "city": "Oradea",
        "isActive": "on",
    },
    follow_redirects=False,
)
check("Create facility 2 -> 302", r.status_code == 302, r.status_code)
facility_2_id = r.headers.get("Location", "").rstrip("/").split("/")[-1]

print("\n-- 1. List/new/detail screens --")
r = client.get("/hub-ops/overflow-bins")
check("Overflow bins list -> 200", r.status_code == 200, r.status_code)
check("List title visible", b"Overflow Bins" in r.data)

r = client.get("/hub-ops/overflow-bins/new")
check("New overflow bin form -> 200", r.status_code == 200, r.status_code)

r = client.post(
    "/hub-ops/overflow-bins/new",
    data={
        "binCode": "OVF-MAIN-01",
        "facilityId": facility_1_id,
        "binType": "OVERFLOW",
        "status": "ACTIVE",
        "notes": "Primary overflow lane",
    },
    follow_redirects=False,
)
check("Create overflow bin -> 302", r.status_code == 302, r.status_code)
bin_detail_url = r.headers.get("Location", "")
bin_id = bin_detail_url.rstrip("/").split("/")[-1]

r = client.get(bin_detail_url)
check("Overflow bin detail -> 200", r.status_code == 200, r.status_code)
check("Detail shows code", b"OVF-MAIN-01" in r.data)
check("Detail shows notes", b"Primary overflow lane" in r.data)

print("\n-- 2. Validation and uniqueness --")
r = client.post(
    "/hub-ops/overflow-bins/new",
    data={
        "binCode": "OVF-MAIN-01",
        "facilityId": facility_1_id,
        "binType": "MANUAL_BIN",
        "status": "ACTIVE",
        "notes": "Duplicate should fail",
    },
    follow_redirects=True,
)
check("Duplicate bin code blocked", b"already exists" in r.data)

r = client.post(
    "/hub-ops/overflow-bins/new",
    data={
        "binCode": "OVF-BAD-01",
        "facilityId": facility_1_id,
        "binType": "NOPE",
        "status": "ACTIVE",
        "notes": "Bad type",
    },
    follow_redirects=True,
)
check("Invalid bin type blocked", b"Invalid overflow bin type" in r.data)

print("\n-- 3. Edit and filtering --")
r = client.post(
    f"/hub-ops/overflow-bins/{bin_id}/edit",
    data={
        "binCode": "OVF-MAIN-01",
        "facilityId": facility_1_id,
        "binType": "EXCEPTION_HOLD",
        "status": "BLOCKED",
        "notes": "Blocked for maintenance",
    },
    follow_redirects=False,
)
check("Edit overflow bin -> 302", r.status_code == 302, r.status_code)

r = client.get("/hub-ops/overflow-bins?status=BLOCKED")
check("Status filter works -> 200", r.status_code == 200, r.status_code)
check("Blocked row visible", b"OVF-MAIN-01" in r.data)

r = client.post(
    "/hub-ops/overflow-bins/new",
    data={
        "binCode": "OVF-ORA-01",
        "facilityId": facility_2_id,
        "binType": "MANUAL_BIN",
        "status": "INACTIVE",
        "notes": "Backup bin",
    },
    follow_redirects=False,
)
check("Create inactive overflow bin -> 302", r.status_code == 302, r.status_code)

r = client.get("/hub-ops/overflow-bins")
check("Default list hides inactive bins", b"OVF-ORA-01" not in r.data)

r = client.get("/hub-ops/overflow-bins?show_inactive=1")
check("Show inactive includes row", b"OVF-ORA-01" in r.data)

print("\n-- 4. Audit assertions --")
with app.app_context():
    from app.extensions import get_db

    db = get_db()
    created_audit = db.audit_logs.find_one({"action": "overflow_bin.created"})
    updated_audit = db.audit_logs.find_one({"action": "overflow_bin.updated", "entity_id": bin_id})

check("Overflow bin create audit exists", created_audit is not None)
check("Overflow bin update audit exists", updated_audit is not None)

if errors:
    print("\nFAILED checks:")
    for e in errors:
        print(" -", e)
    raise SystemExit(1)

print("\nAll checks passed.")

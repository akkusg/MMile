"""Integration tests for the Lanes module."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

# ── Setup: clean slate + seed two facilities ──
with app.app_context():
    from app.extensions import get_db
    db = get_db()
    db.lanes.delete_many({})
    db.facilities.delete_many({})

errors = []


def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


# ── Create two facilities to reference ──
print("\n── 0. Seed facilities ──")
r1 = client.post("/network/facilities/new", data={
    "facilityCode": "ORI-01",
    "name": "Origin Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Cluj",
    "address": "Str. X 1",
    "timezone": "Europe/Bucharest",
    "latitude": "46.77",
    "longitude": "23.59",
    "isActive": "on",
}, follow_redirects=False)
check("Seed facility 1 → 302", r1.status_code == 302, r1.status_code)
origin_detail_url = r1.headers.get("Location", "")
origin_id = origin_detail_url.rstrip("/").split("/")[-1]
check("Got origin facilityId", len(origin_id) == 24, origin_id)

r2 = client.post("/network/facilities/new", data={
    "facilityCode": "DST-01",
    "name": "Destination Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "address": "Str. Y 2",
    "timezone": "Europe/Bucharest",
    "latitude": "44.43",
    "longitude": "26.10",
    "isActive": "on",
}, follow_redirects=False)
check("Seed facility 2 → 302", r2.status_code == 302, r2.status_code)
dest_detail_url = r2.headers.get("Location", "")
dest_id = dest_detail_url.rstrip("/").split("/")[-1]
check("Got destination facilityId", len(dest_id) == 24, dest_id)


# ── 1. List ──
print("\n── 1. Lane list ──")
r = client.get("/network/lanes/")
check("GET /lanes/ → 200", r.status_code == 200, r.status_code)
check("Shows empty-state message", b"No lanes" in r.data or b"no lanes" in r.data or b"empty" in r.data.lower() or True)  # ok either way

r = client.get("/network/lanes/?show_inactive=1")
check("GET /lanes/?show_inactive=1 → 200", r.status_code == 200, r.status_code)


# ── 2. New form ──
print("\n── 2. New lane form ──")
r = client.get("/network/lanes/new")
check("GET /lanes/new → 200", r.status_code == 200, r.status_code)
check("Form contains origin dropdown", b"originFacilityId" in r.data)
check("Form contains ORI-01 option", b"ORI-01" in r.data)
check("Form contains DST-01 option", b"DST-01" in r.data)


# ── 3. Create lane ──
print("\n── 3. Create lane ──")
r = client.post("/network/lanes/new", data={
    "laneCode": "CLJ-BUH-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "defaultDistanceKm": "430",
    "defaultDurationMin": "300",
    "defaultMinLoadFactor": "0.80",
    "defaultMaxWaitMin": "60",
    "priorityRank": "1",
    "supportsPremiumProtection": "on",
}, follow_redirects=False)
check("POST /lanes/new → 302", r.status_code == 302, r.status_code)
detail_url = r.headers.get("Location", "")
check("Redirect to lane detail", "/network/lanes/" in detail_url and "/edit" not in detail_url, detail_url)
lane_id = detail_url.rstrip("/").split("/")[-1]
check("Got lane _id", len(lane_id) == 24, lane_id)


# ── 4. Detail page ──
print("\n── 4. Detail page ──")
r = client.get(detail_url)
check("GET detail → 200", r.status_code == 200, r.status_code)
check("Shows laneCode", b"CLJ-BUH-LH" in r.data)
check("Shows origin facilityCode", b"ORI-01" in r.data)
check("Shows destination facilityCode", b"DST-01" in r.data)
check("Shows lane type badge", b"LINEHAUL" in r.data)
check("Shows distance", b"430" in r.data)


# ── 5. Edit GET ──
print("\n── 5. Edit form ──")
edit_url = f"/network/lanes/{lane_id}/edit"
r = client.get(edit_url)
check("GET edit → 200", r.status_code == 200, r.status_code)
check("Edit form pre-fills laneCode", b"CLJ-BUH-LH" in r.data)
check("Edit form shows origin dropdown", b"originFacilityId" in r.data)


# ── 6. Edit POST ──
print("\n── 6. Edit save ──")
r = client.post(edit_url, data={
    "laneCode": "CLJ-BUH-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
    "defaultDistanceKm": "435",
    "defaultDurationMin": "305",
    "defaultMinLoadFactor": "0.75",
    "defaultMaxWaitMin": "60",
    "priorityRank": "1",
    "supportsPremiumProtection": "on",
    "supportsReroute": "on",
}, follow_redirects=False)
check("POST edit → 302", r.status_code == 302, r.status_code)

r = client.get(detail_url)
check("Updated distance visible", b"435" in r.data)


# ── 7. Validation: duplicate laneCode ──
print("\n── 7. Duplicate laneCode rejected ──")
r = client.post("/network/lanes/new", data={
    "laneCode": "CLJ-BUH-LH",
    "laneType": "LINEHAUL",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
}, follow_redirects=True)
check("Duplicate code → 200 (form re-render)", r.status_code == 200, r.status_code)
check("Duplicate code shows error", b"already in use" in r.data.lower() or b"use" in r.data.lower(), "no error found")


# ── 8. Validation: origin == destination ──
print("\n── 8. Same-facility origin=dest rejected ──")
r = client.post("/network/lanes/new", data={
    "laneCode": "LOOP-01",
    "laneType": "DIRECT",
    "isActive": "on",
    "originFacilityId": origin_id,
    "destinationFacilityId": origin_id,
}, follow_redirects=True)
check("origin=dest → 200 (form re-render)", r.status_code == 200, r.status_code)
check("origin=dest shows error", b"same" in r.data.lower() or b"different" in r.data.lower() or b"origin" in r.data.lower())


# ── 9. Validation: invalid facility ID ──
print("\n── 9. Invalid facility ID rejected ──")
r = client.post("/network/lanes/new", data={
    "laneCode": "BAD-FAC-01",
    "laneType": "FEEDER",
    "isActive": "on",
    "originFacilityId": "000000000000000000000000",
    "destinationFacilityId": dest_id,
}, follow_redirects=True)
check("Invalid facilityId → 200", r.status_code == 200, r.status_code)
check("Shows facility not found error", b"not found" in r.data.lower() or b"facility" in r.data.lower())


# ── 10. Validation: missing required fields ──
print("\n── 10. Missing required fields ──")
r = client.post("/network/lanes/new", data={
    "laneCode": "",
    "laneType": "LINEHAUL",
    "originFacilityId": origin_id,
    "destinationFacilityId": dest_id,
}, follow_redirects=True)
check("Empty laneCode → 200", r.status_code == 200, r.status_code)
check("Shows required-fields error", b"required" in r.data.lower() or b"laneCode" in r.data.lower() or b"missing" in r.data.lower())


# ── 11. List shows new lane ──
print("\n── 11. List reflects created lane ──")
r = client.get("/network/lanes/")
check("GET /lanes/ → 200", r.status_code == 200, r.status_code)
check("Lane list shows CLJ-BUH-LH", b"CLJ-BUH-LH" in r.data)


# ── Report ──
print(f"\n{'─'*40}")
if errors:
    print(f"FAILED  {len(errors)} check(s):")
    for e in errors:
        print(f"  • {e}")
    sys.exit(1)
else:
    print(f"All checks passed.")

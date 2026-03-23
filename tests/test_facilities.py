"""Quick integration test for the Facilities module."""
import sys
sys.path.insert(0, "/Users/gba/Development/MMile")

from app import create_app

app = create_app("testing")
client = app.test_client()

# Clean up facilities from any previous test run.
with app.app_context():
    from app.extensions import get_db
    get_db().facilities.delete_many({})
    get_db().audit_logs.delete_many({})

errors = []

def check(label, condition, detail=""):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {detail}")
        errors.append(label)


print("\n── 1. Create facility ──")
r = client.post("/network/facilities/new", data={
    "facilityCode": "BUH-HUB-01",
    "name": "Bucharest Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "address": "Soseaua Chitilei 284",
    "timezone": "Europe/Bucharest",
    "latitude": "44.4268",
    "longitude": "26.1025",
    "isActive": "on",
    "defaultInboundCutoffTime": "22:00",
    "defaultOutboundCutoffTime": "23:30",
    "defaultSortWindowStart": "23:00",
    "defaultSortWindowEnd": "05:00",
    "hasAutomatedSorter": "on",
    "sorterName": "SORTER-ALPHA",
    "sorterType": "Cross-belt",
    "sorterCapacityPerHour": "12000",
    "sorterMaxChuteCount": "180",
    "sorterInductionLineCount": "6",
    "sorterSupportsBarcode": "on",
    "sorterSupportsQrCode": "on",
    "sorterScanningMode": "BARCODE_AND_QR",
    "sorterRulesNotes": "Night wave starts at chute group A.",
    "sorterIsActive": "on",
}, follow_redirects=False)
check("POST /facilities/new → 302", r.status_code == 302, r.status_code)
detail_url = r.headers.get("Location", "")
check("Redirect to detail URL", "/network/facilities/" in detail_url, detail_url)

print("\n── 2. Detail page ──")
r = client.get(detail_url)
check("GET detail → 200", r.status_code == 200, r.status_code)
check("Detail shows facilityCode", b"BUH-HUB-01" in r.data)
check("Detail shows name", b"Bucharest Hub" in r.data)
check("Detail shows sorter section", b"Sorter Capabilities" in r.data)
check("Detail shows scanning mode", b"BARCODE_AND_QR" in r.data)

print("\n── 3. Edit page ──")
edit_url = detail_url + "/edit"
r = client.get(edit_url)
check("GET edit → 200", r.status_code == 200, r.status_code)
check("Form pre-fills facilityCode", b"BUH-HUB-01" in r.data)

r = client.post(edit_url, data={
    "facilityCode": "BUH-HUB-01",
    "name": "Bucharest Hub (Updated)",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "isActive": "on",
    "hasAutomatedSorter": "on",
    "sorterName": "SORTER-ALPHA",
    "sorterType": "Cross-belt",
    "sorterCapacityPerHour": "15000",
    "sorterMaxChuteCount": "200",
    "sorterInductionLineCount": "8",
    "sorterSupportsBarcode": "on",
    "sorterSupportsQrCode": "on",
    "sorterScanningMode": "MIXED",
    "sorterRulesNotes": "Updated sorter parameters.",
    "sorterIsActive": "on",
}, follow_redirects=False)
check("POST edit → 302", r.status_code == 302, r.status_code)

r = client.get(detail_url)
check("Updated name appears", b"Bucharest Hub (Updated)" in r.data)
check("Updated scanning mode appears", b"MIXED" in r.data)

print("\n── 3b. Sorter required validation ──")
r = client.post("/network/facilities/new", data={
    "facilityCode": "TMR-HUB-01",
    "name": "Timisoara Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Timisoara",
    "isActive": "on",
    "hasAutomatedSorter": "on",
    "sorterScanningMode": "BARCODE_ONLY",
}, follow_redirects=False)
check("Sorter enabled without capacity -> 200", r.status_code == 200, r.status_code)
check("Sorter capacity required error", b"sorterCapacityPerHour is required" in r.data)

print("\n── 3c. Sorter active constraint ──")
r = client.post("/network/facilities/new", data={
    "facilityCode": "IAS-HUB-01",
    "name": "Iasi Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Iasi",
    "isActive": "on",
    "sorterIsActive": "on",
}, follow_redirects=False)
check("sorterIsActive true without sorter -> 200", r.status_code == 200, r.status_code)
check("sorterIsActive constraint error", b"sorterIsActive cannot be true" in r.data)

print("\n── 4. Duplicate facilityCode rejected ──")
r = client.post("/network/facilities/new", data={
    "facilityCode": "BUH-HUB-01",
    "name": "Duplicate Hub",
    "facilityType": "HUB",
    "countryCode": "RO",
    "city": "Bucharest",
    "isActive": "on",
}, follow_redirects=False)
check("Duplicate → 200 (re-renders form)", r.status_code == 200, r.status_code)
check("Error message in response", b"already in use" in r.data)

print("\n── 5. Missing required fields ──")
r = client.post("/network/facilities/new", data={
    "facilityCode": "CLJ-DEP-01",
}, follow_redirects=False)
check("Missing fields → 200", r.status_code == 200, r.status_code)
check("Missing fields error shown", b"Missing required" in r.data)

print("\n── 6. List page ──")
r = client.get("/network/facilities/")
check("GET list → 200", r.status_code == 200, r.status_code)
check("List shows facility", b"BUH-HUB-01" in r.data)
check("List shows sorter indicator", b"Automated" in r.data)

r = client.get("/network/facilities/?show_inactive=1")
check("GET list with show_inactive → 200", r.status_code == 200, r.status_code)

print("\n── 7. Sorter update audit ──")
with app.app_context():
    from app.extensions import get_db
    audit = get_db().audit_logs.find_one({"action": "facility.sorter_config_updated", "entity_type": "Facility"})
check("Sorter configuration audit exists", audit is not None)

print()
if errors:
    print(f"FAILED: {len(errors)} check(s) failed — {errors}")
    sys.exit(1)
else:
    print("All checks passed.")

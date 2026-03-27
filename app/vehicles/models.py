"""
Vehicles collection — master data for planning and execution support.

{
    "_id": ObjectId,
    "vehicleCode": str,                 # unique
    "vehicleType": str,                 # VehicleType enum value
    "plateNumber": str | None,          # unique when provided
    "homeFacilityId": ObjectId,         # ref -> facilities._id
    "currentFacilityId": ObjectId | None,
    "capacityWeightKg": float | None,
    "capacityVolumeM3": float | None,
    "capacityLoadUnits": int | None,
    "status": str,                      # VehicleStatus enum value
    "ownershipType": str,               # VehicleOwnershipType enum value
    "carrierName": str | None,
    "adrCertified": bool,
    "allowedAdrClasses": list[str],
    "supportsLinehaul": bool,
    "supportsFeeder": bool,
    "isActive": bool,
    "notes": str | None,
    "createdAt": datetime,
    "updatedAt": datetime,
}
"""


def ensure_indexes(db):
    vehicles = db.vehicles
    vehicles.create_index("vehicleCode", unique=True, name="ux_vehicle_code")
    # Sparse unique index keeps uniqueness only when plateNumber is present.
    vehicles.create_index("plateNumber", unique=True, sparse=True, name="ux_vehicle_plate_sparse")
    vehicles.create_index("vehicleType", name="ix_vehicle_type")
    vehicles.create_index("status", name="ix_vehicle_status")
    vehicles.create_index("ownershipType", name="ix_vehicle_ownership")
    vehicles.create_index("currentFacilityId", name="ix_vehicle_current_facility")
    vehicles.create_index("isActive", name="ix_vehicle_is_active")
    vehicles.create_index("createdAt", name="ix_vehicle_created_at")

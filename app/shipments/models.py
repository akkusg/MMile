"""
Shipments collection transport profile extension.

Existing shipment fields are preserved. This module adds transport/safety fields:
- isAdr
- unNumber
- properShippingName
- adrClass
- subsidiaryRiskClasses
- packingGroup
- limitedQuantityFlag
- exceptedQuantityFlag
- requiresSegregation
- requiresDedicatedVehicle
- specialHandlingNotes
- servicePriority
- transportProfileStatus
- createdAt
- updatedAt
"""


def ensure_indexes(db):
    shipments = db.shipments
    shipments.create_index("shipmentNo", unique=True, name="ux_shipment_no")
    shipments.create_index("originFacilityId", name="ix_shipment_origin_facility")
    shipments.create_index("destinationFacilityId", name="ix_shipment_destination_facility")
    shipments.create_index("servicePriority", name="ix_shipment_service_priority")
    shipments.create_index("isAdr", name="ix_shipment_is_adr")
    shipments.create_index("transportProfileStatus", name="ix_shipment_transport_profile_status")
    shipments.create_index("requiresDedicatedVehicle", name="ix_shipment_requires_dedicated")
    shipments.create_index("createdAt", name="ix_shipment_created_at")

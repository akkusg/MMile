"""Dispatch models and index bootstrap helpers."""


def ensure_indexes(db):
		"""
		trips collection shape (high-level):
			{
				_id,
				tripCode,                # unique
				tripPlanId,              # unique in this version (1 Trip per TripPlan)
				laneId,
				originFacilityId,
				destinationFacilityId,
				dispatchWaveId,
				serviceStrategy,
				vehicleTypeName,
				assignedVehicleCode,
				assignedTrailerCode,
				carrierName,
				driverName,
				driverPhone,
				plannedDepartureAt,
				plannedArrivalAt,
				actualLoadingStartedAt,
				actualLoadingCompletedAt,
				actualDepartureAt,
				actualArrivalAt,
				actualUnloadingStartedAt,
				actualUnloadingCompletedAt,
				status,
				liveExecutionStatus,
				sealNo,
				manifestClosedAt,
				plannedWeightKg,
				actualWeightKg,
				plannedVolumeM3,
				actualVolumeM3,
				plannedLoadUnits,
				actualLoadUnits,
				plannedParcelCount,
				actualParcelCount,
				dispatchOverrideReason,
				lateDepartureReason,
				createdAt,
				updatedAt,
			}
		"""
		trips = db.trips
		trips.create_index("tripCode", unique=True, name="ux_trip_code")
		trips.create_index("tripPlanId", unique=True, name="ux_trip_plan_id")
		trips.create_index("plannedDepartureAt", name="ix_trip_planned_departure")
		trips.create_index("status", name="ix_trip_status")
		trips.create_index("liveExecutionStatus", name="ix_trip_live_status")

		load_units = db.load_units
		load_units.create_index("loadUnitCode", unique=True, name="ux_load_unit_code")
		load_units.create_index("tripId", name="ix_load_unit_trip_id")
		load_units.create_index("parentLoadUnitId", name="ix_load_unit_parent_id")
		load_units.create_index("originFacilityId", name="ix_load_unit_origin_facility_id")
		load_units.create_index("destinationFacilityId", name="ix_load_unit_destination_facility_id")
		load_units.create_index("currentStatus", name="ix_load_unit_status")
		load_units.create_index("loadUnitType", name="ix_load_unit_type")
		load_units.create_index("handlingMode", name="ix_load_unit_handling_mode")
		load_units.create_index("groupLabelStatus", name="ix_load_unit_group_label_status")
		load_units.create_index("groupBarcode", name="ix_load_unit_group_barcode")
		load_units.create_index("groupQrCode", name="ix_load_unit_group_qrcode")
		load_units.create_index("createdAt", name="ix_load_unit_created_at")

		load_unit_items = db.load_unit_items
		load_unit_items.create_index("loadUnitId", name="ix_load_unit_item_load_unit_id")
		load_unit_items.create_index("itemType", name="ix_load_unit_item_type")
		load_unit_items.create_index("itemRefId", name="ix_load_unit_item_ref_id")
		load_unit_items.create_index([("loadUnitId", 1), ("itemType", 1), ("itemRefId", 1)], unique=True, name="ux_load_unit_item_membership")

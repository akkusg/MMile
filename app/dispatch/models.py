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

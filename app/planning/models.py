"""
Planning module — MongoDB document shapes and index setup.

Collection: planning_cycles
{
	_id:              ObjectId,
	cycleCode:        str,          # unique, e.g. "NIGHTLY-2026-03-23"
	cycleType:        str,          # PlanningCycleType enum value
	planningDate:     datetime,     # the date this cycle plans for (UTC midnight)
	scopeFacilityId:  ObjectId|None, # optional — restrict to one hub
	status:           str,          # PlanningCycleStatus enum value
	startedAt:        datetime|None,
	publishedAt:      datetime|None,
	createdBy:        str|None,
	approvedBy:       str|None,
	notes:            str|None,
	createdAt:        datetime,
	updatedAt:        datetime,
}

Collection: trip_plans
{
	_id:                    ObjectId,
	tripPlanCode:           str,          # unique, e.g. "TP-BUH-CLJ-2026-03-23-001"
	planningCycleId:        ObjectId,     # → planning_cycles._id
	laneId:                 ObjectId,     # → lanes._id
	originFacilityId:       ObjectId,     # → facilities._id
	destinationFacilityId:  ObjectId,     # → facilities._id
	plannedDepartureAt:     datetime,
	plannedArrivalAt:       datetime,
	requiredArrivalWaveCode: str|None,
	vehicleTypeName:        str|None,     # free-text for now
	serviceStrategy:        str,          # ServiceStrategy enum value
	plannedWeightKg:        float|None,
	plannedVolumeM3:        float|None,
	plannedLoadUnits:       int|None,
	plannedParcelCount:     int|None,
	targetLoadFactor:       float|None,   # 0.0 – 1.0
	status:                 str,          # TripPlanStatus enum value
	planningNotes:          str|None,
	createdAt:              datetime,
	updatedAt:              datetime,
}
"""


def ensure_indexes():
	from app.extensions import get_db
	db = get_db()
	db.planning_cycles.create_index("cycleCode", unique=True)
	db.planning_cycles.create_index("planningDate")
	db.planning_cycles.create_index("status")
	db.trip_plans.create_index("tripPlanCode", unique=True)
	db.trip_plans.create_index("planningCycleId")
	db.trip_plans.create_index("laneId")

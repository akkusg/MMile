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

Collection: plan_run_templates
{
	_id:                           ObjectId,
	templateCode:                  str,
	name:                          str,
	scopeType:                     str,
	scopeFacilityId:               ObjectId|None,
	laneTypeFilter:                str|None,
	cycleType:                     str,
	runTime:                       str,        # HH:MM
	dayOfWeekMask:                 list[int],
	freezeMinutesBeforeDeparture:  int,
	includeForecastByDefault:      bool,
	autoSuggestVehiclesByDefault:  bool,
	splitPremiumByDefault:         bool,
	adrStrictModeByDefault:        bool,
	isActive:                      bool,
	createdAt:                     datetime,
	updatedAt:                     datetime,
}

Collection: plan_run_executions
{
	_id:               ObjectId,
	planRunId:         ObjectId,
	templateId:        ObjectId|None,
	executionType:     str,
	triggeredBy:       str|None,
	triggeredAt:       datetime,
	generationOptions: dict,
	status:            str,
	summary:           dict,
	createdAt:         datetime,
	updatedAt:         datetime,
}

Collection: plan_run_change_logs
{
	_id:                ObjectId,
	planRunId:          ObjectId,
	changeType:         str,
	changedEntityType:  str,
	changedEntityId:    str|None,
	oldValueSummary:    dict|None,
	newValueSummary:    dict|None,
	reason:             str|None,
	changedBy:          str|None,
	changedAt:          datetime,
	createdAt:          datetime,
	updatedAt:          datetime,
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
	db.plan_run_templates.create_index("templateCode", unique=True)
	db.plan_run_templates.create_index("isActive")
	db.plan_run_executions.create_index("planRunId")
	db.plan_run_executions.create_index("triggeredAt")
	db.plan_run_change_logs.create_index("planRunId")
	db.plan_run_change_logs.create_index("changedAt")

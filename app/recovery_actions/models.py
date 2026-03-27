"""Recovery action models and index bootstrap helpers."""


def ensure_indexes(db):
    actions = db.recovery_actions
    actions.create_index("recoveryActionCode", unique=True, name="ux_recovery_action_code")
    actions.create_index("status", name="ix_recovery_status")
    actions.create_index("actionType", name="ix_recovery_action_type")
    actions.create_index("priority", name="ix_recovery_priority")
    actions.create_index("createdAt", name="ix_recovery_created_at")
    actions.create_index("tripId", name="ix_recovery_trip_id")
    actions.create_index("facilityId", name="ix_recovery_facility_id")
    actions.create_index("laneId", name="ix_recovery_lane_id")
    actions.create_index("exceptionCaseId", name="ix_recovery_exception_case_id")
    actions.create_index("planningCycleId", name="ix_recovery_planning_cycle_id")
    actions.create_index("tripPlanId", name="ix_recovery_trip_plan_id")

    outcomes = db.recovery_outcomes
    outcomes.create_index("recoveryActionId", unique=True, name="ux_recovery_outcome_action_id")
    outcomes.create_index("outcomeStatus", name="ix_recovery_outcome_status")
    outcomes.create_index("outcomeQuality", name="ix_recovery_outcome_quality")
    outcomes.create_index("followUpNeeded", name="ix_recovery_outcome_follow_up")
    outcomes.create_index("responseTimeMinutes", name="ix_recovery_outcome_response_time")
    outcomes.create_index("resolutionTimeMinutes", name="ix_recovery_outcome_resolution_time")
    outcomes.create_index("evaluatedAt", name="ix_recovery_outcome_evaluated_at")
    outcomes.create_index("recordedAt", name="ix_recovery_outcome_recorded_at")
    outcomes.create_index("updatedAt", name="ix_recovery_outcome_updated_at")

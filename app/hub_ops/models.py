"""Hub Operations models and index bootstrap helpers."""


def ensure_indexes(db):
	sort_plans = db.sort_plans
	sort_plans.create_index("sortPlanCode", unique=True, name="ux_sort_plan_code")
	sort_plans.create_index("facilityId", name="ix_sort_plan_facility_id")
	sort_plans.create_index("businessDate", name="ix_sort_plan_business_date")
	sort_plans.create_index("status", name="ix_sort_plan_status")
	sort_plans.create_index("plannedStartAt", name="ix_sort_plan_planned_start")

	chutes = db.chutes
	chutes.create_index([("facilityId", 1), ("chuteCode", 1)], unique=True, name="ux_chute_facility_chute_code")
	chutes.create_index("facilityId", name="ix_chute_facility_id")
	chutes.create_index("status", name="ix_chute_status")
	chutes.create_index("isActive", name="ix_chute_is_active")

	chute_assignments = db.chute_assignments
	chute_assignments.create_index("sortPlanId", name="ix_chute_assignment_sort_plan_id")
	chute_assignments.create_index("chuteId", name="ix_chute_assignment_chute_id")
	chute_assignments.create_index("sortDestinationType", name="ix_chute_assignment_destination_type")
	chute_assignments.create_index("status", name="ix_chute_assignment_status")

	execution_checks = db.trip_execution_checks
	execution_checks.create_index("tripId", unique=True, name="ux_trip_execution_check_trip_id")
	execution_checks.create_index("readinessStatus", name="ix_trip_execution_check_readiness_status")
	execution_checks.create_index("manifestClosureStatus", name="ix_trip_execution_check_manifest_status")
	execution_checks.create_index("loadCompletenessStatus", name="ix_trip_execution_check_load_status")

	gates = db.gates
	gates.create_index([("facilityId", 1), ("gateCode", 1)], unique=True, name="ux_gate_facility_gate_code")
	gates.create_index("facilityId", name="ix_gate_facility_id")
	gates.create_index("status", name="ix_gate_status")
	gates.create_index("isActive", name="ix_gate_is_active")

	assignments = db.gate_assignments
	assignments.create_index("tripId", name="ix_gate_assignment_trip_id")
	assignments.create_index("gateId", name="ix_gate_assignment_gate_id")
	assignments.create_index("status", name="ix_gate_assignment_status")
	assignments.create_index("assignmentType", name="ix_gate_assignment_type")
	assignments.create_index("plannedStartAt", name="ix_gate_assignment_planned_start")

	reconciliations = db.trip_reconciliations
	reconciliations.create_index("tripId", unique=True, name="ux_trip_reconciliation_trip_id")
	reconciliations.create_index("reconciliationStatus", name="ix_trip_reconciliation_status")
	reconciliations.create_index("discrepancyFlag", name="ix_trip_reconciliation_discrepancy_flag")
	reconciliations.create_index("updatedAt", name="ix_trip_reconciliation_updated_at")

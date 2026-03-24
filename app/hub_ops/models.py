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

	handling_events = db.handling_events
	handling_events.create_index("eventCode", unique=True, name="ux_handling_event_code")
	handling_events.create_index("eventType", name="ix_handling_event_type")
	handling_events.create_index("resultStatus", name="ix_handling_event_result_status")
	handling_events.create_index("eventAt", name="ix_handling_event_event_at")
	handling_events.create_index("createdAt", name="ix_handling_event_created_at")
	handling_events.create_index("facilityId", name="ix_handling_event_facility_id")
	handling_events.create_index("tripId", name="ix_handling_event_trip_id")
	handling_events.create_index("loadUnitId", name="ix_handling_event_load_unit_id")
	handling_events.create_index("gateId", name="ix_handling_event_gate_id")
	handling_events.create_index("chuteId", name="ix_handling_event_chute_id")

	unload_sessions = db.unload_sessions
	unload_sessions.create_index("tripId", name="ix_unload_session_trip_id")
	unload_sessions.create_index("facilityId", name="ix_unload_session_facility_id")
	unload_sessions.create_index("gateId", name="ix_unload_session_gate_id")
	unload_sessions.create_index("status", name="ix_unload_session_status")
	unload_sessions.create_index("startedAt", name="ix_unload_session_started_at")
	unload_sessions.create_index("updatedAt", name="ix_unload_session_updated_at")

	load_sessions = db.load_sessions
	load_sessions.create_index("tripId", name="ix_load_session_trip_id")
	load_sessions.create_index("facilityId", name="ix_load_session_facility_id")
	load_sessions.create_index("gateId", name="ix_load_session_gate_id")
	load_sessions.create_index("status", name="ix_load_session_status")
	load_sessions.create_index("startedAt", name="ix_load_session_started_at")
	load_sessions.create_index("updatedAt", name="ix_load_session_updated_at")

	overflow_bins = db.overflow_bins
	overflow_bins.create_index([("facilityId", 1), ("binCode", 1)], unique=True, name="ux_overflow_bin_facility_code")
	overflow_bins.create_index("facilityId", name="ix_overflow_bin_facility_id")
	overflow_bins.create_index("binType", name="ix_overflow_bin_type")
	overflow_bins.create_index("status", name="ix_overflow_bin_status")
	overflow_bins.create_index("updatedAt", name="ix_overflow_bin_updated_at")

	reconciliations = db.trip_reconciliations
	reconciliations.create_index("tripId", unique=True, name="ux_trip_reconciliation_trip_id")
	reconciliations.create_index("reconciliationStatus", name="ix_trip_reconciliation_status")
	reconciliations.create_index("discrepancyFlag", name="ix_trip_reconciliation_discrepancy_flag")
	reconciliations.create_index("updatedAt", name="ix_trip_reconciliation_updated_at")

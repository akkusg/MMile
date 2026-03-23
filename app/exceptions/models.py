"""Exceptions models and index bootstrap helpers."""


def ensure_indexes(db):
	"""Create indexes for exception_cases collection."""
	cases = db.exception_cases
	cases.create_index("caseCode", unique=True, name="ux_exception_case_code")
	cases.create_index("status", name="ix_exception_status")
	cases.create_index("severity", name="ix_exception_severity")
	cases.create_index("caseType", name="ix_exception_type")
	cases.create_index("detectedAt", name="ix_exception_detected_at")
	cases.create_index("createdAt", name="ix_exception_created_at")
	cases.create_index("facilityId", name="ix_exception_facility_id")
	cases.create_index("tripId", name="ix_exception_trip_id")

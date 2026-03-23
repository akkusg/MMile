"""Hub Operations models and index bootstrap helpers."""


def ensure_indexes(db):
	reconciliations = db.trip_reconciliations
	reconciliations.create_index("tripId", unique=True, name="ux_trip_reconciliation_trip_id")
	reconciliations.create_index("reconciliationStatus", name="ix_trip_reconciliation_status")
	reconciliations.create_index("discrepancyFlag", name="ix_trip_reconciliation_discrepancy_flag")
	reconciliations.create_index("updatedAt", name="ix_trip_reconciliation_updated_at")

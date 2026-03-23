"""Monitoring models and index bootstrap helpers."""


def ensure_indexes(db):
	positions = db.trip_positions
	positions.create_index([("tripId", 1), ("recordedAt", -1)], name="ix_trip_positions_trip_recorded")
	positions.create_index("recordedAt", name="ix_trip_positions_recorded_at")
	positions.create_index("sourceType", name="ix_trip_positions_source")

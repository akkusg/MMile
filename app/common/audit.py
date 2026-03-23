from datetime import datetime, timezone
from app.extensions import get_db


def log_audit(action: str, entity_type: str, entity_id, user_id=None, details: dict | None = None):
    """
    Insert a structured audit log entry into the audit_logs collection.

    Args:
        action:      Verb describing the operation, e.g. "trip.dispatched".
        entity_type: The aggregate being acted on, e.g. "Trip", "Facility".
        entity_id:   The _id (or business key) of the affected document.
        user_id:     The authenticated user performing the action (optional).
        details:     Any additional context to store alongside the log entry.
    """
    db = get_db()
    db.audit_logs.insert_one(
        {
            "action":      action,
            "entity_type": entity_type,
            "entity_id":   str(entity_id),
            "user_id":     user_id,
            "details":     details or {},
            "timestamp":   datetime.now(timezone.utc),
        }
    )

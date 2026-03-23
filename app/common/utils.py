from datetime import datetime, timezone


def utcnow() -> datetime:
    """Return the current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


def make_timestamps() -> dict:
    """Return created_at and updated_at both set to now, for new documents."""
    now = utcnow()
    return {"created_at": now, "updated_at": now}


def update_timestamp() -> dict:
    """Return updated_at set to now, for use in $set update operations."""
    return {"updated_at": utcnow()}


def paginate(cursor, page: int, per_page: int = 25) -> list:
    """Apply skip/limit pagination to a pymongo cursor and return a list."""
    offset = (page - 1) * per_page
    return list(cursor.skip(offset).limit(per_page))

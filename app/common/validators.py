from app.common.enums import TripState, TRIP_TRANSITIONS


class ValidationError(Exception):
    """Raised when a business rule or input validation check fails."""
    pass


def validate_trip_transition(current_state: str, target_state: str) -> None:
    """
    Raise ValidationError if the requested trip state transition is not permitted.

    Args:
        current_state: The trip's current TripState value.
        target_state:  The desired TripState value.
    """
    current = TripState(current_state)
    target  = TripState(target_state)
    allowed = TRIP_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise ValidationError(
            f"Trip transition from {current.value} to {target.value} is not allowed."
        )


def require_fields(data: dict, fields: list[str]) -> None:
    """
    Raise ValidationError if any required field is absent or blank in data.

    Args:
        data:   Dict of submitted values.
        fields: Field names that must be present and non-empty.
    """
    missing = [f for f in fields if not data.get(f)]
    if missing:
        raise ValidationError(f"Missing required fields: {', '.join(missing)}")

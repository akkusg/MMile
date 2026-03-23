from enum import Enum


class TripState(str, Enum):
    PLANNED           = "PLANNED"
    ASSIGNED          = "ASSIGNED"
    LOADING           = "LOADING"
    LOADED            = "LOADED"
    READY_TO_DISPATCH = "READY_TO_DISPATCH"
    DISPATCHED        = "DISPATCHED"
    IN_TRANSIT        = "IN_TRANSIT"
    ARRIVED           = "ARRIVED"
    AWAITING_DOCK     = "AWAITING_DOCK"
    UNLOADING         = "UNLOADING"
    COMPLETED         = "COMPLETED"
    CANCELLED         = "CANCELLED"
    EXCEPTION         = "EXCEPTION"


# Permitted forward transitions per state.
TRIP_TRANSITIONS: dict[TripState, set[TripState]] = {
    TripState.PLANNED:           {TripState.ASSIGNED, TripState.CANCELLED},
    TripState.ASSIGNED:          {TripState.LOADING, TripState.CANCELLED},
    TripState.LOADING:           {TripState.LOADED, TripState.EXCEPTION},
    TripState.LOADED:            {TripState.READY_TO_DISPATCH, TripState.EXCEPTION},
    TripState.READY_TO_DISPATCH: {TripState.DISPATCHED, TripState.CANCELLED},
    TripState.DISPATCHED:        {TripState.IN_TRANSIT, TripState.EXCEPTION},
    TripState.IN_TRANSIT:        {TripState.ARRIVED, TripState.EXCEPTION},
    TripState.ARRIVED:           {TripState.AWAITING_DOCK, TripState.UNLOADING},
    TripState.AWAITING_DOCK:     {TripState.UNLOADING},
    TripState.UNLOADING:         {TripState.COMPLETED, TripState.EXCEPTION},
    TripState.COMPLETED:         set(),
    TripState.CANCELLED:         set(),
    TripState.EXCEPTION:         {TripState.IN_TRANSIT, TripState.CANCELLED},
}


class ExceptionState(str, Enum):
    OPEN                 = "OPEN"
    ANALYZING            = "ANALYZING"
    RECOMMENDATION_READY = "RECOMMENDATION_READY"
    APPROVED             = "APPROVED"
    IN_PROGRESS          = "IN_PROGRESS"
    RESOLVED             = "RESOLVED"
    EXPIRED              = "EXPIRED"
    ESCALATED            = "ESCALATED"
    CANCELLED            = "CANCELLED"


class ExceptionCaseType(str, Enum):
    UNDERFILL             = "UNDERFILL"
    CONNECTION_RISK       = "CONNECTION_RISK"
    DISCREPANCY           = "DISCREPANCY"
    VEHICLE_BREAKDOWN     = "VEHICLE_BREAKDOWN"
    OFF_ROUTE             = "OFF_ROUTE"
    UNEXPECTED_STOP       = "UNEXPECTED_STOP"
    ORIGIN_OVERLOAD       = "ORIGIN_OVERLOAD"
    DESTINATION_OVERLOAD  = "DESTINATION_OVERLOAD"
    MORNING_RELEASE_RISK  = "MORNING_RELEASE_RISK"


class ExceptionSeverity(str, Enum):
    LOW      = "LOW"
    MEDIUM   = "MEDIUM"
    HIGH     = "HIGH"
    CRITICAL = "CRITICAL"


class DetectedByType(str, Enum):
    SYSTEM      = "SYSTEM"
    USER        = "USER"
    INTEGRATION = "INTEGRATION"


class LiveExecutionStatus(str, Enum):
    ON_SCHEDULE             = "ON_SCHEDULE"
    MINOR_RISK              = "MINOR_RISK"
    AT_RISK                 = "AT_RISK"
    SEVERELY_DELAYED        = "SEVERELY_DELAYED"
    OFF_ROUTE               = "OFF_ROUTE"
    STOPPED_UNEXPECTEDLY    = "STOPPED_UNEXPECTEDLY"
    RECOVERY_IN_PROGRESS    = "RECOVERY_IN_PROGRESS"


class FacilityType(str, Enum):
    HUB                 = "HUB"
    DEPOT               = "DEPOT"
    GATEWAY             = "GATEWAY"
    OVERFLOW_YARD       = "OVERFLOW_YARD"
    REPLENISHMENT_NODE  = "REPLENISHMENT_NODE"


class PlanningCycleType(str, Enum):
    NIGHTLY       = "NIGHTLY"
    FEEDER        = "FEEDER"
    PEAK_OVERRIDE = "PEAK_OVERRIDE"
    RECOVERY      = "RECOVERY"


class PlanningCycleStatus(str, Enum):
    DRAFT       = "DRAFT"
    IN_PROGRESS = "IN_PROGRESS"
    APPROVED    = "APPROVED"
    PUBLISHED   = "PUBLISHED"
    CANCELLED   = "CANCELLED"


class TripPlanStatus(str, Enum):
    DRAFT            = "DRAFT"
    SYSTEM_PROPOSED  = "SYSTEM_PROPOSED"
    PLANNER_ADJUSTED = "PLANNER_ADJUSTED"
    APPROVED         = "APPROVED"
    PUBLISHED        = "PUBLISHED"
    CANCELLED        = "CANCELLED"


class ServiceStrategy(str, Enum):
    MIXED                = "MIXED"
    PREMIUM_PROTECTED    = "PREMIUM_PROTECTED"
    ECONOMY_CONSOLIDATED = "ECONOMY_CONSOLIDATED"
    DIRECT               = "DIRECT"
    INDIRECT             = "INDIRECT"


class LaneType(str, Enum):
    LINEHAUL    = "LINEHAUL"
    FEEDER      = "FEEDER"
    CROSS_DOCK  = "CROSS_DOCK"
    DIRECT      = "DIRECT"
    OVERFLOW    = "OVERFLOW"


class LoadUnitType(str, Enum):
    PALLET = "PALLET"
    CAGE   = "CAGE"
    BAG    = "BAG"
    LOOSE  = "LOOSE"


class TripPositionSourceType(str, Enum):
    GPS        = "GPS"
    TELEMATICS = "TELEMATICS"
    MANUAL     = "MANUAL"


class ReconciliationStatus(str, Enum):
    NOT_STARTED       = "NOT_STARTED"
    IN_PROGRESS       = "IN_PROGRESS"
    RECONCILED        = "RECONCILED"
    DISCREPANCY_FOUND = "DISCREPANCY_FOUND"


class ReconciliationDiscrepancyType(str, Enum):
    MISSING_LOAD_UNITS    = "MISSING_LOAD_UNITS"
    EXTRA_LOAD_UNITS      = "EXTRA_LOAD_UNITS"
    PARCEL_COUNT_MISMATCH = "PARCEL_COUNT_MISMATCH"
    DAMAGE_OBSERVED       = "DAMAGE_OBSERVED"
    SEAL_ISSUE            = "SEAL_ISSUE"
    OTHER                 = "OTHER"

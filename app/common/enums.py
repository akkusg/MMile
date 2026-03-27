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
    DRAFT             = "DRAFT"
    GENERATED         = "GENERATED"
    IN_PROGRESS       = "IN_PROGRESS"
    UNDER_REVIEW      = "UNDER_REVIEW"
    APPROVED          = "APPROVED"
    PARTIALLY_RELEASED = "PARTIALLY_RELEASED"
    RELEASED          = "RELEASED"
    PUBLISHED         = "PUBLISHED"
    FROZEN            = "FROZEN"
    CLOSED            = "CLOSED"
    CANCELLED         = "CANCELLED"


class TripPlanStatus(str, Enum):
    DRAFT            = "DRAFT"
    SYSTEM_PROPOSED  = "SYSTEM_PROPOSED"
    PLANNER_ADJUSTED = "PLANNER_ADJUSTED"
    APPROVED         = "APPROVED"
    REJECTED         = "REJECTED"
    CONVERTED        = "CONVERTED"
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
    BAG            = "BAG"
    CAGE           = "CAGE"
    PALLET         = "PALLET"
    ROLL_CONTAINER = "ROLL_CONTAINER"
    BULK           = "BULK"


class LoadUnitStatus(str, Enum):
    CREATED                   = "CREATED"
    ALLOCATED_TO_TRIP         = "ALLOCATED_TO_TRIP"
    LOADED                    = "LOADED"
    IN_TRANSIT                = "IN_TRANSIT"
    ARRIVED_AT_FACILITY       = "ARRIVED_AT_FACILITY"
    UNLOADED                  = "UNLOADED"
    RELEASED_TO_NEXT_PROCESS  = "RELEASED_TO_NEXT_PROCESS"
    MISSING                   = "MISSING"
    DAMAGED                   = "DAMAGED"
    EXCEPTION_HOLD            = "EXCEPTION_HOLD"


class LoadUnitHandlingMode(str, Enum):
    LOOSE        = "LOOSE"
    GROUPED      = "GROUPED"
    NESTED_GROUP = "NESTED_GROUP"


class GroupLabelStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    NOT_PRINTED  = "NOT_PRINTED"
    PRINTED      = "PRINTED"
    ATTACHED     = "ATTACHED"
    DAMAGED      = "DAMAGED"
    REPLACED     = "REPLACED"


class LoadUnitItemType(str, Enum):
    SHIPMENT  = "SHIPMENT"
    LOAD_UNIT = "LOAD_UNIT"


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


class GateType(str, Enum):
    INBOUND  = "INBOUND"
    OUTBOUND = "OUTBOUND"
    MIXED    = "MIXED"


class GateStatus(str, Enum):
    AVAILABLE   = "AVAILABLE"
    OCCUPIED    = "OCCUPIED"
    BLOCKED     = "BLOCKED"
    MAINTENANCE = "MAINTENANCE"


class GateAssignmentType(str, Enum):
    INBOUND  = "INBOUND"
    OUTBOUND = "OUTBOUND"


class GateAssignmentStatus(str, Enum):
    PLANNED   = "PLANNED"
    ACTIVE    = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class SortPlanStatus(str, Enum):
    DRAFT     = "DRAFT"
    PLANNED   = "PLANNED"
    ACTIVE    = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class ChuteStatus(str, Enum):
    AVAILABLE   = "AVAILABLE"
    OCCUPIED    = "OCCUPIED"
    BLOCKED     = "BLOCKED"
    MAINTENANCE = "MAINTENANCE"


class ChuteAssignmentDestinationType(str, Enum):
    FACILITY      = "FACILITY"
    LANE          = "LANE"
    DISPATCH_WAVE = "DISPATCH_WAVE"
    TRIP          = "TRIP"
    OVERFLOW      = "OVERFLOW"
    MANUAL_BIN    = "MANUAL_BIN"


class ChuteAssignmentStatus(str, Enum):
    PLANNED   = "PLANNED"
    ACTIVE    = "ACTIVE"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"


class SorterScanningMode(str, Enum):
    BARCODE_ONLY             = "BARCODE_ONLY"
    QR_ONLY                  = "QR_ONLY"
    BARCODE_AND_QR           = "BARCODE_AND_QR"
    MANUAL_SCAN_CONFIRMATION = "MANUAL_SCAN_CONFIRMATION"
    MIXED                    = "MIXED"


class TripReadinessStatus(str, Enum):
    NOT_READY          = "NOT_READY"
    PARTIALLY_READY    = "PARTIALLY_READY"
    READY_FOR_DISPATCH = "READY_FOR_DISPATCH"
    BLOCKED            = "BLOCKED"


class ManifestClosureStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    IN_PROGRESS = "IN_PROGRESS"
    CLOSED      = "CLOSED"


class LoadCompletenessStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    PARTIAL     = "PARTIAL"
    COMPLETE    = "COMPLETE"
    DISCREPANCY = "DISCREPANCY"


class HandlingEventType(str, Enum):
    TRIP_ARRIVAL_CONFIRMED = "TRIP_ARRIVAL_CONFIRMED"
    GATE_CHECK_IN          = "GATE_CHECK_IN"
    UNLOAD_STARTED         = "UNLOAD_STARTED"
    LOAD_UNIT_UNLOADED     = "LOAD_UNIT_UNLOADED"
    UNLOAD_COMPLETED       = "UNLOAD_COMPLETED"
    LOAD_STARTED           = "LOAD_STARTED"
    LOAD_UNIT_LOADED       = "LOAD_UNIT_LOADED"
    LOAD_COMPLETED         = "LOAD_COMPLETED"
    SENT_TO_EXCEPTION      = "SENT_TO_EXCEPTION"
    SENT_TO_OVERFLOW       = "SENT_TO_OVERFLOW"
    GATE_CHECK_OUT         = "GATE_CHECK_OUT"


class HandlingEventResultStatus(str, Enum):
    SUCCESS = "SUCCESS"
    WARNING = "WARNING"
    FAILED  = "FAILED"


class UnloadSessionStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    ACTIVE      = "ACTIVE"
    COMPLETED   = "COMPLETED"
    CANCELLED   = "CANCELLED"


class LoadSessionStatus(str, Enum):
    NOT_STARTED = "NOT_STARTED"
    ACTIVE      = "ACTIVE"
    COMPLETED   = "COMPLETED"
    CANCELLED   = "CANCELLED"


class OverflowBinType(str, Enum):
    OVERFLOW       = "OVERFLOW"
    MANUAL_BIN     = "MANUAL_BIN"
    DAMAGE_HOLD    = "DAMAGE_HOLD"
    EXCEPTION_HOLD = "EXCEPTION_HOLD"


class OverflowBinStatus(str, Enum):
    ACTIVE   = "ACTIVE"
    BLOCKED  = "BLOCKED"
    INACTIVE = "INACTIVE"


class ShipmentPackingGroup(str, Enum):
    I = "I"
    II = "II"
    III = "III"


class ShipmentServicePriority(str, Enum):
    PREMIUM = "PREMIUM"
    STANDARD = "STANDARD"
    ECONOMY = "ECONOMY"


class ShipmentTransportProfileStatus(str, Enum):
    NORMAL = "NORMAL"
    ADR = "ADR"
    RESTRICTED = "RESTRICTED"
    DEDICATED_HANDLING = "DEDICATED_HANDLING"


class VehicleType(str, Enum):
    VAN = "VAN"
    RIGID_18T = "RIGID_18T"
    SEMI_40T = "SEMI_40T"
    FEEDER_TRUCK = "FEEDER_TRUCK"
    TRACTOR = "TRACTOR"
    TRAILER = "TRAILER"


class VehicleStatus(str, Enum):
    AVAILABLE = "AVAILABLE"
    ASSIGNED = "ASSIGNED"
    IN_TRANSIT = "IN_TRANSIT"
    MAINTENANCE = "MAINTENANCE"
    BLOCKED = "BLOCKED"
    RETIRED = "RETIRED"


class VehicleOwnershipType(str, Enum):
    OWNED = "OWNED"
    LEASED = "LEASED"
    CARRIER = "CARRIER"

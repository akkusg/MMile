from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import click
from bson import ObjectId
from flask.cli import with_appcontext

from app.extensions import get_db
from app.common.enums import (
    ChuteAssignmentDestinationType,
    ChuteAssignmentStatus,
    ChuteStatus,
    DetectedByType,
    ExceptionCaseType,
    ExceptionSeverity,
    ExceptionState,
    FacilityType,
    GateAssignmentStatus,
    GateAssignmentType,
    GateStatus,
    GateType,
    HandlingEventResultStatus,
    HandlingEventType,
    LaneType,
    LiveExecutionStatus,
    LoadCompletenessStatus,
    LoadSessionStatus,
    LoadUnitHandlingMode,
    LoadUnitStatus,
    LoadUnitType,
    ManifestClosureStatus,
    PlanningCycleStatus,
    PlanningCycleType,
    ReconciliationDiscrepancyType,
    ReconciliationStatus,
    ServiceStrategy,
    SortPlanStatus,
    SorterScanningMode,
    TripPlanStatus,
    TripPositionSourceType,
    TripState,
)
from app.network import lane_services
from app.network import services as network_services
from app.planning import cycle_services
from app.planning import trip_plan_services
from app.dispatch import services as dispatch_services
from app.hub_ops import services as hub_ops_services
from app.exceptions import services as exception_services
from app.monitoring import services as monitoring_services

DEMO_PREFIX = "DMR"
DEMO_OPERATOR = {
    "operatorName": "Andrei Popescu",
    "operatorCode": "OP-DMR-01",
    "deviceCode": "HHT-DMR-01",
}


@dataclass
class SeedContext:
    now: datetime
    facilities: dict[str, str]
    lanes: dict[str, str]
    cycles: dict[str, str]
    trip_plans: dict[str, str]
    trips: dict[str, str]
    gates: dict[str, str]
    chutes: dict[str, str]
    sort_plans: dict[str, str]
    load_units: dict[str, str]
    shipments: dict[str, str]


def register_demo_seed_command(app) -> None:
    @app.cli.command("seed-demo-data")
    @click.option(
        "--reset",
        "reset_scope",
        type=click.Choice(["demo", "all-relevant", "none"], case_sensitive=False),
        default="demo",
        show_default=True,
        help="Data reset scope before seeding.",
    )
    @click.option(
        "--mode",
        "seed_mode",
        type=click.Choice(["standard", "rich"], case_sensitive=False),
        default="standard",
        show_default=True,
        help="standard: operational demo dataset; rich: adds extra shipment volume.",
    )
    @with_appcontext
    def seed_demo_data_command(reset_scope: str, seed_mode: str):
        """Populate coherent Romania-themed demo data for middle-mile operations."""
        summary = seed_demo_data(reset_scope=reset_scope.lower(), mode=seed_mode.lower())
        click.echo("Demo seed completed.")
        for key, value in summary.items():
            click.echo(f"- {key}: {value}")


def seed_demo_data(reset_scope: str = "demo", mode: str = "standard") -> dict[str, int]:
    db = get_db()

    if reset_scope == "all-relevant":
        _reset_all_relevant(db)
    elif reset_scope == "demo":
        _reset_demo_only(db)

    now = datetime.now(timezone.utc)
    ctx = SeedContext(
        now=now,
        facilities={},
        lanes={},
        cycles={},
        trip_plans={},
        trips={},
        gates={},
        chutes={},
        sort_plans={},
        load_units={},
        shipments={},
    )

    seed_facilities(ctx)
    seed_gates(ctx)
    seed_lanes(ctx)
    seed_planning_cycles(ctx)
    seed_trip_plans(ctx)
    seed_trips(ctx)
    seed_trip_execution_checks(ctx)
    seed_gate_assignments(ctx)
    seed_reconciliations(ctx)
    seed_sort_plans(ctx)
    seed_chutes(ctx)
    seed_chute_assignments(ctx)
    seed_shipments(ctx, mode=mode)
    seed_load_units(ctx)
    seed_load_unit_items(ctx)
    seed_handling_events(ctx)
    seed_scan_sessions(ctx)
    seed_exception_cases(ctx)
    seed_trip_positions(ctx)

    exception_count = db.exception_cases.count_documents({"caseCode": {"$regex": f"^{DEMO_PREFIX}-EX-"}})
    handling_event_count = db.handling_events.count_documents({"eventCode": {"$regex": f"^{DEMO_PREFIX}-EVT-"}})

    return {
        "facilities": len(ctx.facilities),
        "gates": len(ctx.gates),
        "lanes": len(ctx.lanes),
        "planning_cycles": len(ctx.cycles),
        "trip_plans": len(ctx.trip_plans),
        "trips": len(ctx.trips),
        "sort_plans": len(ctx.sort_plans),
        "chutes": len(ctx.chutes),
        "load_units": len(ctx.load_units),
        "shipments": len(ctx.shipments),
        "exception_cases": exception_count,
        "handling_events": handling_event_count,
    }


def seed_facilities(ctx: SeedContext) -> None:
    facility_rows = [
        {
            "key": "BUH",
            "facilityCode": f"{DEMO_PREFIX}-HUB-BUH",
            "name": "Bucharest National Hub",
            "facilityType": FacilityType.HUB.value,
            "city": "Bucharest",
            "address": "Soseaua de Centura 12, Ilfov",
            "latitude": 44.4378,
            "longitude": 26.1066,
            "hasAutomatedSorter": True,
            "sorterName": "BUH Sorter A",
            "sorterType": "Cross-belt",
            "sorterCapacityPerHour": 18000,
            "sorterMaxChuteCount": 64,
            "sorterInductionLineCount": 6,
            "sorterScanningMode": SorterScanningMode.BARCODE_AND_QR.value,
        },
        {
            "key": "CLJ",
            "facilityCode": f"{DEMO_PREFIX}-HUB-CLJ",
            "name": "Cluj Regional Hub",
            "facilityType": FacilityType.HUB.value,
            "city": "Cluj-Napoca",
            "address": "Str. Aviatorilor 5, Apahida",
            "latitude": 46.7712,
            "longitude": 23.6236,
            "hasAutomatedSorter": True,
            "sorterName": "CLJ Sorter 1",
            "sorterType": "Tilt-tray",
            "sorterCapacityPerHour": 11000,
            "sorterMaxChuteCount": 40,
            "sorterInductionLineCount": 4,
            "sorterScanningMode": SorterScanningMode.BARCODE_ONLY.value,
        },
        {
            "key": "TSR",
            "facilityCode": f"{DEMO_PREFIX}-HUB-TSR",
            "name": "Timisoara West Hub",
            "facilityType": FacilityType.HUB.value,
            "city": "Timisoara",
            "address": "Calea Sagului 233",
            "latitude": 45.7489,
            "longitude": 21.2087,
            "hasAutomatedSorter": True,
            "sorterName": "TSR Sorter W",
            "sorterType": "Cross-belt",
            "sorterCapacityPerHour": 9500,
            "sorterMaxChuteCount": 36,
            "sorterInductionLineCount": 3,
            "sorterScanningMode": SorterScanningMode.BARCODE_AND_QR.value,
        },
        {
            "key": "IAS",
            "facilityCode": f"{DEMO_PREFIX}-HUB-IAS",
            "name": "Iasi East Hub",
            "facilityType": FacilityType.HUB.value,
            "city": "Iasi",
            "address": "Bd. Poitiers 10",
            "latitude": 47.1585,
            "longitude": 27.6014,
            "hasAutomatedSorter": False,
        },
        {
            "key": "BSV",
            "facilityCode": f"{DEMO_PREFIX}-HUB-BSV",
            "name": "Brasov Central Hub",
            "facilityType": FacilityType.HUB.value,
            "city": "Brasov",
            "address": "Str. Harmanului 77",
            "latitude": 45.6579,
            "longitude": 25.6012,
            "hasAutomatedSorter": False,
        },
        {
            "key": "CTA",
            "facilityCode": f"{DEMO_PREFIX}-DEP-CTA",
            "name": "Constanta Depot",
            "facilityType": FacilityType.DEPOT.value,
            "city": "Constanta",
            "address": "Bd. Aurel Vlaicu 191",
            "latitude": 44.1598,
            "longitude": 28.6348,
            "hasAutomatedSorter": False,
        },
        {
            "key": "CRV",
            "facilityCode": f"{DEMO_PREFIX}-DEP-CRV",
            "name": "Craiova Depot",
            "facilityType": FacilityType.DEPOT.value,
            "city": "Craiova",
            "address": "Calea Bucuresti 102",
            "latitude": 44.3302,
            "longitude": 23.7949,
            "hasAutomatedSorter": False,
        },
        {
            "key": "ORA",
            "facilityCode": f"{DEMO_PREFIX}-DEP-ORA",
            "name": "Oradea Depot",
            "facilityType": FacilityType.DEPOT.value,
            "city": "Oradea",
            "address": "Sos. Borsului 45",
            "latitude": 47.0465,
            "longitude": 21.9189,
            "hasAutomatedSorter": False,
        },
        {
            "key": "SBI",
            "facilityCode": f"{DEMO_PREFIX}-DEP-SBI",
            "name": "Sibiu Depot",
            "facilityType": FacilityType.DEPOT.value,
            "city": "Sibiu",
            "address": "Calea Surii Mari 39",
            "latitude": 45.7983,
            "longitude": 24.1256,
            "hasAutomatedSorter": False,
        },
        {
            "key": "GLA",
            "facilityCode": f"{DEMO_PREFIX}-DEP-GLA",
            "name": "Galati Depot",
            "facilityType": FacilityType.DEPOT.value,
            "city": "Galati",
            "address": "Drumul de Centura 3",
            "latitude": 45.4353,
            "longitude": 28.0079,
            "hasAutomatedSorter": False,
        },
    ]

    for row in facility_rows:
        sorter_enabled = row.get("hasAutomatedSorter", False)
        payload = {
            "facilityCode": row["facilityCode"],
            "name": row["name"],
            "facilityType": row["facilityType"],
            "countryCode": "RO",
            "city": row["city"],
            "address": row.get("address"),
            "latitude": row.get("latitude"),
            "longitude": row.get("longitude"),
            "timezone": "Europe/Bucharest",
            "isActive": True,
            "defaultInboundCutoffTime": "05:45",
            "defaultOutboundCutoffTime": "21:00",
            "defaultSortWindowStart": "20:30",
            "defaultSortWindowEnd": "04:30",
            "hasAutomatedSorter": sorter_enabled,
            "sorterName": row.get("sorterName"),
            "sorterType": row.get("sorterType"),
            "sorterCapacityPerHour": row.get("sorterCapacityPerHour"),
            "sorterMaxChuteCount": row.get("sorterMaxChuteCount"),
            "sorterInductionLineCount": row.get("sorterInductionLineCount"),
            "sorterSupportsBarcode": sorter_enabled,
            "sorterSupportsQrCode": sorter_enabled,
            "sorterScanningMode": row.get("sorterScanningMode"),
            "sorterRulesNotes": "Demo sorter profile for walkthroughs." if sorter_enabled else None,
            "sorterIsActive": sorter_enabled,
        }
        facility_id = network_services.create_facility(payload, user_id="demo-seed")
        ctx.facilities[row["key"]] = facility_id


def seed_gates(ctx: SeedContext) -> None:
    gate_defs = [
        # Bucharest has the richest gate topology.
        ("BUH-IN-01", "BUH", GateType.INBOUND.value, "NORTH", True),
        ("BUH-IN-02", "BUH", GateType.INBOUND.value, "NORTH", True),
        ("BUH-OUT-01", "BUH", GateType.OUTBOUND.value, "SOUTH", True),
        ("BUH-OUT-02", "BUH", GateType.OUTBOUND.value, "SOUTH", True),
        ("BUH-MIX-01", "BUH", GateType.MIXED.value, "EAST", False),
        ("CLJ-IN-01", "CLJ", GateType.INBOUND.value, "A", True),
        ("CLJ-OUT-01", "CLJ", GateType.OUTBOUND.value, "B", True),
        ("CLJ-MIX-01", "CLJ", GateType.MIXED.value, "B", False),
        ("TSR-IN-01", "TSR", GateType.INBOUND.value, "A", True),
        ("TSR-OUT-01", "TSR", GateType.OUTBOUND.value, "B", True),
        ("IAS-MIX-01", "IAS", GateType.MIXED.value, "MAIN", False),
        ("BSV-IN-01", "BSV", GateType.INBOUND.value, "MAIN", False),
        ("BSV-OUT-01", "BSV", GateType.OUTBOUND.value, "MAIN", False),
        ("CTA-MIX-01", "CTA", GateType.MIXED.value, "DEPOT", False),
        ("CRV-MIX-01", "CRV", GateType.MIXED.value, "DEPOT", False),
        ("ORA-MIX-01", "ORA", GateType.MIXED.value, "DEPOT", False),
        ("GLA-MIX-01", "GLA", GateType.MIXED.value, "DEPOT", False),
    ]

    for gate_code, facility_key, gate_type, zone, sorter_feed in gate_defs:
        gate_id = hub_ops_services.create_gate(
            {
                "gateCode": f"DMG-{gate_code}",
                "facilityId": ctx.facilities[facility_key],
                "gateType": gate_type,
                "zone": zone,
                "status": GateStatus.AVAILABLE.value,
                "supportsSorterFeed": sorter_feed,
                "isActive": True,
            },
            user_id="demo-seed",
        )
        ctx.gates[gate_code] = gate_id


def seed_lanes(ctx: SeedContext) -> None:
    lane_rows = [
        ("CLJ-BUH", "CLJ", "BUH", LaneType.LINEHAUL.value, 450, 430, 0.72, True, True),
        ("TSR-BUH", "TSR", "BUH", LaneType.LINEHAUL.value, 545, 500, 0.70, True, True),
        ("IAS-BUH", "IAS", "BUH", LaneType.LINEHAUL.value, 395, 390, 0.68, True, False),
        ("BSV-BUH", "BSV", "BUH", LaneType.LINEHAUL.value, 168, 190, 0.66, True, True),
        ("BUH-CTA", "BUH", "CTA", LaneType.FEEDER.value, 227, 210, 0.55, False, True),
        ("BUH-CRV", "BUH", "CRV", LaneType.FEEDER.value, 231, 215, 0.58, False, True),
        ("CLJ-ORA", "CLJ", "ORA", LaneType.FEEDER.value, 152, 155, 0.52, False, False),
        ("BSV-GLA", "BSV", "GLA", LaneType.FEEDER.value, 266, 265, 0.50, False, False),
        ("BUH-IAS", "BUH", "IAS", LaneType.LINEHAUL.value, 392, 380, 0.67, True, True),
        ("BUH-SBI", "BUH", "SBI", LaneType.FEEDER.value, 278, 255, 0.57, False, False),
    ]

    for lane_key, o_key, d_key, lane_type, km, mins, min_load, reroute, premium in lane_rows:
        lane_id = lane_services.create_lane(
            {
                "laneCode": f"{DEMO_PREFIX}-LN-{lane_key}",
                "originFacilityId": ctx.facilities[o_key],
                "destinationFacilityId": ctx.facilities[d_key],
                "laneType": lane_type,
                "isActive": True,
                "defaultDistanceKm": km,
                "defaultDurationMin": mins,
                "defaultMinLoadFactor": min_load,
                "defaultMaxWaitMin": 30,
                "supportsPremiumProtection": premium,
                "supportsReroute": reroute,
                "priorityRank": 10,
            },
            user_id="demo-seed",
        )
        ctx.lanes[lane_key] = lane_id


def seed_planning_cycles(ctx: SeedContext) -> None:
    base_day = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)
    rows = [
        (
            "NATIONAL-NIGHT",
            PlanningCycleType.NIGHTLY.value,
            base_day,
            None,
            "Nightly national linehaul wave.",
        ),
        (
            "BUH-FEEDER-AM",
            PlanningCycleType.FEEDER.value,
            base_day,
            ctx.facilities["BUH"],
            "Morning feeder release from Bucharest hub.",
        ),
        (
            "TSR-RECOVERY",
            PlanningCycleType.RECOVERY.value,
            base_day,
            ctx.facilities["TSR"],
            "Recovery cycle after west-corridor congestion.",
        ),
    ]

    for key, cycle_type, planning_date, scope_facility_id, notes in rows:
        cycle_id = cycle_services.create_cycle(
            {
                "cycleCode": f"{DEMO_PREFIX}-CYC-{key}",
                "cycleType": cycle_type,
                "planningDate": planning_date.isoformat(),
                "scopeFacilityId": scope_facility_id or "",
                "status": PlanningCycleStatus.PUBLISHED.value,
                "startedAt": (planning_date - timedelta(hours=8)).isoformat(),
                "publishedAt": (planning_date - timedelta(hours=2)).isoformat(),
                "createdBy": "network.planner",
                "approvedBy": "ops.manager",
                "notes": notes,
            },
            user_id="demo-seed",
        )
        ctx.cycles[key] = cycle_id


def seed_trip_plans(ctx: SeedContext) -> None:
    # Local operations are expressed in UTC offsets from current day for demo realism.
    d0 = ctx.now.replace(hour=0, minute=0, second=0, microsecond=0)

    rows = [
        ("LH-CLJ-BUH-01", "NATIONAL-NIGHT", "CLJ-BUH", 18, 30, 2, 50, ServiceStrategy.MIXED.value, 4200, 34.0, 28, 3650, 0.78),
        ("LH-TSR-BUH-01", "NATIONAL-NIGHT", "TSR-BUH", 17, 45, 2, 40, ServiceStrategy.PREMIUM_PROTECTED.value, 4600, 36.5, 30, 3920, 0.80),
        ("LH-IAS-BUH-01", "NATIONAL-NIGHT", "IAS-BUH", 19, 10, 2, 55, ServiceStrategy.MIXED.value, 3500, 29.0, 24, 3180, 0.73),
        ("LH-BSV-BUH-01", "NATIONAL-NIGHT", "BSV-BUH", 22, 15, 1, 35, ServiceStrategy.DIRECT.value, 2200, 17.2, 14, 1800, 0.69),
        ("FD-BUH-CTA-01", "BUH-FEEDER-AM", "BUH-CTA", 4, 40, 8, 5, ServiceStrategy.ECONOMY_CONSOLIDATED.value, 1600, 12.0, 11, 1180, 0.61),
        ("FD-BUH-CRV-01", "BUH-FEEDER-AM", "BUH-CRV", 5, 5, 8, 40, ServiceStrategy.MIXED.value, 1700, 13.1, 12, 1300, 0.63),
        ("FD-CLJ-ORA-01", "BUH-FEEDER-AM", "CLJ-ORA", 5, 15, 7, 50, ServiceStrategy.DIRECT.value, 900, 7.8, 8, 650, 0.56),
        ("FD-BSV-GLA-01", "BUH-FEEDER-AM", "BSV-GLA", 4, 55, 9, 20, ServiceStrategy.ECONOMY_CONSOLIDATED.value, 980, 8.0, 7, 690, 0.54),
        ("RC-BUH-IAS-EX1", "TSR-RECOVERY", "BUH-IAS", 1, 20, 7, 40, ServiceStrategy.PREMIUM_PROTECTED.value, 2800, 23.0, 17, 2100, 0.65),
        ("FD-BUH-SBI-01", "BUH-FEEDER-AM", "BUH-SBI", 4, 20, 8, 15, ServiceStrategy.MIXED.value, 1300, 9.4, 9, 880, 0.59),
    ]

    for plan_key, cycle_key, lane_key, dep_h, dep_m, arr_h, arr_m, strategy, kg, m3, lu, parcels, lf in rows:
        dep = d0 + timedelta(hours=dep_h, minutes=dep_m)
        arr = d0 + timedelta(hours=arr_h, minutes=arr_m)
        if arr <= dep:
            arr = arr + timedelta(days=1)
        lane_doc = lane_services.get_lane(ctx.lanes[lane_key])
        trip_plan_id = trip_plan_services.create_trip_plan(
            {
                "tripPlanCode": f"{DEMO_PREFIX}-TP-{plan_key}",
                "planningCycleId": ctx.cycles[cycle_key],
                "laneId": ctx.lanes[lane_key],
                "originFacilityId": str(lane_doc["originFacilityId"]),
                "destinationFacilityId": str(lane_doc["destinationFacilityId"]),
                "plannedDepartureAt": dep.isoformat(),
                "plannedArrivalAt": arr.isoformat(),
                "requiredArrivalWaveCode": "AM-WAVE-01" if arr.hour <= 9 else "NIGHT-WAVE-01",
                "vehicleTypeName": "40T Curtainsider",
                "serviceStrategy": strategy,
                "plannedWeightKg": kg,
                "plannedVolumeM3": m3,
                "plannedLoadUnits": lu,
                "plannedParcelCount": parcels,
                "targetLoadFactor": lf,
                "status": TripPlanStatus.PUBLISHED.value,
                "planningNotes": "Romania demo plan row.",
            },
            user_id="demo-seed",
        )
        ctx.trip_plans[plan_key] = trip_plan_id


def seed_trips(ctx: SeedContext) -> None:
    trip_rows = [
        ("T-CLJ-BUH-001", "LH-CLJ-BUH-01", TripState.IN_TRANSIT.value, LiveExecutionStatus.AT_RISK.value),
        ("T-TSR-BUH-002", "LH-TSR-BUH-01", TripState.UNLOADING.value, LiveExecutionStatus.MINOR_RISK.value),
        ("T-IAS-BUH-003", "LH-IAS-BUH-01", TripState.COMPLETED.value, LiveExecutionStatus.ON_SCHEDULE.value),
        ("T-BSV-BUH-004", "LH-BSV-BUH-01", TripState.ARRIVED.value, LiveExecutionStatus.MINOR_RISK.value),
        ("T-BUH-CTA-005", "FD-BUH-CTA-01", TripState.ASSIGNED.value, LiveExecutionStatus.ON_SCHEDULE.value),
        ("T-BUH-CRV-006", "FD-BUH-CRV-01", TripState.READY_TO_DISPATCH.value, LiveExecutionStatus.ON_SCHEDULE.value),
        ("T-CLJ-ORA-007", "FD-CLJ-ORA-01", TripState.LOADING.value, LiveExecutionStatus.ON_SCHEDULE.value),
        # Story B — feeder to Galati dispatched and now in transit (minor risk, ETA slightly late)
        ("T-BSV-GLA-008", "FD-BSV-GLA-01", TripState.IN_TRANSIT.value, LiveExecutionStatus.MINOR_RISK.value),
        ("T-BUH-IAS-009", "RC-BUH-IAS-EX1", TripState.EXCEPTION.value, LiveExecutionStatus.RECOVERY_IN_PROGRESS.value),
        # Story B — feeder to Sibiu stopped unexpectedly; GPS shows vehicle halted near Pitesti
        ("T-BUH-SBI-010", "FD-BUH-SBI-01", TripState.IN_TRANSIT.value, LiveExecutionStatus.STOPPED_UNEXPECTEDLY.value),
    ]

    for trip_key, plan_key, target_status, live_status in trip_rows:
        trip_id = dispatch_services.create_trip_from_trip_plan(
            {
                "tripPlanId": ctx.trip_plans[plan_key],
                "tripCode": f"{DEMO_PREFIX}-TRIP-{trip_key}",
                "assignedVehicleCode": f"B-{trip_key[-3:]}-DMR",
                "assignedTrailerCode": f"TR-{trip_key[-3:]}",
                "carrierName": "Demo Carrier Network",
                "driverName": "Driver Demo",
                "driverPhone": "+40 700 100 100",
                "sealNo": f"SEAL-{trip_key[-3:]}",
            },
            user_id="demo-seed",
        )
        _transition_trip_to(trip_id, target_status)
        dispatch_services.update_live_execution_status(trip_id, live_status, user_id="demo-seed")
        ctx.trips[trip_key] = trip_id


def seed_trip_execution_checks(ctx: SeedContext) -> None:
    rows = [
        (
            "T-BUH-CRV-006",
            ManifestClosureStatus.CLOSED.value,
            LoadCompletenessStatus.COMPLETE.value,
            True,
            True,
            True,
            True,
            True,
            "Ready for release to Craiova depot.",
        ),
        (
            "T-BUH-CTA-005",
            ManifestClosureStatus.IN_PROGRESS.value,
            LoadCompletenessStatus.PARTIAL.value,
            True,
            False,
            True,
            False,
            False,
            "Blocked outbound: driver replacement pending and manifest incomplete.",
        ),
        (
            "T-CLJ-ORA-007",
            ManifestClosureStatus.IN_PROGRESS.value,
            LoadCompletenessStatus.PARTIAL.value,
            True,
            True,
            True,
            False,
            False,
            "Loading still in progress.",
        ),
    ]

    for trip_key, manifest, load_status, vehicle, driver, gate, docs, seal, note in rows:
        payload = {
            "manifestClosureStatus": manifest,
            "loadCompletenessStatus": load_status,
            "vehicleReady": vehicle,
            "driverReady": driver,
            "gateReady": gate,
            "documentsReady": docs,
            "sealApplied": seal,
            "notes": note,
            "checkedBy": "shift.supervisor",
        }
        for code in [
            "VEHICLE_ASSIGNED",
            "DRIVER_ASSIGNED",
            "GATE_ASSIGNED",
            "LOAD_COMPLETED",
            "MANIFEST_CLOSED",
            "SEAL_APPLIED",
            "DOCUMENTS_READY",
        ]:
            payload[f"check_{code}"] = vehicle if code == "VEHICLE_ASSIGNED" else True
            payload[f"checkNote_{code}"] = ""
        payload["check_DRIVER_ASSIGNED"] = driver
        payload["check_LOAD_COMPLETED"] = load_status == LoadCompletenessStatus.COMPLETE.value
        payload["check_MANIFEST_CLOSED"] = manifest == ManifestClosureStatus.CLOSED.value
        payload["check_SEAL_APPLIED"] = seal
        payload["check_DOCUMENTS_READY"] = docs

        hub_ops_services.upsert_trip_execution_check(ctx.trips[trip_key], payload, user_id="demo-seed")


def seed_gate_assignments(ctx: SeedContext) -> None:
    now = ctx.now
    rows = [
        ("T-BUH-CRV-006", "BUH-OUT-01", GateAssignmentType.OUTBOUND.value, -40, 15, GateAssignmentStatus.ACTIVE.value),
        ("T-BUH-CTA-005", "BUH-OUT-02", GateAssignmentType.OUTBOUND.value, 15, 85, GateAssignmentStatus.PLANNED.value),
        ("T-TSR-BUH-002", "BUH-IN-01", GateAssignmentType.INBOUND.value, -120, -20, GateAssignmentStatus.ACTIVE.value),
        ("T-BSV-BUH-004", "BUH-IN-02", GateAssignmentType.INBOUND.value, -70, 10, GateAssignmentStatus.PLANNED.value),
        ("T-IAS-BUH-003", "BUH-IN-01", GateAssignmentType.INBOUND.value, -360, -250, GateAssignmentStatus.COMPLETED.value),
        ("T-CLJ-ORA-007", "CLJ-OUT-01", GateAssignmentType.OUTBOUND.value, -25, 40, GateAssignmentStatus.ACTIVE.value),
    ]

    for trip_key, gate_key, assignment_type, start_min, end_min, status in rows:
        start = now + timedelta(minutes=start_min)
        end = now + timedelta(minutes=end_min)
        hub_ops_services.create_gate_assignment(
            {
                "tripId": ctx.trips[trip_key],
                "gateId": ctx.gates[gate_key],
                "assignmentType": assignment_type,
                "plannedStartAt": start.isoformat(),
                "plannedEndAt": end.isoformat(),
                "actualStartAt": start.isoformat() if status in {GateAssignmentStatus.ACTIVE.value, GateAssignmentStatus.COMPLETED.value} else "",
                "actualEndAt": end.isoformat() if status == GateAssignmentStatus.COMPLETED.value else "",
                "status": status,
                "notes": "Demo gate slot assignment.",
            },
            user_id="demo-seed",
        )


def seed_reconciliations(ctx: SeedContext) -> None:
    rows = [
        (
            "T-IAS-BUH-003",
            ReconciliationStatus.RECONCILED.value,
            24,
            24,
            3180,
            3180,
            "Inbound reconciled with minor parcel recount.",
            "",
        ),
        (
            "T-TSR-BUH-002",
            ReconciliationStatus.DISCREPANCY_FOUND.value,
            30,
            28,
            3920,
            3850,
            "Two load units pending investigation at unloading.",
            ReconciliationDiscrepancyType.MISSING_LOAD_UNITS.value,
        ),
        (
            "T-BSV-BUH-004",
            ReconciliationStatus.IN_PROGRESS.value,
            14,
            13,
            1800,
            1730,
            "Receiving in progress, one cage still in yard.",
            ReconciliationDiscrepancyType.PARCEL_COUNT_MISMATCH.value,
        ),
    ]

    for trip_key, status, exp_lu, act_lu, exp_pc, act_pc, notes, discrepancy in rows:
        hub_ops_services.upsert_trip_reconciliation(
            ctx.trips[trip_key],
            {
                "reconciliationStatus": status,
                "expectedLoadUnits": exp_lu,
                "actualLoadUnits": act_lu,
                "expectedParcelCount": exp_pc,
                "actualParcelCount": act_pc,
                "discrepancyType": discrepancy,
                "notes": notes,
            },
            user_id="demo-seed",
        )


def seed_sort_plans(ctx: SeedContext) -> None:
    today = ctx.now.date().isoformat()
    rows = [
        (
            "BUH-NIGHT-W1",
            "BUH",
            "BUH-WAVE-01",
            SortPlanStatus.ACTIVE.value,
            -180,
            150,
            -160,
            None,
            "Bucharest night sort wave for national outbound and feeder release.",
        ),
        (
            "CLJ-REGIONAL-W1",
            "CLJ",
            "CLJ-WAVE-REG",
            SortPlanStatus.PLANNED.value,
            -40,
            220,
            None,
            None,
            "Cluj regional sort wave.",
        ),
    ]

    for key, facility_key, wave_code, status, p_start, p_end, a_start, a_end, notes in rows:
        sort_plan_id = hub_ops_services.create_sort_plan(
            {
                "sortPlanCode": f"{DEMO_PREFIX}-SP-{key}",
                "facilityId": ctx.facilities[facility_key],
                "businessDate": today,
                "sortWaveCode": wave_code,
                "status": status,
                "plannedStartAt": (ctx.now + timedelta(minutes=p_start)).isoformat(),
                "plannedEndAt": (ctx.now + timedelta(minutes=p_end)).isoformat(),
                "actualStartAt": (ctx.now + timedelta(minutes=a_start)).isoformat() if a_start is not None else "",
                "actualEndAt": (ctx.now + timedelta(minutes=a_end)).isoformat() if a_end is not None else "",
                "notes": notes,
            },
            user_id="demo-seed",
        )
        ctx.sort_plans[key] = sort_plan_id


def seed_chutes(ctx: SeedContext) -> None:
    rows = [
        ("BUH-CH-01", "BUH", "A", ChuteStatus.AVAILABLE.value, 1900),
        ("BUH-CH-02", "BUH", "A", ChuteStatus.AVAILABLE.value, 1700),
        ("BUH-CH-03", "BUH", "B", ChuteStatus.OCCUPIED.value, 1600),
        ("BUH-CH-90", "BUH", "MANUAL", ChuteStatus.AVAILABLE.value, 500),
        ("CLJ-CH-01", "CLJ", "R1", ChuteStatus.AVAILABLE.value, 1200),
        ("CLJ-CH-02", "CLJ", "R1", ChuteStatus.AVAILABLE.value, 1200),
    ]

    for chute_code, facility_key, zone, status, cap in rows:
        chute_id = hub_ops_services.create_chute(
            {
                "chuteCode": f"DMC-{chute_code}",
                "facilityId": ctx.facilities[facility_key],
                "sorterZone": zone,
                "sorterName": f"{facility_key} sorter",
                "status": status,
                "maxCapacityPerHour": cap,
                "isActive": True,
            },
            user_id="demo-seed",
        )
        ctx.chutes[chute_code] = chute_id


def seed_chute_assignments(ctx: SeedContext) -> None:
    rows = [
        (
            "BUH-NIGHT-W1",
            "BUH-CH-01",
            ChuteAssignmentDestinationType.LANE.value,
            ctx.lanes["BUH-CRV"],
            "",
            ServiceStrategy.MIXED.value,
            700,
            520,
            90,
            ChuteAssignmentStatus.ACTIVE.value,
        ),
        (
            "BUH-NIGHT-W1",
            "BUH-CH-02",
            ChuteAssignmentDestinationType.FACILITY.value,
            ctx.facilities["CTA"],
            "",
            ServiceStrategy.ECONOMY_CONSOLIDATED.value,
            620,
            480,
            80,
            ChuteAssignmentStatus.ACTIVE.value,
        ),
        (
            "BUH-NIGHT-W1",
            "BUH-CH-90",
            ChuteAssignmentDestinationType.MANUAL_BIN.value,
            "",
            "Manual exception feed",
            ServiceStrategy.MIXED.value,
            100,
            36,
            50,
            ChuteAssignmentStatus.ACTIVE.value,
        ),
        # Story F — BUH-CH-03 is OCCUPIED sorting Iasi-bound parcels (third active chute at BUH)
        (
            "BUH-NIGHT-W1",
            "BUH-CH-03",
            ChuteAssignmentDestinationType.FACILITY.value,
            ctx.facilities["IAS"],
            "",
            ServiceStrategy.MIXED.value,
            580,
            340,
            75,
            ChuteAssignmentStatus.ACTIVE.value,
        ),
        (
            "CLJ-REGIONAL-W1",
            "CLJ-CH-01",
            ChuteAssignmentDestinationType.LANE.value,
            ctx.lanes["CLJ-ORA"],
            "",
            ServiceStrategy.DIRECT.value,
            320,
            0,
            70,
            ChuteAssignmentStatus.PLANNED.value,
        ),
    ]

    for sort_key, chute_key, dst_type, ref_id, label, strategy, planned, actual, priority, status in rows:
        hub_ops_services.create_chute_assignment(
            {
                "sortPlanId": ctx.sort_plans[sort_key],
                "chuteId": ctx.chutes[chute_key],
                "sortDestinationType": dst_type,
                "sortDestinationRefId": ref_id,
                "sortDestinationLabel": label,
                "serviceStrategy": strategy,
                "plannedVolume": planned,
                "actualVolume": actual,
                "priority": priority,
                "status": status,
                "notes": "Demo chute assignment",
            },
            user_id="demo-seed",
        )


def seed_shipments(ctx: SeedContext, mode: str = "standard") -> None:
    db = get_db()
    # standard: 50 shipments; rich: 80 shipments for deeper volume demos.
    total = 80 if mode == "rich" else 50
    shipment_rows = []
    for idx in range(1, total + 1):
        code = f"AWB-DMR-2026-{idx:05d}"
        origin_key = "CLJ" if idx <= 14 else "TSR" if idx <= 24 else "IAS" if idx <= 35 else "BUH"
        dest_key = "BUH" if idx <= 24 else "CTA" if idx <= 34 else "CRV" if idx <= 42 else "SBI"
        shipment_rows.append(
            {
                "shipmentNo": code,
                "serviceClass": "STANDARD" if idx % 5 else "PREMIUM",
                "servicePriority": "STANDARD" if idx % 5 else "PREMIUM",
                "originFacilityId": ObjectId(ctx.facilities[origin_key]),
                "destinationFacilityId": ObjectId(ctx.facilities[dest_key]),
                "declaredWeightKg": float(2 + (idx % 6)),
                "declaredParcelCount": int(1 + (idx % 3)),
                "status": "IN_NETWORK",
                "isAdr": idx % 11 == 0,
                "unNumber": "1203" if idx % 11 == 0 else None,
                "properShippingName": "FLAMMABLE LIQUID, N.O.S." if idx % 11 == 0 else None,
                "adrClass": "3" if idx % 11 == 0 else None,
                "subsidiaryRiskClasses": ["6.1"] if idx % 22 == 0 else [],
                "packingGroup": "II" if idx % 11 == 0 else None,
                "limitedQuantityFlag": idx % 9 == 0,
                "exceptedQuantityFlag": False,
                "requiresSegregation": idx % 10 == 0,
                "requiresDedicatedVehicle": idx % 17 == 0,
                "specialHandlingNotes": "Keep segregated from oxidizers." if idx % 10 == 0 else None,
                "transportProfileStatus": (
                    "DEDICATED_HANDLING"
                    if idx % 17 == 0
                    else "ADR"
                    if idx % 11 == 0
                    else "NORMAL"
                ),
                "createdAt": ctx.now - timedelta(hours=14, minutes=idx * 3),
                "updatedAt": ctx.now - timedelta(hours=2, minutes=idx),
                "demoTag": "romania-middle-mile",
            }
        )

    result = db.shipments.insert_many(shipment_rows)
    for row, sid in zip(shipment_rows, result.inserted_ids):
        ctx.shipments[row["shipmentNo"]] = str(sid)


def seed_load_units(ctx: SeedContext) -> None:
    rows = [
        # Inbound linehaul to Bucharest with grouped examples.
        ("LU-PAL-CLJ-001", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-CLJ-BUH-001", "CLJ", "BUH", LoadUnitStatus.IN_TRANSIT.value, "GRP-CLJ-BUH-001", 420, 3.8, 120),
        ("LU-CAG-CLJ-002", LoadUnitType.CAGE.value, LoadUnitHandlingMode.NESTED_GROUP.value, "T-CLJ-BUH-001", "CLJ", "BUH", LoadUnitStatus.IN_TRANSIT.value, "GRP-CLJ-BUH-002", 310, 3.0, 96),
        ("LU-BAG-CLJ-021", LoadUnitType.BAG.value, LoadUnitHandlingMode.GROUPED.value, "T-CLJ-BUH-001", "CLJ", "BUH", LoadUnitStatus.IN_TRANSIT.value, "BAG-CLJ-021", 85, 0.9, 44),
        ("LU-BAG-CLJ-022", LoadUnitType.BAG.value, LoadUnitHandlingMode.GROUPED.value, "T-CLJ-BUH-001", "CLJ", "BUH", LoadUnitStatus.IN_TRANSIT.value, "BAG-CLJ-022", 80, 0.8, 41),
        ("LU-ROL-TSR-101", LoadUnitType.ROLL_CONTAINER.value, LoadUnitHandlingMode.GROUPED.value, "T-TSR-BUH-002", "TSR", "BUH", LoadUnitStatus.UNLOADED.value, "GRP-TSR-BUH-101", 260, 2.5, 78),
        ("LU-PAL-TSR-102", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-TSR-BUH-002", "TSR", "BUH", LoadUnitStatus.UNLOADED.value, "GRP-TSR-BUH-102", 390, 3.6, 125),
        ("LU-CAG-TSR-103", LoadUnitType.CAGE.value, LoadUnitHandlingMode.GROUPED.value, "T-TSR-BUH-002", "TSR", "BUH", LoadUnitStatus.ARRIVED_AT_FACILITY.value, "GRP-TSR-BUH-103", 320, 2.9, 98),
        ("LU-PAL-IAS-201", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-IAS-BUH-003", "IAS", "BUH", LoadUnitStatus.RELEASED_TO_NEXT_PROCESS.value, "GRP-IAS-BUH-201", 350, 3.0, 110),
        ("LU-BAG-IAS-202", LoadUnitType.BAG.value, LoadUnitHandlingMode.GROUPED.value, "T-IAS-BUH-003", "IAS", "BUH", LoadUnitStatus.RELEASED_TO_NEXT_PROCESS.value, "BAG-IAS-202", 70, 0.7, 38),
        ("LU-PAL-BUH-301", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-CRV-006", "BUH", "CRV", LoadUnitStatus.LOADED.value, "GRP-BUH-CRV-301", 300, 2.7, 92),
        ("LU-CAG-BUH-302", LoadUnitType.CAGE.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-CRV-006", "BUH", "CRV", LoadUnitStatus.LOADED.value, "GRP-BUH-CRV-302", 280, 2.2, 76),
        ("LU-BAG-BUH-303", LoadUnitType.BAG.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-CTA-005", "BUH", "CTA", LoadUnitStatus.ALLOCATED_TO_TRIP.value, "BAG-BUH-303", 65, 0.6, 34),
        ("LU-PAL-BUH-304", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-CTA-005", "BUH", "CTA", LoadUnitStatus.ALLOCATED_TO_TRIP.value, "GRP-BUH-CTA-304", 295, 2.4, 88),
        ("LU-ROL-CLJ-401", LoadUnitType.ROLL_CONTAINER.value, LoadUnitHandlingMode.GROUPED.value, "T-CLJ-ORA-007", "CLJ", "ORA", LoadUnitStatus.ALLOCATED_TO_TRIP.value, "GRP-CLJ-ORA-401", 210, 1.8, 58),
        ("LU-CAG-BSV-501", LoadUnitType.CAGE.value, LoadUnitHandlingMode.GROUPED.value, "T-BSV-GLA-008", "BSV", "GLA", LoadUnitStatus.IN_TRANSIT.value, "GRP-BSV-GLA-501", 240, 2.1, 65),
        ("LU-PAL-BUH-601", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-IAS-009", "BUH", "IAS", LoadUnitStatus.EXCEPTION_HOLD.value, "GRP-BUH-IAS-601", 200, 1.9, 54),
        ("LU-BULK-BUH-602", LoadUnitType.BULK.value, LoadUnitHandlingMode.LOOSE.value, "T-BUH-IAS-009", "BUH", "IAS", LoadUnitStatus.EXCEPTION_HOLD.value, None, 140, 1.4, 30),
        # Sibiu feeder — in transit with truck, stopped near Pitesti. Story B / stopped-unexpectedly.
        ("LU-PAL-BUH-701", LoadUnitType.PALLET.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-SBI-010", "BUH", "SBI", LoadUnitStatus.IN_TRANSIT.value, "GRP-BUH-SBI-701", 255, 2.3, 72),
        ("LU-CAG-BUH-702", LoadUnitType.CAGE.value, LoadUnitHandlingMode.GROUPED.value, "T-BUH-SBI-010", "BUH", "SBI", LoadUnitStatus.IN_TRANSIT.value, "GRP-BUH-SBI-702", 180, 1.6, 48),
    ]

    for lu_code, lu_type, mode, trip_key, org_key, dst_key, status, group_code, kg, m3, parcels in rows:
        group_label_status = "PRINTED" if mode != LoadUnitHandlingMode.LOOSE.value else "NOT_REQUIRED"
        load_unit_id = dispatch_services.create_load_unit(
            {
                "loadUnitCode": f"{DEMO_PREFIX}-{lu_code}",
                "loadUnitType": lu_type,
                "currentStatus": status,
                "handlingMode": mode,
                "groupBarcode": group_code,
                "groupQrCode": f"QR-{group_code}" if group_code else "",
                "groupLabelStatus": group_label_status,
                "groupLabelPrintedAt": ctx.now.isoformat() if mode != LoadUnitHandlingMode.LOOSE.value else "",
                "originFacilityId": ctx.facilities[org_key],
                "currentFacilityId": ctx.facilities[dst_key] if "IN_TRANSIT" not in status else ctx.facilities[org_key],
                "destinationFacilityId": ctx.facilities[dst_key],
                "tripId": ctx.trips[trip_key],
                "sealed": mode != LoadUnitHandlingMode.LOOSE.value,
                "weightKg": kg,
                "volumeM3": m3,
                "parcelCount": parcels,
                "notes": "Demo seeded load unit",
            },
            user_id="demo-seed",
        )
        ctx.load_units[lu_code] = load_unit_id


def seed_load_unit_items(ctx: SeedContext) -> None:
    # Nested/grouped memberships: cage contains bags; bags contain shipments.
    dispatch_services.create_load_unit_item(
        ctx.load_units["LU-CAG-CLJ-002"],
        {
            "itemType": "LOAD_UNIT",
            "itemRefId": ctx.load_units["LU-BAG-CLJ-021"],
            "quantity": 1,
        },
        user_id="demo-seed",
    )
    dispatch_services.create_load_unit_item(
        ctx.load_units["LU-CAG-CLJ-002"],
        {
            "itemType": "LOAD_UNIT",
            "itemRefId": ctx.load_units["LU-BAG-CLJ-022"],
            "quantity": 1,
        },
        user_id="demo-seed",
    )

    shipment_keys = sorted(ctx.shipments.keys())
    for shipment_no in shipment_keys[:10]:
        dispatch_services.create_load_unit_item(
            ctx.load_units["LU-PAL-CLJ-001"],
            {
                "itemType": "SHIPMENT",
                "itemRefId": ctx.shipments[shipment_no],
                "quantity": 1,
            },
            user_id="demo-seed",
        )

    for shipment_no in shipment_keys[10:16]:
        dispatch_services.create_load_unit_item(
            ctx.load_units["LU-BAG-CLJ-021"],
            {
                "itemType": "SHIPMENT",
                "itemRefId": ctx.shipments[shipment_no],
                "quantity": 1,
            },
            user_id="demo-seed",
        )

    for shipment_no in shipment_keys[16:22]:
        dispatch_services.create_load_unit_item(
            ctx.load_units["LU-BAG-CLJ-022"],
            {
                "itemType": "SHIPMENT",
                "itemRefId": ctx.shipments[shipment_no],
                "quantity": 1,
            },
            user_id="demo-seed",
        )


def seed_handling_events(ctx: SeedContext) -> None:
    events = [
        # Late inbound story: Cluj to Bucharest is in transit with recent gate checks.
        ("001", HandlingEventType.GATE_CHECK_OUT.value, "CLJ", "T-CLJ-BUH-001", None, "CLJ-OUT-01", -260, HandlingEventResultStatus.SUCCESS.value, "Night linehaul departed Cluj."),
        ("002", HandlingEventType.TRIP_ARRIVAL_CONFIRMED.value, "BUH", "T-TSR-BUH-002", None, "BUH-IN-01", -95, HandlingEventResultStatus.SUCCESS.value, "Trip reached Bucharest with 35 min delay."),
        ("003", HandlingEventType.UNLOAD_STARTED.value, "BUH", "T-TSR-BUH-002", None, "BUH-IN-01", -70, HandlingEventResultStatus.SUCCESS.value, "Unload wave started at gate."),
        ("004", HandlingEventType.LOAD_UNIT_UNLOADED.value, "BUH", "T-TSR-BUH-002", "LU-ROL-TSR-101", "BUH-IN-01", -60, HandlingEventResultStatus.SUCCESS.value, "Accepted unload scan via group barcode."),
        ("005", HandlingEventType.LOAD_UNIT_UNLOADED.value, "BUH", "T-TSR-BUH-002", "LU-PAL-TSR-102", "BUH-IN-01", -55, HandlingEventResultStatus.SUCCESS.value, "Accepted unload scan via load unit code."),
        ("006", HandlingEventType.SENT_TO_OVERFLOW.value, "BUH", "T-TSR-BUH-002", "LU-CAG-TSR-103", "BUH-IN-01", -40, HandlingEventResultStatus.WARNING.value, "Sent to overflow due to temporary congestion in zone B."),
        ("007", HandlingEventType.LOAD_STARTED.value, "BUH", "T-BUH-CRV-006", None, "BUH-OUT-01", -35, HandlingEventResultStatus.SUCCESS.value, "Outbound loading started."),
        ("008", HandlingEventType.LOAD_UNIT_LOADED.value, "BUH", "T-BUH-CRV-006", "LU-PAL-BUH-301", "BUH-OUT-01", -28, HandlingEventResultStatus.SUCCESS.value, "Accepted load scan with pallet barcode."),
        ("009", HandlingEventType.LOAD_UNIT_LOADED.value, "BUH", "T-BUH-CRV-006", "LU-CAG-BUH-302", "BUH-OUT-01", -25, HandlingEventResultStatus.SUCCESS.value, "Accepted load scan with cage barcode."),
        ("010", HandlingEventType.LOAD_COMPLETED.value, "BUH", "T-BUH-CRV-006", None, "BUH-OUT-01", -15, HandlingEventResultStatus.SUCCESS.value, "Load complete and ready for manifest closure."),
        ("011", HandlingEventType.SENT_TO_EXCEPTION.value, "BUH", "T-BUH-IAS-009", "LU-PAL-BUH-601", "BUH-OUT-02", -18, HandlingEventResultStatus.WARNING.value, "Wrong destination label detected during recovery wave."),
        ("012", HandlingEventType.GATE_CHECK_IN.value, "BUH", "T-BSV-BUH-004", None, "BUH-IN-02", -52, HandlingEventResultStatus.SUCCESS.value, "Trip queued for receiving gate."),
        # Story A / G: completed inbound from Iasi — full arrival-to-unload sequence
        ("013", HandlingEventType.TRIP_ARRIVAL_CONFIRMED.value, "BUH", "T-IAS-BUH-003", None, "BUH-IN-01", -385, HandlingEventResultStatus.SUCCESS.value, "Iasi linehaul arrived on schedule."),
        ("014", HandlingEventType.UNLOAD_STARTED.value, "BUH", "T-IAS-BUH-003", None, "BUH-IN-01", -365, HandlingEventResultStatus.SUCCESS.value, "Unload session opened, full crew on gate."),
        ("015", HandlingEventType.LOAD_UNIT_UNLOADED.value, "BUH", "T-IAS-BUH-003", "LU-PAL-IAS-201", "BUH-IN-01", -355, HandlingEventResultStatus.SUCCESS.value, "Pallet unloaded cleanly via group barcode."),
        ("016", HandlingEventType.LOAD_UNIT_UNLOADED.value, "BUH", "T-IAS-BUH-003", "LU-BAG-IAS-202", "BUH-IN-01", -349, HandlingEventResultStatus.SUCCESS.value, "Bag counted and signed off."),
        ("017", HandlingEventType.UNLOAD_COMPLETED.value, "BUH", "T-IAS-BUH-003", None, "BUH-IN-01", -335, HandlingEventResultStatus.SUCCESS.value, "Unload complete. All units matched. Cleared for sorter induction."),
        # Story B: Sibiu feeder departed BUH but is now stopped — last known check-out scan
        ("018", HandlingEventType.GATE_CHECK_OUT.value, "BUH", "T-BUH-SBI-010", None, "BUH-OUT-02", -205, HandlingEventResultStatus.SUCCESS.value, "Feeder departed BUH outbound gate for Sibiu."),
    ]

    for seq, event_type, fac_key, trip_key, lu_key, gate_key, minutes_offset, result, notes in events:
        hub_ops_services.create_handling_event(
            {
                "eventCode": f"{DEMO_PREFIX}-EVT-{seq}",
                "eventType": event_type,
                "facilityId": ctx.facilities[fac_key],
                "tripId": ctx.trips[trip_key],
                "loadUnitId": ctx.load_units[lu_key] if lu_key else "",
                "gateId": ctx.gates[gate_key] if gate_key else "",
                "chuteId": "",
                "operatorName": DEMO_OPERATOR["operatorName"],
                "operatorCode": DEMO_OPERATOR["operatorCode"],
                "deviceCode": DEMO_OPERATOR["deviceCode"],
                "scannedCode": f"SCAN-{seq}",
                "eventAt": (ctx.now + timedelta(minutes=minutes_offset)).isoformat(),
                "resultStatus": result,
                "notes": notes,
            },
            user_id="demo-seed",
        )


def seed_scan_sessions(ctx: SeedContext) -> None:
    db = get_db()
    now = ctx.now

    db.unload_sessions.insert_many(
        [
            {
                "tripId": ObjectId(ctx.trips["T-TSR-BUH-002"]),
                "facilityId": ObjectId(ctx.facilities["BUH"]),
                "gateId": ObjectId(ctx.gates["BUH-IN-01"]),
                "startedBy": {
                    "operatorName": DEMO_OPERATOR["operatorName"],
                    "operatorCode": DEMO_OPERATOR["operatorCode"],
                    "deviceCode": DEMO_OPERATOR["deviceCode"],
                },
                "startedAt": now - timedelta(minutes=75),
                "endedAt": None,
                "status": "ACTIVE",
                "expectedLoadUnitCount": 30,
                "scannedLoadUnitCount": 2,
                "notes": "Active discrepancy walkthrough session.",
                "createdAt": now - timedelta(minutes=75),
                "updatedAt": now - timedelta(minutes=2),
            },
            {
                "tripId": ObjectId(ctx.trips["T-IAS-BUH-003"]),
                "facilityId": ObjectId(ctx.facilities["BUH"]),
                "gateId": ObjectId(ctx.gates["BUH-IN-01"]),
                "startedBy": {
                    "operatorName": "Mihai Stoica",
                    "operatorCode": "OP-DMR-07",
                    "deviceCode": "HHT-DMR-07",
                },
                "startedAt": now - timedelta(hours=6),
                "endedAt": now - timedelta(hours=5, minutes=15),
                "status": "COMPLETED",
                "expectedLoadUnitCount": 24,
                "scannedLoadUnitCount": 24,
                "notes": "Completed inbound unload.",
                "createdAt": now - timedelta(hours=6),
                "updatedAt": now - timedelta(hours=5, minutes=15),
            },
        ]
    )

    db.load_sessions.insert_many(
        [
            {
                "tripId": ObjectId(ctx.trips["T-BUH-CRV-006"]),
                "facilityId": ObjectId(ctx.facilities["BUH"]),
                "gateId": ObjectId(ctx.gates["BUH-OUT-01"]),
                "startedBy": {
                    "operatorName": "Radu Ilie",
                    "operatorCode": "OP-DMR-11",
                    "deviceCode": "HHT-DMR-11",
                },
                "startedAt": now - timedelta(minutes=45),
                "endedAt": now - timedelta(minutes=12),
                "status": LoadSessionStatus.COMPLETED.value,
                "expectedLoadUnitCount": 12,
                "scannedLoadUnitCount": 12,
                "notes": "Completed outbound loading for feeder trip.",
                "createdAt": now - timedelta(minutes=45),
                "updatedAt": now - timedelta(minutes=12),
            },
            {
                "tripId": ObjectId(ctx.trips["T-CLJ-ORA-007"]),
                "facilityId": ObjectId(ctx.facilities["CLJ"]),
                "gateId": ObjectId(ctx.gates["CLJ-OUT-01"]),
                "startedBy": {
                    "operatorName": "Ioana Muresan",
                    "operatorCode": "OP-DMR-03",
                    "deviceCode": "HHT-DMR-03",
                },
                "startedAt": now - timedelta(minutes=22),
                "endedAt": None,
                "status": LoadSessionStatus.ACTIVE.value,
                "expectedLoadUnitCount": 8,
                "scannedLoadUnitCount": 5,
                "notes": "Active loading session.",
                "createdAt": now - timedelta(minutes=22),
                "updatedAt": now - timedelta(minutes=1),
            },
        ]
    )


def seed_exception_cases(ctx: SeedContext) -> None:
    cases = [
        ("UNDERFILL-001", ExceptionCaseType.UNDERFILL.value, ExceptionSeverity.MEDIUM.value, ExceptionState.OPEN.value, "BUH", "T-BUH-CTA-005", "Underfill risk on Bucharest-Constanta feeder", "Current booked volume is below economical threshold."),
        ("CONN-RISK-002", ExceptionCaseType.CONNECTION_RISK.value, ExceptionSeverity.HIGH.value, ExceptionState.ANALYZING.value, "BUH", "T-CLJ-BUH-001", "Late inbound threatens morning feeder wave", "Estimated arrival drifts close to feeder cut-off."),
        ("DISC-003", ExceptionCaseType.DISCREPANCY.value, ExceptionSeverity.HIGH.value, ExceptionState.ESCALATED.value, "BUH", "T-TSR-BUH-002", "Unload discrepancy at Bucharest gate", "Two expected load units missing after first unload scan batch."),
        ("BRKD-004", ExceptionCaseType.VEHICLE_BREAKDOWN.value, ExceptionSeverity.CRITICAL.value, ExceptionState.IN_PROGRESS.value, "BSV", "T-BUH-IAS-009", "Recovery trip vehicle issue", "Primary tractor replaced; recovery trailer reassigned."),
        ("WRONG-DEST-005", ExceptionCaseType.DESTINATION_OVERLOAD.value, ExceptionSeverity.MEDIUM.value, ExceptionState.RESOLVED.value, "BUH", "T-BUH-IAS-009", "Wrong destination load detected", "Load unit diverted to exception hold and corrected."),
        ("MORN-RISK-006", ExceptionCaseType.MORNING_RELEASE_RISK.value, ExceptionSeverity.HIGH.value, ExceptionState.OPEN.value, "CRV", "T-BUH-CRV-006", "Morning release risk at Craiova depot", "Inbound wave may miss first-mile handover window."),
        # Story B — vehicle stopped unexpectedly on BUH→SBI feeder near Pitesti for >90 minutes
        ("STOP-007", ExceptionCaseType.UNEXPECTED_STOP.value, ExceptionSeverity.CRITICAL.value, ExceptionState.IN_PROGRESS.value, "BUH", "T-BUH-SBI-010", "Feeder stopped unexpectedly near Pitesti — vehicle incident", "Vehicle halted on DN7 for over 90 minutes. Recovery dispatch notified. ETA shift estimated +3h."),
    ]

    for code, case_type, severity, status, fac_key, trip_key, summary, details in cases:
        payload = {
            "caseCode": f"{DEMO_PREFIX}-EX-{code}",
            "caseType": case_type,
            "severity": severity,
            "status": status,
            "facilityId": ctx.facilities[fac_key],
            "tripId": ctx.trips[trip_key],
            "loadUnitId": "",
            "shipmentId": "",
            "detectedAt": (ctx.now - timedelta(hours=2)).isoformat(),
            "detectedByType": DetectedByType.SYSTEM.value,
            "assignedTo": "exception.manager",
            "summary": summary,
            "details": details,
            "rootCauseCode": "DEMO_SCENARIO",
        }
        if status == ExceptionState.RESOLVED.value:
            payload["resolvedAt"] = (ctx.now - timedelta(minutes=20)).isoformat()
            payload["resolutionSummary"] = "Resolved during morning quality check."
        exception_services.create_exception_case(payload, user_id="demo-seed")


def seed_trip_positions(ctx: SeedContext) -> None:
    position_sets: dict[str, list[tuple[float, float, int, float, float, str]]] = {
        # Story B — AT_RISK linehaul, currently approaching BUH from CLJ via A1/A3 corridor
        "T-CLJ-BUH-001": [
            (46.7712, 23.6236, -230, 0.0, 180.0, "Departed Cluj hub"),
            (46.2150, 24.1470, -195, 72.0, 175.0, "Targu Mures area"),
            (45.9533, 24.9989, -160, 68.0, 165.0, "Sibiu corridor"),
            (45.6990, 25.4532, -120, 64.0, 155.0, "Approaching Brasov"),
            (45.3224, 25.9860, -75, 42.0, 140.0, "A3 congestion zone — speed reduced"),
            (44.8519, 26.0423, -30, 28.0, 120.0, "Near Bucharest ring road — delayed"),
        ],
        # Story B — feeder in transit Brasov → Galati, minor risk (slightly behind schedule)
        "T-BSV-GLA-008": [
            (45.6579, 25.6012, -195, 0.0, 90.0, "Departed Brasov gate"),
            (45.5110, 26.2320, -140, 62.0, 95.0, "Buzau section"),
            (45.3520, 27.0580, -90, 65.0, 88.0, "Focsani bypass"),
            (45.2670, 27.3760, -55, 66.0, 82.0, "Braila bypass"),
            (45.4353, 28.0079, -20, 44.0, 70.0, "Galati inbound approach — minor delay"),
        ],
        # T-TSR-BUH-002 — arrived; positions show inbound journey (historical trail)
        "T-TSR-BUH-002": [
            (45.7489, 21.2087, -310, 0.0, 90.0, "Left Timisoara terminal"),
            (45.4200, 22.5480, -265, 74.0, 95.0, "Lugoj area"),
            (45.1047, 23.3750, -220, 74.0, 98.0, "Oltenia corridor"),
            (44.9275, 24.9832, -175, 69.0, 100.0, "Pitesti approach"),
            (44.5820, 25.7140, -130, 58.0, 90.0, "Giurgiu / Ploiesti junction area"),
            (44.4380, 26.1150, -95, 12.0, 80.0, "Bucharest yard approach"),
        ],
        # Story B — STOPPED_UNEXPECTEDLY feeder on BUH→SBI route, halted near Pitesti
        "T-BUH-SBI-010": [
            (44.4380, 26.1150, -205, 0.0, 270.0, "Departed BUH outbound gate"),
            (44.3850, 25.7260, -175, 74.0, 268.0, "A1 motorway westbound"),
            (44.3580, 25.2700, -145, 71.0, 265.0, "Approaching Gaesti"),
            (44.3500, 24.9420, -110, 68.0, 262.0, "Pitesti industrial area"),
            # Vehicle stopped — GPS pings show almost no movement
            (44.3462, 24.8699, -80, 5.0, 0.0, "Stopped on DN7 — roadside incident reported"),
            (44.3470, 24.8710, -40, 2.0, 0.0, "Still stopped — recovery team dispatched"),
            (44.3475, 24.8718, -8, 0.0, 0.0, "Vehicle stationary — awaiting recovery"),
        ],
    }

    for trip_key, points in position_sets.items():
        for lat, lon, minutes_offset, speed, heading, note in points:
            monitoring_services.create_trip_position(
                {
                    "tripId": ctx.trips[trip_key],
                    "recordedAt": (ctx.now + timedelta(minutes=minutes_offset)).isoformat(),
                    "latitude": lat,
                    "longitude": lon,
                    "speedKmh": speed,
                    "heading": heading,
                    "sourceType": TripPositionSourceType.GPS.value,
                    "notes": note,
                },
                user_id="demo-seed",
            )


def _transition_trip_to(trip_id: str, target_status: str) -> None:
    order = [
        TripState.PLANNED.value,
        TripState.ASSIGNED.value,
        TripState.LOADING.value,
        TripState.LOADED.value,
        TripState.READY_TO_DISPATCH.value,
        TripState.DISPATCHED.value,
        TripState.IN_TRANSIT.value,
        TripState.ARRIVED.value,
        TripState.AWAITING_DOCK.value,
        TripState.UNLOADING.value,
        TripState.COMPLETED.value,
    ]

    if target_status == TripState.EXCEPTION.value:
        # Move through a plausible path then branch to EXCEPTION.
        dispatch_services.transition_trip_status(trip_id, TripState.ASSIGNED.value, user_id="demo-seed")
        dispatch_services.transition_trip_status(
            trip_id,
            TripState.LOADING.value,
            reason="Recovery trip interrupted by vehicle issue.",
            user_id="demo-seed",
        )
        dispatch_services.transition_trip_status(
            trip_id,
            TripState.EXCEPTION.value,
            reason="Vehicle breakdown reported on departure lane.",
            user_id="demo-seed",
        )
        return

    current = dispatch_services.get_trip(trip_id)
    if not current:
        return
    current_status = current.get("status")
    if current_status == target_status:
        return

    try:
        start_idx = order.index(current_status)
        target_idx = order.index(target_status)
    except ValueError:
        return

    for idx in range(start_idx + 1, target_idx + 1):
        dispatch_services.transition_trip_status(trip_id, order[idx], user_id="demo-seed")


def _reset_demo_only(db) -> None:
    fac_ids = _ids_by_prefix(db.facilities, "facilityCode", f"{DEMO_PREFIX}-")
    lane_ids = _ids_by_prefix(db.lanes, "laneCode", f"{DEMO_PREFIX}-")
    cycle_ids = _ids_by_prefix(db.planning_cycles, "cycleCode", f"{DEMO_PREFIX}-")
    trip_plan_ids = _ids_by_prefix(db.trip_plans, "tripPlanCode", f"{DEMO_PREFIX}-")
    trip_ids = _ids_by_prefix(db.trips, "tripCode", f"{DEMO_PREFIX}-")
    load_unit_ids = _ids_by_prefix(db.load_units, "loadUnitCode", f"{DEMO_PREFIX}-")
    shipment_ids = _ids_by_prefix(db.shipments, "shipmentNo", "AWB-DMR-") if "shipments" in db.list_collection_names() else []
    sort_plan_ids = _ids_by_prefix(db.sort_plans, "sortPlanCode", f"{DEMO_PREFIX}-")
    gate_ids = _ids_by_prefix(db.gates, "gateCode", "DMG-")
    chute_ids = _ids_by_prefix(db.chutes, "chuteCode", "DMC-")

    if load_unit_ids:
        db.load_unit_items.delete_many(
            {
                "$or": [
                    {"loadUnitId": {"$in": load_unit_ids}},
                    {"itemRefId": {"$in": load_unit_ids}},
                    {"itemRefId": {"$in": shipment_ids}},
                ]
            }
        )

    if trip_ids:
        db.trip_positions.delete_many({"tripId": {"$in": trip_ids}})
        db.trip_execution_checks.delete_many({"tripId": {"$in": trip_ids}})
        db.trip_reconciliations.delete_many({"tripId": {"$in": trip_ids}})
        db.unload_sessions.delete_many({"tripId": {"$in": trip_ids}})
        db.load_sessions.delete_many({"tripId": {"$in": trip_ids}})

    if gate_ids or trip_ids:
        gate_query = []
        if trip_ids:
            gate_query.append({"tripId": {"$in": trip_ids}})
        if gate_ids:
            gate_query.append({"gateId": {"$in": gate_ids}})
        if gate_query:
            db.gate_assignments.delete_many({"$or": gate_query})

    if sort_plan_ids or chute_ids:
        chute_query = []
        if sort_plan_ids:
            chute_query.append({"sortPlanId": {"$in": sort_plan_ids}})
        if chute_ids:
            chute_query.append({"chuteId": {"$in": chute_ids}})
        if chute_query:
            db.chute_assignments.delete_many({"$or": chute_query})

    he_query = []
    if trip_ids:
        he_query.append({"tripId": {"$in": trip_ids}})
    if load_unit_ids:
        he_query.append({"loadUnitId": {"$in": load_unit_ids}})
    if gate_ids:
        he_query.append({"gateId": {"$in": gate_ids}})
    if chute_ids:
        he_query.append({"chuteId": {"$in": chute_ids}})
    he_query.append({"eventCode": {"$regex": f"^{DEMO_PREFIX}-EVT-"}})
    db.handling_events.delete_many({"$or": he_query})

    ex_query = [{"caseCode": {"$regex": f"^{DEMO_PREFIX}-EX-"}}]
    if trip_ids:
        ex_query.append({"tripId": {"$in": trip_ids}})
    if fac_ids:
        ex_query.append({"facilityId": {"$in": fac_ids}})
    db.exception_cases.delete_many({"$or": ex_query})

    if shipment_ids:
        db.shipments.delete_many({"_id": {"$in": shipment_ids}})

    if load_unit_ids:
        db.load_units.delete_many({"_id": {"$in": load_unit_ids}})
    if trip_ids:
        db.trips.delete_many({"_id": {"$in": trip_ids}})
    if trip_plan_ids:
        db.trip_plans.delete_many({"_id": {"$in": trip_plan_ids}})
    if cycle_ids:
        db.planning_cycles.delete_many({"_id": {"$in": cycle_ids}})
    if lane_ids:
        db.lanes.delete_many({"_id": {"$in": lane_ids}})
    if sort_plan_ids:
        db.sort_plans.delete_many({"_id": {"$in": sort_plan_ids}})
    if chute_ids:
        db.chutes.delete_many({"_id": {"$in": chute_ids}})
    if gate_ids:
        db.gates.delete_many({"_id": {"$in": gate_ids}})
    if fac_ids:
        db.facilities.delete_many({"_id": {"$in": fac_ids}})


def _reset_all_relevant(db) -> None:
    # Full sandbox reset for the operational collections used by this demo seed.
    for name in [
        "load_unit_items",
        "trip_positions",
        "trip_execution_checks",
        "trip_reconciliations",
        "unload_sessions",
        "load_sessions",
        "gate_assignments",
        "chute_assignments",
        "handling_events",
        "exception_cases",
        "shipments",
        "load_units",
        "trips",
        "trip_plans",
        "planning_cycles",
        "lanes",
        "sort_plans",
        "chutes",
        "gates",
        "facilities",
    ]:
        if name in db.list_collection_names():
            db[name].delete_many({})


def _ids_by_prefix(collection, field: str, prefix: str) -> list[ObjectId]:
    return [doc["_id"] for doc in collection.find({field: {"$regex": f"^{prefix}"}}, {"_id": 1})]

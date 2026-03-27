"""Planning services for deterministic planner-assist Trip Proposal generation.

Capabilities in this stage:
- Known demand + optional forecast uplift.
- Compatibility-aware demand splitting (dedicated, segregation, ADR handling).
- Capacity-based proposal splitting.
- Best-effort vehicle suggestion and shortage signaling.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.enums import ServiceStrategy, TripPlanStatus
from app.common.utils import utcnow
from app.common.validators import ValidationError
from app.extensions import get_db
from app.planning import cycle_services as cycle_svc

_DEFAULT_TARGET_LOAD_FACTOR = 0.70
_DEFAULT_DURATION_MIN = 240

# Closed-loop feedback thresholds remain explicit and easy to tune.
_DEMAND_TOO_LOW_RATIO = 1.15
_DEMAND_TOO_HIGH_RATIO = 0.85
_DELAY_MINUTES_THRESHOLD = 60
_EXCEPTION_HEAVY_THRESHOLD = 2
_CALIBRATION_MIN_SAMPLE = 3
_CALIBRATION_STRONG_SIGNAL_RATIO = 0.60
_CALIBRATION_STEP_SMALL = 0.02
_CALIBRATION_STEP_STRONG = 0.03
_CALIBRATION_MAX_UPLIFT = 0.35

_DEFAULT_OPTIONS = {
    "executionType": "MANUAL",
    "includeForecastUplift": False,
    "upliftFactorOverride": None,
    "minParcelThreshold": 1,
    "generateWithoutResolvedLane": True,
    "autoSuggestVehicles": True,
    "splitDedicatedHandlingSeparately": True,
    "allowAdrMixingWarnings": False,
    "minCandidateVehicleCountWarningThreshold": 1,
}

_DAY_OF_WEEK_UPLIFT = {0: 0.10, 1: 0.08, 2: 0.07, 3: 0.08, 4: 0.14, 5: 0.05, 6: 0.04}

_LANE_TYPE_CAPACITY = {
    "LINEHAUL": {"parcelCapacity": 1800, "weightCapacityKg": 14000.0},
    "FEEDER": {"parcelCapacity": 650, "weightCapacityKg": 4500.0},
    "TRANSFER": {"parcelCapacity": 1000, "weightCapacityKg": 7500.0},
    "CROSS_DOCK": {"parcelCapacity": 1000, "weightCapacityKg": 7500.0},
    "DIRECT": {"parcelCapacity": 1200, "weightCapacityKg": 9000.0},
    "OVERFLOW": {"parcelCapacity": 800, "weightCapacityKg": 6000.0},
    "DEFAULT": {"parcelCapacity": 900, "weightCapacityKg": 7000.0},
}


def generate_trip_plan_proposals(cycle_id: str, raw_options: dict | None = None, user_id=None) -> dict:
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    options = _normalize_generation_options(raw_options or {})
    db = get_db()
    planning_date = _cycle_planning_date(cycle)

    od_groups, selection_summary = _load_shipments_grouped_by_od(db, planning_date)
    if not od_groups:
        raise ValidationError("No known shipment demand found for this Plan Run.")

    removable_ids, locked_existing_count = _select_generated_plans_for_regeneration(db, cycle)
    if removable_ids:
        db.trip_plans.delete_many({"_id": {"$in": removable_ids}})

    lane_map = _build_lane_map(db, cycle)
    vehicles_by_origin = _load_available_vehicles_by_origin(db)
    reserved_vehicle_ids: set[str] = set()

    now = utcnow()
    execution_type = str(options.get("executionType") or "MANUAL").strip().upper()
    run_id = f"{(cycle.get('cycleCode') or 'PLANRUN').strip().upper()}-{execution_type[:3]}-{now.strftime('%Y%m%d%H%M%S')}"

    created_docs = []
    warnings = list(selection_summary["warnings"])
    forecast_warnings = []

    unresolved_lane_count = 0
    split_demand_group_count = 0
    generated_demand_group_count = 0

    for od_key, od_data in sorted(od_groups.items(), key=lambda x: (x[1]["originFacilityCode"], x[1]["destinationFacilityCode"])):
        lane = lane_map.get(od_key)
        lane_resolved = lane is not None

        if not lane_resolved:
            unresolved_lane_count += 1
            if not options["generateWithoutResolvedLane"]:
                warnings.append(
                    f"Skipped {od_data['originFacilityCode']} -> {od_data['destinationFacilityCode']}: lane unresolved."
                )
                continue

        compatibility_fragments, compat_warnings = _build_compatibility_fragments(
            shipments=od_data["shipments"],
            options=options,
            origin_code=od_data["originFacilityCode"],
            destination_code=od_data["destinationFacilityCode"],
        )
        warnings.extend(compat_warnings)

        for fragment in compatibility_fragments:
            generated_demand_group_count += 1

            forecast = _estimate_forecast_for_fragment(
                db=db,
                planning_date=planning_date,
                od_data=od_data,
                fragment=fragment,
                options=options,
            )
            forecast_warnings.extend(forecast.get("warnings") or [])

            total_parcels = fragment["knownParcelCount"] + forecast["additionalParcelCount"]
            total_weight = fragment["knownWeightKg"] + forecast["additionalWeightKg"]

            if total_parcels < options["minParcelThreshold"]:
                warnings.append(
                    f"Skipped {od_data['originFacilityCode']} -> {od_data['destinationFacilityCode']}: "
                    f"estimated parcels {total_parcels} below threshold {options['minParcelThreshold']}."
                )
                continue

            capacity = _planning_capacity_for_lane(lane)
            estimated_trip_count = _estimate_trip_count(
                total_parcels=total_parcels,
                total_weight_kg=total_weight,
                parcel_capacity=capacity["parcelCapacity"],
                weight_capacity_kg=capacity["weightCapacityKg"],
            )

            if estimated_trip_count > 1:
                split_demand_group_count += 1

            group_code = _proposal_group_code(
                cycle_code=(cycle.get("cycleCode") or "PLANRUN"),
                origin_code=od_data["originFacilityCode"],
                destination_code=od_data["destinationFacilityCode"],
                compatibility_key=fragment["compatibilityKey"],
                run_id=run_id,
            )

            known_parcel_parts = _split_even_int(fragment["knownParcelCount"], estimated_trip_count)
            forecast_parcel_parts = _split_even_int(forecast["additionalParcelCount"], estimated_trip_count)
            known_weight_parts = _split_even_float(fragment["knownWeightKg"], estimated_trip_count, precision=2)
            forecast_weight_parts = _split_even_float(forecast["additionalWeightKg"], estimated_trip_count, precision=2)
            known_volume_parts = _split_even_float(fragment["knownVolumeM3"], estimated_trip_count, precision=3)

            for seq_idx in range(estimated_trip_count):
                proposal_sequence_no = seq_idx + 1
                seq_known_parcels = known_parcel_parts[seq_idx]
                seq_forecast_parcels = forecast_parcel_parts[seq_idx]
                seq_known_weight = known_weight_parts[seq_idx]
                seq_forecast_weight = forecast_weight_parts[seq_idx]
                seq_known_volume = known_volume_parts[seq_idx]

                planned_parcels = seq_known_parcels + seq_forecast_parcels
                planned_weight = seq_known_weight + seq_forecast_weight

                planning_warnings = list(fragment["planningWarnings"])
                if forecast["fallbackUsedFlag"]:
                    planning_warnings.append("Forecast fallback used (day-of-week uplift).")
                if not lane_resolved:
                    planning_warnings.append("Lane unresolved; planner must assign route before approval.")
                if estimated_trip_count > 1:
                    planning_warnings.append(
                        f"Demand split into {estimated_trip_count} proposals by planning capacity assumptions."
                    )

                required_vehicle_type = _required_vehicle_type_hint(lane, fragment)
                vehicle_suggestion = _suggest_vehicle_for_proposal(
                    origin_facility_id=od_data["originFacilityId"],
                    lane=lane,
                    fragment=fragment,
                    planned_weight_kg=planned_weight,
                    planned_parcel_count=planned_parcels,
                    available_by_origin=vehicles_by_origin,
                    reserved_vehicle_ids=reserved_vehicle_ids,
                    options=options,
                )
                if vehicle_suggestion["warning"]:
                    planning_warnings.append(vehicle_suggestion["warning"])

                generation_explanation = _build_generation_explanation(
                    od_data=od_data,
                    fragment=fragment,
                    forecast=forecast,
                    seq_no=proposal_sequence_no,
                    trip_count=estimated_trip_count,
                    capacity=capacity,
                    vehicle_suggestion=vehicle_suggestion,
                )

                proposal_code = _next_generated_code(db, (cycle.get("cycleCode") or "PLANRUN"))
                lane_id = lane.get("_id") if lane else None
                dep_at, arr_at = _compute_schedule(planning_date, lane, len(created_docs) + 1)

                generation_warning = planning_warnings[0] if planning_warnings else None

                created_docs.append(
                    {
                        "tripPlanCode": proposal_code,
                        "planningCycleId": cycle["_id"],
                        "laneId": lane_id,
                        "originFacilityId": od_data["originFacilityId"],
                        "destinationFacilityId": od_data["destinationFacilityId"],
                        "plannedDepartureAt": dep_at,
                        "plannedArrivalAt": arr_at,
                        "requiredArrivalWaveCode": None,
                        "vehicleTypeName": None,
                        "requiredVehicleType": required_vehicle_type,
                        "serviceStrategy": _determine_service_strategy(fragment),
                        "plannedWeightKg": round(planned_weight, 2),
                        "plannedVolumeM3": round(seq_known_volume, 3) if seq_known_volume > 0 else None,
                        "plannedLoadUnits": None,
                        "plannedParcelCount": int(planned_parcels),
                        "targetLoadFactor": _determine_target_load_factor(lane),
                        "status": TripPlanStatus.SYSTEM_PROPOSED.value,
                        "planningNotes": "System generated from known demand with compatibility and vehicle checks.",
                        "proposalSource": "GENERATED_FROM_KNOWN_DEMAND",
                        "laneResolvedFlag": lane_resolved,
                        "generationWarning": generation_warning,
                        "knownShipmentCount": int(fragment["knownShipmentCount"]),
                        "knownParcelCount": int(seq_known_parcels),
                        "forecastAdditionalParcelCount": int(seq_forecast_parcels),
                        "knownWeightKg": round(seq_known_weight, 2),
                        "forecastAdditionalWeightKg": round(seq_forecast_weight, 2),
                        "forecastIncludedFlag": bool(forecast["forecastIncludedFlag"]),
                        "demandEstimationMethod": forecast["demandEstimationMethod"],
                        "knownVolumeM3": round(seq_known_volume, 3),
                        "adrPresentFlag": bool(fragment["adrPresentFlag"]),
                        "dedicatedVehicleRequiredFlag": bool(fragment["dedicatedVehicleRequiredFlag"]),
                        "compatibilityStatus": fragment["compatibilityStatus"],
                        "compatibilityMessage": fragment["compatibilityMessage"],
                        "servicePriorityMix": dict(fragment["servicePriorityMix"]),
                        "proposalGroupCode": group_code,
                        "proposalSequenceNo": proposal_sequence_no,
                        "estimatedTripCountForDemandGroup": estimated_trip_count,
                        "generationRunId": run_id,
                        "generationExecutionType": execution_type,
                        "replanGeneratedFlag": bool(execution_type == "REPLAN"),
                        "plannerInterventionState": "REPLAN_GENERATED" if execution_type == "REPLAN" else "SYSTEM_GENERATED",
                        "generationNote": (
                            f"Generated from {fragment['knownShipmentCount']} known shipments for "
                            f"{od_data['originFacilityCode']} -> {od_data['destinationFacilityCode']}"
                        ),
                        "generationExplanation": generation_explanation,
                        "planningWarnings": planning_warnings,
                        "generationAssumptions": selection_summary["assumptions"],
                        "suggestedVehicleId": vehicle_suggestion["suggestedVehicleId"],
                        "suggestedVehicleCode": vehicle_suggestion["suggestedVehicleCode"],
                        "suggestedVehicleType": vehicle_suggestion["suggestedVehicleType"],
                        "matchingVehicleCount": vehicle_suggestion["matchingVehicleCount"],
                        "vehiclePlanningStatus": vehicle_suggestion["vehiclePlanningStatus"],
                        "suggestedVehicleReason": vehicle_suggestion["suggestedVehicleReason"],
                        "generationOptionsUsed": options,
                        "createdAt": now,
                        "updatedAt": now,
                    }
                )

    if created_docs:
        db.trip_plans.insert_many(created_docs)

    summary = {
        "runId": run_id,
        "executionType": execution_type,
        "generatedAt": now,
        "generationOptions": options,
        "createdProposalCount": len(created_docs),
        "removedProposalCount": len(removable_ids),
        "lockedExistingCount": locked_existing_count,
        "knownShipmentsConsidered": int(selection_summary["considered"]),
        "knownShipmentsIncluded": int(selection_summary["included"]),
        "knownShipmentsSkipped": int(selection_summary["skipped"]),
        "totalKnownParcelCount": int(sum(int(d.get("knownParcelCount") or 0) for d in created_docs)),
        "totalForecastAdditionalParcelCount": int(sum(int(d.get("forecastAdditionalParcelCount") or 0) for d in created_docs)),
        "splitDemandGroupCount": split_demand_group_count,
        "generatedDemandGroupCount": generated_demand_group_count,
        "unresolvedLaneCount": unresolved_lane_count,
        "vehicleSuggestedCount": sum(1 for d in created_docs if d.get("suggestedVehicleCode")),
        "vehicleShortageCount": sum(1 for d in created_docs if d.get("vehiclePlanningStatus") == "SHORTAGE"),
        "compatibilityWarningCount": sum(1 for d in created_docs if d.get("compatibilityStatus") == "WARNING"),
        "dedicatedRequiredCount": sum(1 for d in created_docs if d.get("dedicatedVehicleRequiredFlag")),
        "adrProposalCount": sum(1 for d in created_docs if bool(d.get("adrPresentFlag"))),
        "warnings": (warnings + forecast_warnings)[:16],
        "selectionRule": selection_summary["selectionRule"],
        "assumptions": selection_summary["assumptions"],
    }

    next_status = "UNDER_REVIEW" if execution_type == "REPLAN" else "GENERATED"
    db.planning_cycles.update_one(
        {"_id": cycle["_id"]},
        {
            "$set": {
                "lastProposalGeneration": summary,
                "lastExecutionType": execution_type,
                "status": next_status,
                "updatedAt": now,
            }
        },
    )

    log_audit(
        action="planning_cycle.trip_proposals_generated",
        entity_type="PlanningCycle",
        entity_id=str(cycle["_id"]),
        user_id=user_id,
        details={
            "runId": run_id,
            "executionType": execution_type,
            "createdProposalCount": summary["createdProposalCount"],
            "removedProposalCount": summary["removedProposalCount"],
            "lockedExistingCount": summary["lockedExistingCount"],
            "vehicleSuggestedCount": summary["vehicleSuggestedCount"],
            "vehicleShortageCount": summary["vehicleShortageCount"],
            "splitDemandGroupCount": summary["splitDemandGroupCount"],
            "generationOptions": options,
        },
    )

    return summary


def summarize_generation_for_cycle(cycle: dict | None) -> dict | None:
    if not cycle:
        return None
    summary = cycle.get("lastProposalGeneration")
    if not isinstance(summary, dict):
        return None

    return {
        "runId": summary.get("runId"),
        "executionType": summary.get("executionType") or "MANUAL",
        "generatedAt": summary.get("generatedAt"),
        "createdProposalCount": int(summary.get("createdProposalCount") or 0),
        "removedProposalCount": int(summary.get("removedProposalCount") or 0),
        "lockedExistingCount": int(summary.get("lockedExistingCount") or 0),
        "totalKnownParcelCount": int(summary.get("totalKnownParcelCount") or 0),
        "totalForecastAdditionalParcelCount": int(summary.get("totalForecastAdditionalParcelCount") or 0),
        "splitDemandGroupCount": int(summary.get("splitDemandGroupCount") or 0),
        "unresolvedLaneCount": int(summary.get("unresolvedLaneCount") or 0),
        "vehicleSuggestedCount": int(summary.get("vehicleSuggestedCount") or 0),
        "vehicleShortageCount": int(summary.get("vehicleShortageCount") or 0),
        "compatibilityWarningCount": int(summary.get("compatibilityWarningCount") or 0),
        "dedicatedRequiredCount": int(summary.get("dedicatedRequiredCount") or 0),
        "adrProposalCount": int(summary.get("adrProposalCount") or 0),
        "warnings": list(summary.get("warnings") or []),
        "selectionRule": summary.get("selectionRule") or "",
        "assumptions": summary.get("assumptions") or "",
        "generationOptions": summary.get("generationOptions") or {},
    }


def build_cycle_review_summary(trip_plans: list[dict]) -> dict:
    proposals = [
        p
        for p in trip_plans
        if str(p.get("proposalSource") or "").upper() == "GENERATED_FROM_KNOWN_DEMAND"
    ]
    split_groups = {
        str(p.get("proposalGroupCode"))
        for p in proposals
        if (p.get("estimatedTripCountForDemandGroup") or 1) > 1 and p.get("proposalGroupCode")
    }

    return {
        "generatedProposalCount": len(proposals),
        "knownShipmentCount": int(sum(int(p.get("knownShipmentCount") or 0) for p in proposals)),
        "totalKnownParcelCount": int(sum(int(p.get("knownParcelCount") or 0) for p in proposals)),
        "totalForecastAdditionalParcelCount": int(sum(int(p.get("forecastAdditionalParcelCount") or 0) for p in proposals)),
        "splitDemandGroupCount": len(split_groups),
        "unresolvedLaneCount": sum(1 for p in proposals if p.get("laneResolvedFlag") is False),
        "vehicleSuggestedCount": sum(1 for p in proposals if p.get("suggestedVehicleCode")),
        "vehicleShortageCount": sum(1 for p in proposals if p.get("vehiclePlanningStatus") == "SHORTAGE"),
        "compatibilityWarningCount": sum(1 for p in proposals if p.get("compatibilityStatus") == "WARNING"),
        "dedicatedRequiredCount": sum(1 for p in proposals if bool(p.get("dedicatedVehicleRequiredFlag"))),
        "adrProposalCount": sum(1 for p in proposals if bool(p.get("adrPresentFlag"))),
    }


def build_trip_plan_explanation(plan: dict | None) -> dict | None:
    if not plan or not plan.get("generationRunId"):
        return None

    return {
        "runId": plan.get("generationRunId"),
        "proposalSource": plan.get("proposalSource") or "MANUAL",
        "knownShipmentCount": int(plan.get("knownShipmentCount") or 0),
        "knownParcelCount": int(plan.get("knownParcelCount") or 0),
        "forecastAdditionalParcelCount": int(plan.get("forecastAdditionalParcelCount") or 0),
        "knownWeightKg": float(plan.get("knownWeightKg") or 0),
        "forecastAdditionalWeightKg": float(plan.get("forecastAdditionalWeightKg") or 0),
        "forecastIncludedFlag": bool(plan.get("forecastIncludedFlag")),
        "demandEstimationMethod": plan.get("demandEstimationMethod") or "KNOWN_ONLY",
        "proposalGroupCode": plan.get("proposalGroupCode") or "",
        "proposalSequenceNo": int(plan.get("proposalSequenceNo") or 1),
        "estimatedTripCountForDemandGroup": int(plan.get("estimatedTripCountForDemandGroup") or 1),
        "laneResolvedFlag": bool(plan.get("laneResolvedFlag")),
        "adrPresentFlag": bool(plan.get("adrPresentFlag")),
        "dedicatedVehicleRequiredFlag": bool(plan.get("dedicatedVehicleRequiredFlag")),
        "compatibilityStatus": plan.get("compatibilityStatus") or "ALLOWED",
        "compatibilityMessage": plan.get("compatibilityMessage") or "",
        "vehiclePlanningStatus": plan.get("vehiclePlanningStatus") or "UNKNOWN",
        "suggestedVehicleCode": plan.get("suggestedVehicleCode") or "",
        "suggestedVehicleType": plan.get("suggestedVehicleType") or "",
        "matchingVehicleCount": int(plan.get("matchingVehicleCount") or 0),
        "suggestedVehicleReason": plan.get("suggestedVehicleReason") or "",
        "generationWarning": plan.get("generationWarning") or "",
        "generationNote": plan.get("generationNote") or "",
        "generationExplanation": plan.get("generationExplanation") or "",
        "planningWarnings": list(plan.get("planningWarnings") or []),
    }


def build_cycle_feedback(cycle_id: str, raw_filters: dict | None = None, persist_snapshot: bool = True) -> dict:
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    db = get_db()
    _ensure_planning_feedback_indexes(db)

    filters = {
        "demandAccuracyStatus": str((raw_filters or {}).get("demandAccuracyStatus") or "").strip().upper(),
        "executionOutcomeStatus": str((raw_filters or {}).get("executionOutcomeStatus") or "").strip().upper(),
        "issueFlag": str((raw_filters or {}).get("issueFlag") or "").strip().lower(),
    }

    plans = list(db.trip_plans.find({"planningCycleId": cycle["_id"]}).sort("tripPlanCode", 1))
    plan_ids = [p.get("_id") for p in plans if p.get("_id")]

    trips = list(
        db.trips.find(
            {"tripPlanId": {"$in": plan_ids}},
            {
                "tripPlanId": 1,
                "tripCode": 1,
                "status": 1,
                "liveExecutionStatus": 1,
                "originFacilityId": 1,
                "destinationFacilityId": 1,
                "plannedDepartureAt": 1,
                "plannedArrivalAt": 1,
                "actualDepartureAt": 1,
                "actualArrivalAt": 1,
                "plannedParcelCount": 1,
                "actualParcelCount": 1,
                "plannedWeightKg": 1,
                "actualWeightKg": 1,
                "assignedVehicleCode": 1,
                "reservedVehicleCode": 1,
                "vehicleCommitmentState": 1,
                "opsHandoffStatus": 1,
                "laneId": 1,
            },
        )
    ) if plan_ids else []
    trips_by_plan = {t.get("tripPlanId"): t for t in trips if t.get("tripPlanId")}

    trip_ids = [t.get("_id") for t in trips if t.get("_id")]
    execution_check_by_trip = {
        item.get("tripId"): item
        for item in db.trip_execution_checks.find(
            {"tripId": {"$in": trip_ids}},
            {"tripId": 1, "readinessStatus": 1, "readinessReasons": 1, "manifestClosureStatus": 1, "loadCompletenessStatus": 1},
        )
    } if trip_ids else {}
    reconciliation_by_trip = {
        item.get("tripId"): item
        for item in db.trip_reconciliations.find(
            {"tripId": {"$in": trip_ids}},
            {
                "tripId": 1,
                "reconciliationStatus": 1,
                "discrepancyFlag": 1,
                "actualParcelCount": 1,
                "expectedParcelCount": 1,
                "actualLoadUnits": 1,
                "expectedLoadUnits": 1,
            },
        )
    } if trip_ids else {}

    exception_counts_by_trip = {}
    if trip_ids:
        pipeline = [
            {"$match": {"tripId": {"$in": trip_ids}}},
            {"$group": {"_id": "$tripId", "count": {"$sum": 1}}},
        ]
        for row in db.exception_cases.aggregate(pipeline):
            exception_counts_by_trip[row.get("_id")] = int(row.get("count") or 0)

    handling_counts_by_trip = {}
    handling_warning_by_trip = {}
    if trip_ids:
        pipeline = [
            {"$match": {"tripId": {"$in": trip_ids}}},
            {
                "$group": {
                    "_id": "$tripId",
                    "count": {"$sum": 1},
                    "warningCount": {
                        "$sum": {
                            "$cond": [
                                {"$or": [{"$eq": ["$resultStatus", "WARNING"]}, {"$eq": ["$resultStatus", "FAILED"]}]},
                                1,
                                0,
                            ]
                        }
                    },
                }
            },
        ]
        for row in db.handling_events.aggregate(pipeline):
            trip_oid = row.get("_id")
            handling_counts_by_trip[trip_oid] = int(row.get("count") or 0)
            handling_warning_by_trip[trip_oid] = int(row.get("warningCount") or 0)

    gate_assignment_by_trip = {
        item.get("tripId"): item
        for item in db.gate_assignments.find(
            {"tripId": {"$in": trip_ids}},
            {"tripId": 1, "status": 1, "gateId": 1, "assignmentType": 1},
        )
    } if trip_ids else {}

    facility_ids = set()
    lane_ids = set()
    for plan in plans:
        if plan.get("originFacilityId"):
            facility_ids.add(plan.get("originFacilityId"))
        if plan.get("destinationFacilityId"):
            facility_ids.add(plan.get("destinationFacilityId"))
        if plan.get("laneId"):
            lane_ids.add(plan.get("laneId"))
    facility_map = {
        f["_id"]: f
        for f in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
    } if facility_ids else {}
    lane_map = {
        lane["_id"]: lane
        for lane in db.lanes.find({"_id": {"$in": list(lane_ids)}}, {"laneCode": 1, "laneType": 1})
    } if lane_ids else {}

    rows = []
    snapshot_docs = []
    for plan in plans:
        trip = trips_by_plan.get(plan.get("_id"))
        row = _build_feedback_row(
            cycle=cycle,
            plan=plan,
            trip=trip,
            execution_check=(execution_check_by_trip.get(trip.get("_id")) if trip else None),
            reconciliation=(reconciliation_by_trip.get(trip.get("_id")) if trip else None),
            exception_count=(exception_counts_by_trip.get(trip.get("_id"), 0) if trip else 0),
            handling_count=(handling_counts_by_trip.get(trip.get("_id"), 0) if trip else 0),
            handling_warning_count=(handling_warning_by_trip.get(trip.get("_id"), 0) if trip else 0),
            gate_assignment=(gate_assignment_by_trip.get(trip.get("_id")) if trip else None),
            lane=lane_map.get(plan.get("laneId")),
            origin_facility=facility_map.get(plan.get("originFacilityId")),
            destination_facility=facility_map.get(plan.get("destinationFacilityId")),
        )
        rows.append(row)
        if row.get("tripId"):
            snapshot_docs.append(_build_feedback_snapshot_doc(cycle, row))

    filtered_rows = rows
    if filters["demandAccuracyStatus"]:
        filtered_rows = [
            row for row in filtered_rows
            if str(row.get("demandAccuracyStatus") or "") == filters["demandAccuracyStatus"]
        ]
    if filters["executionOutcomeStatus"]:
        filtered_rows = [
            row for row in filtered_rows
            if str(row.get("executionOutcomeStatus") or "") == filters["executionOutcomeStatus"]
        ]
    if filters["issueFlag"] == "with_issues":
        filtered_rows = [row for row in filtered_rows if bool(row.get("mainIssues"))]
    elif filters["issueFlag"] == "without_issues":
        filtered_rows = [row for row in filtered_rows if not bool(row.get("mainIssues"))]

    summary = _build_feedback_summary(rows)
    lane_summary = _build_lane_feedback_summary(rows)
    facility_summary = _build_facility_feedback_summary(rows)
    recommendations = _build_planner_recommendations(lane_summary, facility_summary)

    if persist_snapshot and snapshot_docs:
        _upsert_planning_feedback_snapshots(db, snapshot_docs)

    return {
        "cycle": cycle,
        "summary": summary,
        "rows": filtered_rows,
        "rowCount": len(filtered_rows),
        "filters": filters,
        "laneSummary": lane_summary,
        "facilitySummary": facility_summary,
        "recommendations": recommendations,
        "demandStatusValues": ["TOO_LOW", "CLOSE", "TOO_HIGH", "INSUFFICIENT_DATA"],
        "outcomeStatusValues": [
            "NORMAL",
            "DELAYED",
            "SHORTAGE_ISSUE",
            "READINESS_ISSUE",
            "RECONCILIATION_ISSUE",
            "EXCEPTION_HEAVY",
            "INSUFFICIENT_DATA",
        ],
    }


def build_trip_feedback_for_plan(plan: dict, trip: dict | None) -> dict:
    if not plan:
        return {}

    db = get_db()
    _ensure_planning_feedback_indexes(db)
    execution_check = None
    reconciliation = None
    exception_count = 0
    handling_count = 0
    handling_warning_count = 0
    gate_assignment = None
    lane = None
    origin_facility = None
    destination_facility = None

    if plan.get("laneId"):
        lane = db.lanes.find_one({"_id": plan.get("laneId")}, {"laneCode": 1, "laneType": 1})
    if plan.get("originFacilityId"):
        origin_facility = db.facilities.find_one({"_id": plan.get("originFacilityId")}, {"facilityCode": 1, "name": 1})
    if plan.get("destinationFacilityId"):
        destination_facility = db.facilities.find_one({"_id": plan.get("destinationFacilityId")}, {"facilityCode": 1, "name": 1})

    if trip and trip.get("_id"):
        execution_check = db.trip_execution_checks.find_one(
            {"tripId": trip.get("_id")},
            {"tripId": 1, "readinessStatus": 1, "readinessReasons": 1, "manifestClosureStatus": 1, "loadCompletenessStatus": 1},
        )
        reconciliation = db.trip_reconciliations.find_one(
            {"tripId": trip.get("_id")},
            {
                "tripId": 1,
                "reconciliationStatus": 1,
                "discrepancyFlag": 1,
                "actualParcelCount": 1,
                "expectedParcelCount": 1,
                "actualLoadUnits": 1,
                "expectedLoadUnits": 1,
            },
        )
        exception_count = db.exception_cases.count_documents({"tripId": trip.get("_id")})
        gate_assignment = db.gate_assignments.find_one(
            {"tripId": trip.get("_id")},
            {"tripId": 1, "status": 1, "gateId": 1, "assignmentType": 1},
        )
        handling_agg = list(
            db.handling_events.aggregate(
                [
                    {"$match": {"tripId": trip.get("_id")}},
                    {
                        "$group": {
                            "_id": "$tripId",
                            "count": {"$sum": 1},
                            "warningCount": {
                                "$sum": {
                                    "$cond": [
                                        {"$or": [{"$eq": ["$resultStatus", "WARNING"]}, {"$eq": ["$resultStatus", "FAILED"]}]},
                                        1,
                                        0,
                                    ]
                                }
                            },
                        }
                    },
                ]
            )
        )
        if handling_agg:
            handling_count = int(handling_agg[0].get("count") or 0)
            handling_warning_count = int(handling_agg[0].get("warningCount") or 0)

    cycle_stub = {"_id": plan.get("planningCycleId")}
    row = _build_feedback_row(
        cycle=cycle_stub,
        plan=plan,
        trip=trip,
        execution_check=execution_check,
        reconciliation=reconciliation,
        exception_count=exception_count,
        handling_count=handling_count,
        handling_warning_count=handling_warning_count,
        gate_assignment=gate_assignment,
        lane=lane,
        origin_facility=origin_facility,
        destination_facility=destination_facility,
    )

    if row.get("tripId"):
        _upsert_planning_feedback_snapshots(db, [_build_feedback_snapshot_doc(cycle_stub, row)])
    return row


def list_forecast_calibration_profiles(refresh: bool = True) -> list[dict]:
    db = get_db()
    _ensure_planning_feedback_indexes(db)
    if refresh:
        refresh_forecast_calibration_profiles()

    profiles = list(db.forecast_calibration_profiles.find({}).sort([("sampleRunCount", -1), ("updatedAt", -1)]))
    _attach_calibration_profile_refs(profiles)
    return profiles


def refresh_forecast_calibration_profiles() -> dict:
    db = get_db()
    _ensure_planning_feedback_indexes(db)

    snapshots = list(
        db.planning_feedback_snapshots.find(
            {
                "feedbackStatus": "COMPLETE",
                "originFacilityId": {"$ne": None},
                "destinationFacilityId": {"$ne": None},
                "dayOfWeek": {"$gte": 0, "$lte": 6},
                "demandAccuracyStatus": {"$in": ["TOO_LOW", "TOO_HIGH", "CLOSE"]},
            },
            {
                "originFacilityId": 1,
                "destinationFacilityId": 1,
                "dayOfWeek": 1,
                "demandAccuracyStatus": 1,
                "planRunId": 1,
                "updatedAt": 1,
            },
        )
    )

    grouped = {}
    for snapshot in snapshots:
        key = (
            snapshot.get("originFacilityId"),
            snapshot.get("destinationFacilityId"),
            int(snapshot.get("dayOfWeek")),
        )
        bucket = grouped.setdefault(key, {"TOO_LOW": 0, "TOO_HIGH": 0, "CLOSE": 0, "runIds": set(), "latestAt": None})
        status = str(snapshot.get("demandAccuracyStatus") or "")
        if status in bucket:
            bucket[status] += 1
        if snapshot.get("planRunId"):
            bucket["runIds"].add(str(snapshot.get("planRunId")))
        updated_at = snapshot.get("updatedAt")
        if bucket["latestAt"] is None or (updated_at and updated_at > bucket["latestAt"]):
            bucket["latestAt"] = updated_at

    upserts = 0
    for key, bucket in grouped.items():
        origin_id, destination_id, day_of_week = key
        sample_count = int(bucket["TOO_LOW"] + bucket["TOO_HIGH"] + bucket["CLOSE"])
        trend = _derive_accuracy_trend(bucket["TOO_LOW"], bucket["TOO_HIGH"], bucket["CLOSE"], sample_count)
        current_uplift = _get_current_uplift_factor(db, origin_id, destination_id, day_of_week)
        suggested_uplift = _derive_suggested_uplift(current_uplift, trend, sample_count)

        now = utcnow()
        existing = db.forecast_calibration_profiles.find_one(
            {
                "originFacilityId": origin_id,
                "destinationFacilityId": destination_id,
                "dayOfWeek": day_of_week,
            },
            {"_id": 1, "reviewDecision": 1, "lastReviewedAt": 1, "createdAt": 1},
        )
        doc = {
            "originFacilityId": origin_id,
            "destinationFacilityId": destination_id,
            "dayOfWeek": day_of_week,
            "currentUpliftFactor": current_uplift,
            "suggestedUpliftFactor": suggested_uplift,
            "accuracyTrend": trend,
            "sampleRunCount": len(bucket["runIds"]),
            "sampleFeedbackCount": sample_count,
            "tooLowCount": int(bucket["TOO_LOW"]),
            "tooHighCount": int(bucket["TOO_HIGH"]),
            "closeCount": int(bucket["CLOSE"]),
            "lastObservedAt": bucket["latestAt"],
            "isActive": True,
            "updatedAt": now,
        }
        if existing:
            doc["reviewDecision"] = existing.get("reviewDecision") or "PENDING"
            doc["lastReviewedAt"] = existing.get("lastReviewedAt")
            db.forecast_calibration_profiles.update_one({"_id": existing["_id"]}, {"$set": doc})
        else:
            doc["reviewDecision"] = "PENDING"
            doc["lastReviewedAt"] = None
            doc["createdAt"] = now
            db.forecast_calibration_profiles.insert_one(doc)
        upserts += 1

    return {"profileCount": upserts}


def review_forecast_calibration_profile(profile_id: str, decision: str, user_id=None) -> None:
    db = get_db()
    _ensure_planning_feedback_indexes(db)
    try:
        profile_oid = ObjectId(profile_id)
    except (InvalidId, TypeError):
        raise ValidationError("Invalid calibration profile id.")

    profile = db.forecast_calibration_profiles.find_one({"_id": profile_oid})
    if profile is None:
        raise ValidationError("Calibration profile not found.")

    normalized_decision = str(decision or "").strip().upper()
    if normalized_decision not in {"ACCEPT", "IGNORE", "KEEP_CURRENT"}:
        raise ValidationError("Invalid calibration decision.")

    now = utcnow()
    review_value = {
        "ACCEPT": "ACCEPTED",
        "IGNORE": "IGNORED",
        "KEEP_CURRENT": "KEPT_CURRENT",
    }[normalized_decision]

    if normalized_decision == "ACCEPT":
        suggested_uplift = float(profile.get("suggestedUpliftFactor") or 0.0)
        db.demand_forecast_profiles.update_one(
            {
                "originFacilityId": profile.get("originFacilityId"),
                "destinationFacilityId": profile.get("destinationFacilityId"),
                "dayOfWeek": int(profile.get("dayOfWeek") or 0),
            },
            {
                "$set": {
                    "upliftFactor": suggested_uplift,
                    "isActive": True,
                    "updatedAt": now,
                },
                "$setOnInsert": {
                    "originFacilityId": profile.get("originFacilityId"),
                    "destinationFacilityId": profile.get("destinationFacilityId"),
                    "dayOfWeek": int(profile.get("dayOfWeek") or 0),
                    "avgParcelCount": None,
                    "avgWeightKg": None,
                    "createdAt": now,
                },
            },
            upsert=True,
        )
        db.forecast_calibration_profiles.update_one(
            {"_id": profile_oid},
            {
                "$set": {
                    "currentUpliftFactor": suggested_uplift,
                    "reviewDecision": review_value,
                    "lastReviewedAt": now,
                    "updatedAt": now,
                }
            },
        )
    else:
        db.forecast_calibration_profiles.update_one(
            {"_id": profile_oid},
            {"$set": {"reviewDecision": review_value, "lastReviewedAt": now, "updatedAt": now}},
        )

    log_audit(
        action="forecast_calibration.reviewed",
        entity_type="ForecastCalibrationProfile",
        entity_id=profile_id,
        user_id=user_id,
        details={
            "decision": review_value,
            "originFacilityId": str(profile.get("originFacilityId") or ""),
            "destinationFacilityId": str(profile.get("destinationFacilityId") or ""),
            "dayOfWeek": int(profile.get("dayOfWeek") or 0),
            "currentUpliftFactor": profile.get("currentUpliftFactor"),
            "suggestedUpliftFactor": profile.get("suggestedUpliftFactor"),
        },
    )


def get_cycle_calibration_context(cycle_id: str) -> dict:
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    db = get_db()
    _ensure_planning_feedback_indexes(db)
    refresh_forecast_calibration_profiles()

    day_of_week = _cycle_planning_date(cycle).weekday()
    plans = list(db.trip_plans.find({"planningCycleId": cycle["_id"]}, {"originFacilityId": 1, "destinationFacilityId": 1, "laneId": 1}))
    od_keys = {
        (plan.get("originFacilityId"), plan.get("destinationFacilityId"))
        for plan in plans
        if plan.get("originFacilityId") and plan.get("destinationFacilityId")
    }

    suggestions = []
    for origin_id, destination_id in od_keys:
        profile = db.forecast_calibration_profiles.find_one(
            {
                "originFacilityId": origin_id,
                "destinationFacilityId": destination_id,
                "dayOfWeek": day_of_week,
            }
        )
        if profile and profile.get("accuracyTrend") in {"UNDERESTIMATED", "OVERESTIMATED"} and int(profile.get("sampleRunCount") or 0) >= _CALIBRATION_MIN_SAMPLE:
            suggestions.append(profile)

    _attach_calibration_profile_refs(suggestions)
    lane_suggestions = build_lane_parameter_suggestions(cycle_id)
    return {
        "dayOfWeek": day_of_week,
        "calibrationSuggestions": suggestions[:8],
        "laneSuggestions": lane_suggestions[:8],
    }


def get_lane_feedback_hints(lane_id: str) -> dict:
    db = get_db()
    _ensure_planning_feedback_indexes(db)

    try:
        lane_oid = ObjectId(lane_id)
    except (InvalidId, TypeError):
        return {"messages": [], "summary": {}}

    snapshots = list(
        db.planning_feedback_snapshots.find(
            {"laneId": lane_oid, "feedbackStatus": "COMPLETE"},
            {
                "demandAccuracyStatus": 1,
                "executionOutcomeStatus": 1,
                "mainIssues": 1,
            },
        )
    )
    if not snapshots:
        return {"messages": [], "summary": {}}

    too_low = sum(1 for s in snapshots if s.get("demandAccuracyStatus") == "TOO_LOW")
    too_high = sum(1 for s in snapshots if s.get("demandAccuracyStatus") == "TOO_HIGH")
    shortage = sum(1 for s in snapshots if s.get("executionOutcomeStatus") == "SHORTAGE_ISSUE")
    delay = sum(1 for s in snapshots if s.get("executionOutcomeStatus") == "DELAYED")
    discrepancy = sum(1 for s in snapshots if s.get("executionOutcomeStatus") == "RECONCILIATION_ISSUE")

    messages = []
    if too_low >= 2:
        messages.append(f"Demand repeatedly underestimated on this lane ({too_low} occurrences).")
    if too_high >= 2:
        messages.append(f"Demand repeatedly overestimated on this lane ({too_high} occurrences).")
    if shortage >= 2:
        messages.append(f"Vehicle shortage recurs on this lane ({shortage} converted trips).")
    if delay >= 2:
        messages.append(f"Execution delay recurs on this lane ({delay} trips).")
    if discrepancy >= 2:
        messages.append(f"Reconciliation discrepancies recur on this lane ({discrepancy} trips).")

    return {
        "messages": messages,
        "summary": {
            "samples": len(snapshots),
            "tooLow": too_low,
            "tooHigh": too_high,
            "shortage": shortage,
            "delay": delay,
            "discrepancy": discrepancy,
        },
    }


def build_lane_parameter_suggestions(cycle_id: str) -> list[dict]:
    feedback = build_cycle_feedback(cycle_id, raw_filters={}, persist_snapshot=False)
    lane_summary = feedback.get("laneSummary") or []
    rows = feedback.get("rows") or []

    row_groups = {}
    for row in rows:
        code = row.get("laneCode") or "UNRESOLVED"
        row_groups.setdefault(code, []).append(row)

    suggestions = []
    for lane in lane_summary:
        lane_code = lane.get("laneCode")
        lane_rows = row_groups.get(lane_code, [])
        messages = []
        if lane.get("tooLowCount", 0) >= 2:
            messages.append("Increase lane uplift assumption conservatively for next run.")
        if lane.get("tooHighCount", 0) >= 2:
            messages.append("Reduce lane uplift assumption conservatively to avoid over-planning.")
        if lane.get("shortageCount", 0) >= 2:
            messages.append("Treat lane as shortage-prone and reserve feeder/linehaul capacity earlier.")
        if lane.get("delayCount", 0) >= 2:
            messages.append("Reduce default target load factor to improve dispatch punctuality.")
        if lane.get("reconciliationCount", 0) >= 2:
            messages.append("Increase reconciliation attention and pre-dispatch load quality checks.")

        premium_mix_count = 0
        dedicated_count = 0
        for row in lane_rows:
            if row.get("serviceStrategy") == ServiceStrategy.MIXED.value and row.get("executionOutcomeStatus") in {"EXCEPTION_HEAVY", "DELAYED", "SHORTAGE_ISSUE"}:
                premium_mix_count += 1
            if row.get("dedicatedVehicleRequiredFlag"):
                dedicated_count += 1
        if premium_mix_count >= 2:
            messages.append("Split premium demand earlier on this lane to reduce mixed-flow pressure.")
        if dedicated_count >= 2 and lane.get("shortageCount", 0) >= 1:
            messages.append("Dedicated-handling demand often needs explicit vehicle pre-commitment.")

        if messages:
            suggestions.append(
                {
                    "laneCode": lane_code,
                    "proposalCount": lane.get("proposalCount", 0),
                    "shortageCount": lane.get("shortageCount", 0),
                    "tooLowCount": lane.get("tooLowCount", 0),
                    "tooHighCount": lane.get("tooHighCount", 0),
                    "messages": messages,
                }
            )

    return suggestions


def run_cycle_scenario(cycle_id: str, raw_input: dict, user_id=None, persist: bool = True) -> dict:
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        raise ValidationError("Plan Run not found.")

    db = get_db()
    _ensure_planning_feedback_indexes(db)

    scenario = _normalize_scenario_input(raw_input or {})
    plans = list(db.trip_plans.find({"planningCycleId": cycle["_id"]}))
    if not plans:
        raise ValidationError("No trip proposals exist for this Plan Run.")

    total_simulated_proposals = 0
    simulated_shortage_count = 0
    simulated_compatibility_warning_count = 0
    simulated_dedicated_count = 0
    base_total = len(plans)

    for plan in plans:
        sim = _simulate_trip_plan_under_scenario(plan, scenario)
        total_simulated_proposals += sim["proposalCount"]
        simulated_shortage_count += 1 if sim["shortageFlag"] else 0
        simulated_compatibility_warning_count += sim["compatibilityWarningCount"]
        simulated_dedicated_count += 1 if sim["dedicatedFlag"] else 0

    base_shortage = sum(1 for p in plans if str(p.get("vehiclePlanningStatus") or "") == "SHORTAGE")
    base_compat_warnings = sum(1 for p in plans if str(p.get("compatibilityStatus") or "") == "WARNING")
    base_dedicated = sum(1 for p in plans if bool(p.get("dedicatedVehicleRequiredFlag")))

    summary = {
        "baseProposalCount": base_total,
        "simulatedProposalCount": total_simulated_proposals,
        "proposalDelta": int(total_simulated_proposals - base_total),
        "baseShortageCount": base_shortage,
        "simulatedShortageCount": simulated_shortage_count,
        "shortageDelta": int(simulated_shortage_count - base_shortage),
        "baseCompatibilityWarningCount": base_compat_warnings,
        "simulatedCompatibilityWarningCount": simulated_compatibility_warning_count,
        "compatibilityWarningDelta": int(simulated_compatibility_warning_count - base_compat_warnings),
        "baseDedicatedCount": base_dedicated,
        "simulatedDedicatedCount": simulated_dedicated_count,
        "dedicatedDelta": int(simulated_dedicated_count - base_dedicated),
    }

    result = {
        "cycle": cycle,
        "scenario": scenario,
        "summary": summary,
    }

    if persist:
        scenario_doc = {
            "scenarioCode": _next_scenario_code(db),
            "name": scenario.get("name") or "Planning Scenario",
            "description": scenario.get("description"),
            "planRunId": cycle["_id"],
            "scenarioType": scenario.get("scenarioType"),
            "parameterOverrides": scenario,
            "resultSummary": summary,
            "createdBy": user_id,
            "createdAt": utcnow(),
            "updatedAt": utcnow(),
        }
        insert_result = db.planning_scenarios.insert_one(scenario_doc)
        result["scenarioId"] = str(insert_result.inserted_id)
        result["scenarioCode"] = scenario_doc["scenarioCode"]

        log_audit(
            action="planning_scenario.run",
            entity_type="PlanningScenario",
            entity_id=str(insert_result.inserted_id),
            user_id=user_id,
            details={
                "scenarioCode": scenario_doc["scenarioCode"],
                "planRunId": str(cycle.get("_id") or ""),
                "scenarioType": scenario_doc["scenarioType"],
                "summary": summary,
            },
        )

    return result


def list_cycle_scenarios(cycle_id: str, limit: int = 12) -> list[dict]:
    cycle = cycle_svc.get_cycle(cycle_id)
    if cycle is None:
        return []
    db = get_db()
    _ensure_planning_feedback_indexes(db)
    scenarios = list(
        db.planning_scenarios.find({"planRunId": cycle["_id"]}).sort("createdAt", -1).limit(max(1, int(limit)))
    )
    return scenarios


def _simulate_trip_plan_under_scenario(plan: dict, scenario: dict) -> dict:
    known_parcels = _to_int_or_none(plan.get("knownParcelCount"))
    forecast_parcels = _to_int_or_none(plan.get("forecastAdditionalParcelCount"))
    planned_parcels = _to_int_or_none(plan.get("plannedParcelCount")) or 0
    if known_parcels is None:
        known_parcels = max(0, planned_parcels - (forecast_parcels or 0))
    if forecast_parcels is None:
        forecast_parcels = max(0, planned_parcels - known_parcels)

    include_uplift = bool(scenario.get("includeForecastUplift"))
    uplift_override = scenario.get("upliftFactorOverride")

    if not include_uplift:
        simulated_forecast = 0
    elif uplift_override is not None:
        simulated_forecast = int(round(known_parcels * float(uplift_override)))
    else:
        simulated_forecast = forecast_parcels

    simulated_total_parcels = int(max(0, known_parcels + simulated_forecast))
    base_trip_count = max(1, int(plan.get("estimatedTripCountForDemandGroup") or 1))
    base_capacity = max(1, int(round((planned_parcels or simulated_total_parcels or 1) / base_trip_count)))

    capacity_factor = float(scenario.get("capacityFactor") or 1.0)
    effective_capacity = max(1, int(round(base_capacity * capacity_factor)))
    proposal_count = max(1, int(math.ceil(float(max(1, simulated_total_parcels)) / float(effective_capacity))))

    premium_split = bool(scenario.get("splitPremiumSeparately"))
    if premium_split and str(plan.get("serviceStrategy") or "") == ServiceStrategy.MIXED.value:
        proposal_count += 1

    adr_strict = bool(scenario.get("adrStrictMode"))
    compatibility_warning_count = 1 if str(plan.get("compatibilityStatus") or "") == "WARNING" else 0
    if adr_strict and bool(plan.get("adrPresentFlag")):
        compatibility_warning_count += 1

    vehicle_reduction = float(scenario.get("vehicleAvailabilityReductionPct") or 0.0)
    base_candidates = _to_int_or_none(plan.get("matchingVehicleCount"))
    if base_candidates is None:
        base_candidates = 0 if str(plan.get("vehiclePlanningStatus") or "") == "SHORTAGE" else 1
    effective_candidates = int(max(0, math.floor(base_candidates * (1.0 - vehicle_reduction / 100.0))))
    shortage_flag = effective_candidates < proposal_count or str(plan.get("vehiclePlanningStatus") or "") == "SHORTAGE"

    return {
        "proposalCount": proposal_count,
        "shortageFlag": bool(shortage_flag),
        "compatibilityWarningCount": int(max(0, compatibility_warning_count)),
        "dedicatedFlag": bool(plan.get("dedicatedVehicleRequiredFlag")),
    }


def _normalize_scenario_input(raw: dict) -> dict:
    scenario_type = str(raw.get("scenarioType") or "FORECAST_OVERRIDE").strip().upper()
    valid_types = {
        "FORECAST_OVERRIDE",
        "VEHICLE_SHORTAGE",
        "PREMIUM_SPLIT",
        "ADR_STRICT",
        "CAPACITY_TIGHTENED",
        "CAPACITY_RELAXED",
    }
    if scenario_type not in valid_types:
        raise ValidationError("Invalid scenarioType.")

    include_forecast = _to_bool(raw.get("includeForecastUplift"), default=True)
    split_premium = _to_bool(raw.get("splitPremiumSeparately"), default=False)
    adr_strict = _to_bool(raw.get("adrStrictMode"), default=False)
    uplift_override = _parse_optional_float(raw.get("upliftFactorOverride"))
    vehicle_reduction_pct = _parse_optional_float(raw.get("vehicleAvailabilityReductionPct")) or 0.0
    capacity_factor = _parse_optional_float(raw.get("capacityFactor"))

    if scenario_type == "VEHICLE_SHORTAGE" and vehicle_reduction_pct == 0:
        vehicle_reduction_pct = 20.0
    if scenario_type == "PREMIUM_SPLIT":
        split_premium = True
    if scenario_type == "ADR_STRICT":
        adr_strict = True
    if scenario_type == "CAPACITY_TIGHTENED" and capacity_factor is None:
        capacity_factor = 0.9
    if scenario_type == "CAPACITY_RELAXED" and capacity_factor is None:
        capacity_factor = 1.1

    if uplift_override is not None and uplift_override < 0:
        raise ValidationError("upliftFactorOverride cannot be negative.")
    if not (0.0 <= float(vehicle_reduction_pct) <= 90.0):
        raise ValidationError("vehicleAvailabilityReductionPct must be between 0 and 90.")
    if capacity_factor is not None and not (0.6 <= float(capacity_factor) <= 1.5):
        raise ValidationError("capacityFactor must be between 0.6 and 1.5.")

    return {
        "scenarioType": scenario_type,
        "name": (raw.get("name") or "").strip() or scenario_type.replace("_", " ").title(),
        "description": (raw.get("description") or "").strip() or None,
        "includeForecastUplift": include_forecast,
        "upliftFactorOverride": uplift_override,
        "splitPremiumSeparately": split_premium,
        "adrStrictMode": adr_strict,
        "vehicleAvailabilityReductionPct": vehicle_reduction_pct,
        "capacityFactor": capacity_factor,
    }


def _derive_accuracy_trend(too_low: int, too_high: int, close: int, sample_count: int) -> str:
    if sample_count < _CALIBRATION_MIN_SAMPLE:
        return "INSUFFICIENT_DATA"
    low_ratio = float(too_low) / float(max(1, sample_count))
    high_ratio = float(too_high) / float(max(1, sample_count))
    close_ratio = float(close) / float(max(1, sample_count))
    if low_ratio >= _CALIBRATION_STRONG_SIGNAL_RATIO and too_low >= (too_high + 1):
        return "UNDERESTIMATED"
    if high_ratio >= _CALIBRATION_STRONG_SIGNAL_RATIO and too_high >= (too_low + 1):
        return "OVERESTIMATED"
    if close_ratio >= _CALIBRATION_STRONG_SIGNAL_RATIO:
        return "STABLE"
    return "MIXED"


def _derive_suggested_uplift(current_uplift: float, trend: str, sample_count: int) -> float:
    if trend not in {"UNDERESTIMATED", "OVERESTIMATED"}:
        return float(round(current_uplift, 3))
    step = _CALIBRATION_STEP_STRONG if sample_count >= 6 else _CALIBRATION_STEP_SMALL
    if trend == "UNDERESTIMATED":
        return float(round(min(_CALIBRATION_MAX_UPLIFT, current_uplift + step), 3))
    return float(round(max(0.0, current_uplift - step), 3))


def _get_current_uplift_factor(db, origin_id, destination_id, day_of_week: int) -> float:
    profile = db.demand_forecast_profiles.find_one(
        {
            "originFacilityId": origin_id,
            "destinationFacilityId": destination_id,
            "dayOfWeek": int(day_of_week),
            "isActive": True,
        },
        {"upliftFactor": 1},
    )
    if profile and profile.get("upliftFactor") is not None:
        return float(profile.get("upliftFactor"))
    return float(_DAY_OF_WEEK_UPLIFT.get(int(day_of_week), 0.08))


def _attach_calibration_profile_refs(profiles: list[dict]) -> None:
    if not profiles:
        return
    db = get_db()
    fac_ids = set()
    for profile in profiles:
        if profile.get("originFacilityId"):
            fac_ids.add(profile.get("originFacilityId"))
        if profile.get("destinationFacilityId"):
            fac_ids.add(profile.get("destinationFacilityId"))
    facility_map = {
        facility["_id"]: facility
        for facility in db.facilities.find({"_id": {"$in": list(fac_ids)}}, {"facilityCode": 1, "name": 1})
    } if fac_ids else {}
    for profile in profiles:
        profile["_originFacility"] = facility_map.get(profile.get("originFacilityId"))
        profile["_destinationFacility"] = facility_map.get(profile.get("destinationFacilityId"))


def _next_scenario_code(db) -> str:
    prefix = "SCN"
    seq = 1
    while True:
        code = f"{prefix}-{seq:04d}"
        if db.planning_scenarios.find_one({"scenarioCode": code}, {"_id": 1}) is None:
            return code
        seq += 1


def _parse_optional_float(raw) -> float | None:
    if raw in (None, ""):
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _build_feedback_row(
    cycle: dict,
    plan: dict,
    trip: dict | None,
    execution_check: dict | None,
    reconciliation: dict | None,
    exception_count: int,
    handling_count: int,
    handling_warning_count: int,
    gate_assignment: dict | None,
    lane: dict | None,
    origin_facility: dict | None,
    destination_facility: dict | None,
) -> dict:
    estimated_parcels = _estimated_parcels_from_plan(plan)
    estimated_weight = _estimated_weight_from_plan(plan)
    actual_parcels = _actual_parcels_from_sources(trip, reconciliation)
    actual_weight = _to_float_or_none((trip or {}).get("actualWeightKg"))

    demand_status, demand_message = _derive_demand_accuracy(
        estimated_parcels=estimated_parcels,
        actual_parcels=actual_parcels,
        estimated_weight=estimated_weight,
        actual_weight=actual_weight,
    )

    outcome_status, main_issues = _derive_execution_outcome(
        plan=plan,
        trip=trip,
        execution_check=execution_check,
        reconciliation=reconciliation,
        exception_count=exception_count,
        handling_warning_count=handling_warning_count,
        gate_assignment=gate_assignment,
    )

    warnings = list(plan.get("planningWarnings") or [])
    if plan.get("generationWarning"):
        warnings.append(str(plan.get("generationWarning")))
    if plan.get("compatibilityStatus") in {"WARNING", "BLOCKED"} and plan.get("compatibilityMessage"):
        warnings.append(str(plan.get("compatibilityMessage")))

    proposed_departure = _to_datetime(plan.get("plannedDepartureAt"))
    proposed_arrival = _to_datetime(plan.get("plannedArrivalAt"))
    actual_departure = _to_datetime((trip or {}).get("actualDepartureAt"))
    actual_arrival = _to_datetime((trip or {}).get("actualArrivalAt"))

    delay_departure_min = _diff_minutes(actual_departure, proposed_departure)
    delay_arrival_min = _diff_minutes(actual_arrival, proposed_arrival)

    gate_issue = False
    if trip:
        gate_issue = gate_assignment is None or str((gate_assignment or {}).get("status") or "") == "CANCELLED"

    row = {
        "planRunId": str(cycle.get("_id") or ""),
        "tripProposalId": str(plan.get("_id") or ""),
        "tripId": str((trip or {}).get("_id") or "") or None,
        "originFacilityId": str(plan.get("originFacilityId") or "") or None,
        "destinationFacilityId": str(plan.get("destinationFacilityId") or "") or None,
        "laneId": str(plan.get("laneId") or "") or None,
        "tripProposalCode": plan.get("tripPlanCode"),
        "tripCode": (trip or {}).get("tripCode"),
        "originFacilityCode": (origin_facility or {}).get("facilityCode"),
        "destinationFacilityCode": (destination_facility or {}).get("facilityCode"),
        "originFacilityName": (origin_facility or {}).get("name"),
        "destinationFacilityName": (destination_facility or {}).get("name"),
        "laneCode": (lane or {}).get("laneCode") or _lane_code_fallback(plan, origin_facility, destination_facility),
        "laneType": (lane or {}).get("laneType"),
        "serviceStrategy": plan.get("serviceStrategy"),
        "vehiclePlanningStatus": plan.get("vehiclePlanningStatus"),
        "matchingVehicleCount": _to_int_or_none(plan.get("matchingVehicleCount")),
        "dedicatedVehicleRequiredFlag": bool(plan.get("dedicatedVehicleRequiredFlag")),
        "adrPresentFlag": bool(plan.get("adrPresentFlag")),
        "dayOfWeek": proposed_departure.weekday() if proposed_departure else None,
        "estimatedParcels": estimated_parcels,
        "actualParcels": actual_parcels,
        "estimatedWeightKg": estimated_weight,
        "actualWeightKg": actual_weight,
        "plannedDepartureAt": proposed_departure,
        "plannedArrivalAt": proposed_arrival,
        "actualDepartureAt": actual_departure,
        "actualArrivalAt": actual_arrival,
        "departureDelayMinutes": delay_departure_min,
        "arrivalDelayMinutes": delay_arrival_min,
        "suggestedVehicleCode": plan.get("suggestedVehicleCode"),
        "actualVehicleCode": (trip or {}).get("reservedVehicleCode") or (trip or {}).get("assignedVehicleCode"),
        "proposalWarnings": warnings,
        "exceptionCount": int(exception_count or 0),
        "handlingEventCount": int(handling_count or 0),
        "handlingWarningCount": int(handling_warning_count or 0),
        "reconciliationStatus": (reconciliation or {}).get("reconciliationStatus"),
        "reconciliationDiscrepancyFlag": bool((reconciliation or {}).get("discrepancyFlag")),
        "readinessStatus": (execution_check or {}).get("readinessStatus"),
        "readinessReasons": list((execution_check or {}).get("readinessReasons") or []),
        "manifestClosureStatus": (execution_check or {}).get("manifestClosureStatus"),
        "loadCompletenessStatus": (execution_check or {}).get("loadCompletenessStatus"),
        "demandAccuracyStatus": demand_status,
        "demandAccuracyMessage": demand_message,
        "executionOutcomeStatus": outcome_status,
        "mainIssues": main_issues,
        "mainIssuesText": "; ".join(main_issues) if main_issues else None,
        "hasShortageIssue": any("shortage" in issue.lower() for issue in main_issues),
        "hasReconciliationIssue": any("reconciliation" in issue.lower() or "discrepancy" in issue.lower() for issue in main_issues),
        "hasReadinessIssue": any("readiness" in issue.lower() or "handoff" in issue.lower() for issue in main_issues),
        "hasExceptionIssue": any("exception" in issue.lower() for issue in main_issues),
        "hasDelayIssue": any("delay" in issue.lower() for issue in main_issues),
        "hasGatePressureIssue": gate_issue,
    }
    return row


def _derive_demand_accuracy(
    estimated_parcels: int | None,
    actual_parcels: int | None,
    estimated_weight: float | None,
    actual_weight: float | None,
) -> tuple[str, str]:
    if estimated_parcels and estimated_parcels > 0 and actual_parcels is not None:
        ratio = float(actual_parcels) / float(max(1, estimated_parcels))
        if ratio > _DEMAND_TOO_LOW_RATIO:
            return "TOO_LOW", f"Estimated parcels were low ({estimated_parcels}) versus actual ({actual_parcels})."
        if ratio < _DEMAND_TOO_HIGH_RATIO:
            return "TOO_HIGH", f"Estimated parcels were high ({estimated_parcels}) versus actual ({actual_parcels})."
        return "CLOSE", f"Estimated parcels ({estimated_parcels}) were close to actual ({actual_parcels})."

    if estimated_weight and estimated_weight > 0 and actual_weight is not None:
        ratio = float(actual_weight) / float(max(0.01, estimated_weight))
        if ratio > _DEMAND_TOO_LOW_RATIO:
            return "TOO_LOW", (
                f"Estimated weight was low ({estimated_weight:.1f} kg) versus actual ({actual_weight:.1f} kg)."
            )
        if ratio < _DEMAND_TOO_HIGH_RATIO:
            return "TOO_HIGH", (
                f"Estimated weight was high ({estimated_weight:.1f} kg) versus actual ({actual_weight:.1f} kg)."
            )
        return "CLOSE", f"Estimated weight ({estimated_weight:.1f} kg) was close to actual ({actual_weight:.1f} kg)."

    return "INSUFFICIENT_DATA", "Insufficient actual demand data for reliable comparison."


def _derive_execution_outcome(
    plan: dict,
    trip: dict | None,
    execution_check: dict | None,
    reconciliation: dict | None,
    exception_count: int,
    handling_warning_count: int,
    gate_assignment: dict | None,
) -> tuple[str, list[str]]:
    if not trip:
        return "INSUFFICIENT_DATA", ["Trip not converted yet."]

    issues = []
    readiness_status = str((execution_check or {}).get("readinessStatus") or "")
    if readiness_status in {"BLOCKED", "NOT_READY"} and str(trip.get("opsHandoffStatus") or "NOT_READY") == "NOT_READY":
        issues.append("Readiness/handoff issue before full release.")

    commitment_state = str(
        trip.get("vehicleCommitmentState")
        or ("CONFIRMED" if trip.get("assignedVehicleCode") else "SUGGESTED" if plan.get("suggestedVehicleCode") else "NO_VEHICLE")
    )
    if str(plan.get("vehiclePlanningStatus") or "") == "SHORTAGE" or commitment_state in {"NO_VEHICLE", "SUGGESTED", "CONFLICT"}:
        issues.append("Vehicle shortage or unresolved commitment.")

    has_reconciliation_discrepancy = bool((reconciliation or {}).get("discrepancyFlag")) or (
        str((reconciliation or {}).get("reconciliationStatus") or "") == "DISCREPANCY_FOUND"
    )
    if has_reconciliation_discrepancy:
        issues.append("Reconciliation discrepancy detected.")

    if int(exception_count or 0) >= _EXCEPTION_HEAVY_THRESHOLD or int(handling_warning_count or 0) >= _EXCEPTION_HEAVY_THRESHOLD:
        issues.append("Exception-heavy execution pattern.")

    arrival_delay = _diff_minutes(_to_datetime(trip.get("actualArrivalAt")), _to_datetime(trip.get("plannedArrivalAt")))
    departure_delay = _diff_minutes(_to_datetime(trip.get("actualDepartureAt")), _to_datetime(trip.get("plannedDepartureAt")))
    if (arrival_delay is not None and arrival_delay > _DELAY_MINUTES_THRESHOLD) or (
        departure_delay is not None and departure_delay > _DELAY_MINUTES_THRESHOLD
    ) or str(trip.get("liveExecutionStatus") or "") in {"AT_RISK", "SEVERELY_DELAYED"}:
        issues.append("Delay against planned schedule.")

    if gate_assignment is None:
        issues.append("No outbound gate assignment captured.")

    if issues:
        if any("Readiness/handoff" in issue for issue in issues):
            return "READINESS_ISSUE", issues
        if any("shortage" in issue.lower() for issue in issues):
            return "SHORTAGE_ISSUE", issues
        if any("Reconciliation" in issue for issue in issues):
            return "RECONCILIATION_ISSUE", issues
        if any("Exception-heavy" in issue for issue in issues):
            return "EXCEPTION_HEAVY", issues
        if any("Delay" in issue for issue in issues):
            return "DELAYED", issues

    has_execution_signal = bool(
        trip.get("actualDepartureAt")
        or trip.get("actualArrivalAt")
        or (reconciliation and reconciliation.get("reconciliationStatus") not in (None, "NOT_STARTED"))
        or (execution_check and execution_check.get("readinessStatus"))
    )
    if not has_execution_signal:
        return "INSUFFICIENT_DATA", []
    return "NORMAL", []


def _build_feedback_summary(rows: list[dict]) -> dict:
    generated = [row for row in rows if row.get("tripProposalCode")]
    converted = [row for row in rows if row.get("tripId")]
    return {
        "totalGenerated": len(generated),
        "totalConverted": len(converted),
        "closeDemand": sum(1 for row in converted if row.get("demandAccuracyStatus") == "CLOSE"),
        "tooLowDemand": sum(1 for row in converted if row.get("demandAccuracyStatus") == "TOO_LOW"),
        "tooHighDemand": sum(1 for row in converted if row.get("demandAccuracyStatus") == "TOO_HIGH"),
        "shortageTrips": sum(1 for row in converted if row.get("executionOutcomeStatus") == "SHORTAGE_ISSUE"),
        "reconciliationTrips": sum(1 for row in converted if row.get("executionOutcomeStatus") == "RECONCILIATION_ISSUE"),
        "exceptionTrips": sum(1 for row in converted if row.get("executionOutcomeStatus") == "EXCEPTION_HEAVY"),
        "insufficientData": sum(1 for row in converted if row.get("executionOutcomeStatus") == "INSUFFICIENT_DATA"),
    }


def _build_lane_feedback_summary(rows: list[dict]) -> list[dict]:
    groups = {}
    for row in rows:
        lane_code = row.get("laneCode") or "UNRESOLVED"
        group = groups.setdefault(
            lane_code,
            {
                "laneCode": lane_code,
                "proposalCount": 0,
                "convertedCount": 0,
                "tooLowCount": 0,
                "tooHighCount": 0,
                "shortageCount": 0,
                "delayCount": 0,
                "reconciliationCount": 0,
                "readinessCount": 0,
            },
        )
        group["proposalCount"] += 1
        if row.get("tripId"):
            group["convertedCount"] += 1
            if row.get("demandAccuracyStatus") == "TOO_LOW":
                group["tooLowCount"] += 1
            if row.get("demandAccuracyStatus") == "TOO_HIGH":
                group["tooHighCount"] += 1
            if row.get("executionOutcomeStatus") == "SHORTAGE_ISSUE":
                group["shortageCount"] += 1
            if row.get("executionOutcomeStatus") == "DELAYED":
                group["delayCount"] += 1
            if row.get("executionOutcomeStatus") == "RECONCILIATION_ISSUE":
                group["reconciliationCount"] += 1
            if row.get("executionOutcomeStatus") == "READINESS_ISSUE":
                group["readinessCount"] += 1
    ordered = sorted(groups.values(), key=lambda item: (-item["proposalCount"], item["laneCode"]))
    return ordered


def _build_facility_feedback_summary(rows: list[dict]) -> list[dict]:
    groups = {}
    for row in rows:
        if row.get("originFacilityCode"):
            key = row.get("originFacilityCode")
            g = groups.setdefault(
                key,
                {
                    "facilityCode": key,
                    "facilityName": row.get("originFacilityName"),
                    "convertedTrips": 0,
                    "readinessIssues": 0,
                    "shortageIssues": 0,
                    "gatePressureIssues": 0,
                    "unloadDiscrepancies": 0,
                },
            )
            if row.get("tripId"):
                g["convertedTrips"] += 1
                if row.get("executionOutcomeStatus") == "READINESS_ISSUE":
                    g["readinessIssues"] += 1
                if row.get("executionOutcomeStatus") == "SHORTAGE_ISSUE":
                    g["shortageIssues"] += 1
                if row.get("hasGatePressureIssue"):
                    g["gatePressureIssues"] += 1

        if row.get("destinationFacilityCode"):
            key = row.get("destinationFacilityCode")
            g = groups.setdefault(
                key,
                {
                    "facilityCode": key,
                    "facilityName": row.get("destinationFacilityName"),
                    "convertedTrips": 0,
                    "readinessIssues": 0,
                    "shortageIssues": 0,
                    "gatePressureIssues": 0,
                    "unloadDiscrepancies": 0,
                },
            )
            if row.get("tripId") and row.get("executionOutcomeStatus") == "RECONCILIATION_ISSUE":
                g["unloadDiscrepancies"] += 1

    return sorted(groups.values(), key=lambda item: (-item["convertedTrips"], item["facilityCode"]))


def _build_planner_recommendations(lane_summary: list[dict], facility_summary: list[dict]) -> list[str]:
    messages = []

    for lane in lane_summary:
        if lane.get("tooLowCount", 0) >= 2:
            messages.append(
                f"Demand on {lane['laneCode']} was repeatedly underestimated ({lane['tooLowCount']} proposals)."
            )
        if lane.get("tooHighCount", 0) >= 2:
            messages.append(
                f"Demand on {lane['laneCode']} was repeatedly overestimated ({lane['tooHighCount']} proposals)."
            )
        if lane.get("shortageCount", 0) >= 2:
            messages.append(
                f"Vehicle shortages affected {lane['shortageCount']} converted trips on {lane['laneCode']}."
            )
        if lane.get("reconciliationCount", 0) >= 2:
            messages.append(
                f"Trips on {lane['laneCode']} frequently show reconciliation discrepancies."
            )

    for facility in facility_summary:
        if facility.get("readinessIssues", 0) >= 2:
            messages.append(
                f"Facility {facility['facilityCode']} has repeated readiness blockers ({facility['readinessIssues']})."
            )
        if facility.get("unloadDiscrepancies", 0) >= 2:
            messages.append(
                f"Facility {facility['facilityCode']} has recurring unload reconciliation discrepancies ({facility['unloadDiscrepancies']})."
            )
        if facility.get("shortageIssues", 0) >= 2:
            messages.append(
                f"Vehicle shortage patterns repeatedly affected departures from {facility['facilityCode']} ({facility['shortageIssues']})."
            )

    return messages[:8]


def _build_feedback_snapshot_doc(cycle: dict, row: dict) -> dict:
    now = utcnow()
    return {
        "planRunId": ObjectId(row["planRunId"]) if row.get("planRunId") and ObjectId.is_valid(row["planRunId"]) else cycle.get("_id"),
        "tripProposalId": ObjectId(row["tripProposalId"]) if row.get("tripProposalId") and ObjectId.is_valid(row["tripProposalId"]) else None,
        "tripId": ObjectId(row["tripId"]) if row.get("tripId") and ObjectId.is_valid(row["tripId"]) else None,
        "originFacilityId": ObjectId(row["originFacilityId"]) if row.get("originFacilityId") and ObjectId.is_valid(row["originFacilityId"]) else None,
        "destinationFacilityId": ObjectId(row["destinationFacilityId"]) if row.get("destinationFacilityId") and ObjectId.is_valid(row["destinationFacilityId"]) else None,
        "laneId": ObjectId(row["laneId"]) if row.get("laneId") and ObjectId.is_valid(row["laneId"]) else None,
        "laneCode": row.get("laneCode"),
        "dayOfWeek": row.get("dayOfWeek"),
        "feedbackStatus": "COMPLETE" if row.get("tripId") else "PENDING_TRIP",
        "demandAccuracyStatus": row.get("demandAccuracyStatus"),
        "demandAccuracyMessage": row.get("demandAccuracyMessage"),
        "executionOutcomeStatus": row.get("executionOutcomeStatus"),
        "mainIssues": list(row.get("mainIssues") or []),
        "comments": row.get("mainIssuesText"),
        "createdAt": now,
        "updatedAt": now,
    }


def _upsert_planning_feedback_snapshots(db, docs: list[dict]) -> None:
    if not docs:
        return
    for doc in docs:
        plan_id = doc.get("tripProposalId")
        trip_id = doc.get("tripId")
        if not plan_id or not trip_id:
            continue
        existing = db.planning_feedback_snapshots.find_one(
            {"tripProposalId": plan_id, "tripId": trip_id},
            {"_id": 1, "createdAt": 1},
        )
        if existing:
            doc["createdAt"] = existing.get("createdAt") or doc.get("createdAt")
            db.planning_feedback_snapshots.update_one(
                {"_id": existing["_id"]},
                {"$set": doc},
            )
        else:
            db.planning_feedback_snapshots.insert_one(doc)


def _ensure_planning_feedback_indexes(db):
    snapshots = db.planning_feedback_snapshots
    snapshots.create_index("planRunId", name="ix_feedback_snapshot_plan_run")
    snapshots.create_index("tripProposalId", name="ix_feedback_snapshot_trip_plan")
    snapshots.create_index("tripId", name="ix_feedback_snapshot_trip")
    snapshots.create_index("laneId", name="ix_feedback_snapshot_lane")
    snapshots.create_index("originFacilityId", name="ix_feedback_snapshot_origin")
    snapshots.create_index("destinationFacilityId", name="ix_feedback_snapshot_destination")
    snapshots.create_index("dayOfWeek", name="ix_feedback_snapshot_day_of_week")
    snapshots.create_index("demandAccuracyStatus", name="ix_feedback_snapshot_demand_status")
    snapshots.create_index("executionOutcomeStatus", name="ix_feedback_snapshot_outcome_status")
    snapshots.create_index(
        [("tripProposalId", 1), ("tripId", 1)],
        unique=True,
        name="ux_feedback_snapshot_plan_trip",
    )

    calibration = db.forecast_calibration_profiles
    calibration.create_index("originFacilityId", name="ix_calibration_origin")
    calibration.create_index("destinationFacilityId", name="ix_calibration_destination")
    calibration.create_index("dayOfWeek", name="ix_calibration_day_of_week")
    calibration.create_index("accuracyTrend", name="ix_calibration_trend")
    calibration.create_index("sampleRunCount", name="ix_calibration_sample_runs")
    calibration.create_index(
        [("originFacilityId", 1), ("destinationFacilityId", 1), ("dayOfWeek", 1)],
        unique=True,
        name="ux_calibration_od_day",
    )

    scenarios = db.planning_scenarios
    scenarios.create_index("scenarioCode", unique=True, name="ux_planning_scenario_code")
    scenarios.create_index("planRunId", name="ix_planning_scenario_plan_run")
    scenarios.create_index("scenarioType", name="ix_planning_scenario_type")
    scenarios.create_index("createdAt", name="ix_planning_scenario_created_at")

    demand_profiles = db.demand_forecast_profiles
    demand_profiles.create_index(
        [("originFacilityId", 1), ("destinationFacilityId", 1), ("dayOfWeek", 1)],
        name="ix_demand_profile_od_day",
    )


def _estimated_parcels_from_plan(plan: dict) -> int | None:
    known = plan.get("knownParcelCount")
    forecast = plan.get("forecastAdditionalParcelCount")
    if known is None and forecast is None:
        return _to_int_or_none(plan.get("plannedParcelCount"))
    return int((_to_int_or_none(known) or 0) + (_to_int_or_none(forecast) or 0))


def _estimated_weight_from_plan(plan: dict) -> float | None:
    known = plan.get("knownWeightKg")
    forecast = plan.get("forecastAdditionalWeightKg")
    if known is None and forecast is None:
        return _to_float_or_none(plan.get("plannedWeightKg"))
    return float((_to_float_or_none(known) or 0.0) + (_to_float_or_none(forecast) or 0.0))


def _actual_parcels_from_sources(trip: dict | None, reconciliation: dict | None) -> int | None:
    reconciliation_value = _to_int_or_none((reconciliation or {}).get("actualParcelCount"))
    if reconciliation_value is not None:
        return reconciliation_value
    return _to_int_or_none((trip or {}).get("actualParcelCount"))


def _lane_code_fallback(plan: dict, origin_facility: dict | None, destination_facility: dict | None) -> str:
    origin_code = (origin_facility or {}).get("facilityCode") or "?"
    destination_code = (destination_facility or {}).get("facilityCode") or "?"
    if plan.get("laneId"):
        return f"LANE:{str(plan.get('laneId'))[:8]}"
    return f"{origin_code}->{destination_code}"


def _to_datetime(value) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _to_int_or_none(value) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_float_or_none(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _diff_minutes(actual_dt: datetime | None, planned_dt: datetime | None) -> int | None:
    actual_norm = _normalize_dt_for_math(actual_dt)
    planned_norm = _normalize_dt_for_math(planned_dt)
    if not actual_norm or not planned_norm:
        return None
    return int((actual_norm - planned_norm).total_seconds() // 60)


def _normalize_dt_for_math(value: datetime | None) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _normalize_generation_options(raw: dict) -> dict:
    opts = dict(_DEFAULT_OPTIONS)

    execution_type = str(raw.get("executionType") or "MANUAL").strip().upper()
    if execution_type not in {"SCHEDULED", "MANUAL", "REPLAN", "RECOVERY"}:
        execution_type = "MANUAL"
    opts["executionType"] = execution_type

    opts["includeForecastUplift"] = _to_bool(raw.get("includeForecastUplift"), default=False)
    opts["generateWithoutResolvedLane"] = _to_bool(raw.get("generateWithoutResolvedLane"), default=True)
    opts["autoSuggestVehicles"] = _to_bool(raw.get("autoSuggestVehicles"), default=True)
    opts["splitDedicatedHandlingSeparately"] = _to_bool(raw.get("splitDedicatedHandlingSeparately"), default=True)
    opts["allowAdrMixingWarnings"] = _to_bool(raw.get("allowAdrMixingWarnings"), default=False)

    try:
        if raw.get("minParcelThreshold") not in (None, ""):
            opts["minParcelThreshold"] = max(1, int(raw.get("minParcelThreshold")))
    except (TypeError, ValueError):
        pass

    try:
        if raw.get("minCandidateVehicleCountWarningThreshold") not in (None, ""):
            opts["minCandidateVehicleCountWarningThreshold"] = max(
                1, int(raw.get("minCandidateVehicleCountWarningThreshold"))
            )
    except (TypeError, ValueError):
        pass

    try:
        if raw.get("upliftFactorOverride") not in (None, ""):
            opts["upliftFactorOverride"] = max(0.0, float(raw.get("upliftFactorOverride")))
    except (TypeError, ValueError):
        opts["upliftFactorOverride"] = None

    opts["freezeOverride"] = _to_bool(raw.get("freezeOverride"), default=False)
    opts["freezeOverrideReason"] = (str(raw.get("freezeOverrideReason") or "").strip() or None)

    return opts


def _load_shipments_grouped_by_od(db, planning_date: datetime) -> tuple[dict, dict]:
    if "shipments" not in db.list_collection_names():
        return {}, {
            "considered": 0,
            "included": 0,
            "skipped": 0,
            "warnings": ["Shipments collection is missing."],
            "selectionRule": "No shipments collection.",
            "assumptions": "Generation requires known shipments.",
        }

    start = planning_date.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)

    query = {
        "$or": [
            {"planningDate": {"$gte": start, "$lt": end}},
            {"plannedDate": {"$gte": start, "$lt": end}},
            {"pickupDate": {"$gte": start, "$lt": end}},
            {"shipDate": {"$gte": start, "$lt": end}},
            {"createdAt": {"$gte": start, "$lt": end}},
        ]
    }

    projection = {
        "originFacilityId": 1,
        "destinationFacilityId": 1,
        "servicePriority": 1,
        "serviceClass": 1,
        "declaredWeightKg": 1,
        "declaredParcelCount": 1,
        "declaredVolumeM3": 1,
        "isAdr": 1,
        "adrClass": 1,
        "packingGroup": 1,
        "requiresSegregation": 1,
        "requiresDedicatedVehicle": 1,
        "transportProfileStatus": 1,
        "specialHandlingNotes": 1,
    }

    facilities = _facility_lookup(db)
    grouped = {}
    considered = 0
    included = 0
    skipped = 0
    warnings = []

    for s in db.shipments.find(query, projection):
        considered += 1
        origin = s.get("originFacilityId")
        destination = s.get("destinationFacilityId")

        if not origin or not destination:
            skipped += 1
            if len(warnings) < 10:
                warnings.append("Skipped shipment without origin or destination.")
            continue

        key = (str(origin), str(destination))
        if key not in grouped:
            grouped[key] = {
                "originFacilityId": origin,
                "destinationFacilityId": destination,
                "originFacilityCode": _facility_code(facilities, origin),
                "destinationFacilityCode": _facility_code(facilities, destination),
                "shipments": [],
            }

        grouped[key]["shipments"].append(
            {
                "servicePriority": str(s.get("servicePriority") or s.get("serviceClass") or "STANDARD").strip().upper(),
                "declaredWeightKg": max(0.0, _safe_float(s.get("declaredWeightKg"), default=0.0)),
                "declaredParcelCount": max(0, _safe_int(s.get("declaredParcelCount"), default=1)),
                "declaredVolumeM3": max(0.0, _safe_float(s.get("declaredVolumeM3"), default=0.0)),
                "isAdr": bool(s.get("isAdr") or str(s.get("transportProfileStatus") or "").upper() == "ADR"),
                "adrClass": (str(s.get("adrClass") or "").strip().upper() or None),
                "packingGroup": (str(s.get("packingGroup") or "").strip().upper() or None),
                "requiresSegregation": bool(s.get("requiresSegregation")),
                "requiresDedicatedVehicle": bool(s.get("requiresDedicatedVehicle")),
                "transportProfileStatus": str(s.get("transportProfileStatus") or "NORMAL").strip().upper(),
                "specialHandlingNotes": (str(s.get("specialHandlingNotes") or "").strip() or None),
            }
        )
        included += 1

    summary = {
        "considered": considered,
        "included": included,
        "skipped": skipped,
        "warnings": warnings,
        "selectionRule": (
            "Shipments are in scope when planningDate/plannedDate/pickupDate/shipDate/createdAt "
            f"falls on {start.strftime('%Y-%m-%d')} (UTC)."
        ),
        "assumptions": (
            "servicePriority defaults to STANDARD; declaredParcelCount defaults to 1; "
            "missing weight/volume default to 0."
        ),
    }

    return grouped, summary


def _build_compatibility_fragments(shipments: list, options: dict, origin_code: str, destination_code: str) -> tuple[list[dict], list[str]]:
    if not shipments:
        return [], []

    warnings = []

    dedicated_shipments = []
    segregation_shipments = []
    adr_shipments = []
    normal_shipments = []

    for s in shipments:
        dedicated = bool(s.get("requiresDedicatedVehicle") or s.get("transportProfileStatus") == "DEDICATED_HANDLING")
        segregation = bool(s.get("requiresSegregation"))
        adr = bool(s.get("isAdr"))

        if dedicated and options["splitDedicatedHandlingSeparately"]:
            dedicated_shipments.append(s)
            continue
        if segregation:
            segregation_shipments.append(s)
            continue
        if adr:
            adr_shipments.append(s)
        else:
            normal_shipments.append(s)

    fragments = []

    if dedicated_shipments:
        fragments.append(
            _fragment_from_shipments(
                dedicated_shipments,
                compatibility_key="DEDICATED",
                compatibility_status="BLOCKED",
                compatibility_message="Dedicated-handling shipments split into dedicated proposal.",
                dedicated_required=True,
                planning_warnings=["Dedicated handling cannot be merged with standard proposal."],
            )
        )

    if segregation_shipments:
        fragments.append(
            _fragment_from_shipments(
                segregation_shipments,
                compatibility_key="SEGREGATION",
                compatibility_status="BLOCKED",
                compatibility_message="Segregation-required shipments split into separate proposal.",
                dedicated_required=True,
                planning_warnings=["Segregation-required shipments isolated."],
            )
        )

    if adr_shipments and normal_shipments:
        if options["allowAdrMixingWarnings"]:
            mixed = adr_shipments + normal_shipments
            f = _fragment_from_shipments(
                mixed,
                compatibility_key="MIXED_ADR_WARNING",
                compatibility_status="WARNING",
                compatibility_message="ADR and non-ADR mixed under warning policy.",
                dedicated_required=False,
                planning_warnings=["ADR mixed with non-ADR under warning mode."],
            )
            _augment_adr_class_warning(f)
            fragments.append(f)
        else:
            adr_f = _fragment_from_shipments(
                adr_shipments,
                compatibility_key="ADR_ONLY",
                compatibility_status="WARNING",
                compatibility_message="ADR shipments separated from non-ADR shipments.",
                dedicated_required=False,
                planning_warnings=["ADR and non-ADR separation enforced."],
            )
            _augment_adr_class_warning(adr_f)
            fragments.append(adr_f)

            normal_f = _fragment_from_shipments(
                normal_shipments,
                compatibility_key="NORMAL_ONLY",
                compatibility_status="ALLOWED",
                compatibility_message="Standard shipment mix allowed.",
                dedicated_required=False,
                planning_warnings=[],
            )
            fragments.append(normal_f)
    else:
        if adr_shipments:
            adr_f = _fragment_from_shipments(
                adr_shipments,
                compatibility_key="ADR_ONLY",
                compatibility_status="WARNING",
                compatibility_message="ADR shipment set generated with caution.",
                dedicated_required=False,
                planning_warnings=["ADR present; verify compliance before execution."],
            )
            _augment_adr_class_warning(adr_f)
            fragments.append(adr_f)

        if normal_shipments:
            fragments.append(
                _fragment_from_shipments(
                    normal_shipments,
                    compatibility_key="NORMAL_ONLY",
                    compatibility_status="ALLOWED",
                    compatibility_message="Standard shipment mix allowed.",
                    dedicated_required=False,
                    planning_warnings=[],
                )
            )

    if len(fragments) > 1:
        warnings.append(
            f"{origin_code} -> {destination_code}: split into {len(fragments)} compatibility fragments."
        )

    return fragments, warnings


def _fragment_from_shipments(
    shipments: list,
    compatibility_key: str,
    compatibility_status: str,
    compatibility_message: str,
    dedicated_required: bool,
    planning_warnings: list[str],
) -> dict:
    service_mix = defaultdict(int)
    adr_classes = set()
    missing_adr_details = False

    known_parcels = 0
    known_weight = 0.0
    known_volume = 0.0

    for s in shipments:
        known_parcels += int(s.get("declaredParcelCount") or 0)
        known_weight += float(s.get("declaredWeightKg") or 0.0)
        known_volume += float(s.get("declaredVolumeM3") or 0.0)
        service_mix[str(s.get("servicePriority") or "STANDARD")] += 1

        if s.get("isAdr"):
            if s.get("adrClass"):
                adr_classes.add(s["adrClass"])
            else:
                missing_adr_details = True

    return {
        "compatibilityKey": compatibility_key,
        "compatibilityStatus": compatibility_status,
        "compatibilityMessage": compatibility_message,
        "dedicatedVehicleRequiredFlag": bool(dedicated_required),
        "adrPresentFlag": any(bool(x.get("isAdr")) for x in shipments),
        "knownShipmentCount": len(shipments),
        "knownParcelCount": int(known_parcels),
        "knownWeightKg": float(known_weight),
        "knownVolumeM3": float(known_volume),
        "servicePriorityMix": service_mix,
        "adrClasses": sorted(list(adr_classes)),
        "adrMissingDetailsFlag": bool(missing_adr_details),
        "planningWarnings": list(planning_warnings),
    }


def _augment_adr_class_warning(fragment: dict) -> None:
    if not fragment.get("adrPresentFlag"):
        return

    adr_classes = fragment.get("adrClasses") or []
    missing = bool(fragment.get("adrMissingDetailsFlag"))
    if missing or len(adr_classes) > 1:
        fragment["compatibilityStatus"] = "WARNING"
        fragment["planningWarnings"].append("Multiple ADR classes or missing ADR detail; review compatibility.")


def _estimate_forecast_for_fragment(db, planning_date: datetime, od_data: dict, fragment: dict, options: dict) -> dict:
    if not options["includeForecastUplift"]:
        return {
            "forecastIncludedFlag": False,
            "demandEstimationMethod": "KNOWN_ONLY",
            "additionalParcelCount": 0,
            "additionalWeightKg": 0.0,
            "fallbackUsedFlag": False,
            "warnings": [],
        }

    warnings = []
    override = options.get("upliftFactorOverride")

    if "demand_forecast_profiles" in db.list_collection_names():
        profile = db.demand_forecast_profiles.find_one(
            {
                "originFacilityId": od_data["originFacilityId"],
                "destinationFacilityId": od_data["destinationFacilityId"],
                "dayOfWeek": planning_date.weekday(),
                "isActive": True,
            },
            {"avgParcelCount": 1, "avgWeightKg": 1, "upliftFactor": 1},
        )
        if profile:
            base_parcels = _safe_int(profile.get("avgParcelCount"), default=fragment["knownParcelCount"])
            base_weight = _safe_float(profile.get("avgWeightKg"), default=fragment["knownWeightKg"])
            ratio = (fragment["knownParcelCount"] / max(1, sum(fragment["servicePriorityMix"].values())))
            factor = override if override is not None else _safe_float(profile.get("upliftFactor"), default=0.0)
            additional_parcels = max(0, int(round(base_parcels * factor * max(0.3, min(1.0, ratio)))))
            additional_weight = max(0.0, round(base_weight * factor * max(0.3, min(1.0, ratio)), 2))
            return {
                "forecastIncludedFlag": True,
                "demandEstimationMethod": "PROFILE_BASED",
                "additionalParcelCount": additional_parcels,
                "additionalWeightKg": additional_weight,
                "fallbackUsedFlag": False,
                "warnings": warnings,
            }

    uplift = override if override is not None else _DAY_OF_WEEK_UPLIFT.get(planning_date.weekday(), 0.08)
    add_parcels = max(0, int(round(fragment["knownParcelCount"] * uplift)))
    add_weight = max(0.0, round(fragment["knownWeightKg"] * uplift, 2))
    warnings.append(
        f"{od_data['originFacilityCode']} -> {od_data['destinationFacilityCode']}: day-of-week uplift fallback ({uplift:.2f})."
    )
    return {
        "forecastIncludedFlag": True,
        "demandEstimationMethod": "FALLBACK_ESTIMATE",
        "additionalParcelCount": add_parcels,
        "additionalWeightKg": add_weight,
        "fallbackUsedFlag": True,
        "warnings": warnings,
    }


def _planning_capacity_for_lane(lane: dict | None) -> dict:
    if lane and lane.get("planningParcelCapacity") is not None and lane.get("planningWeightCapacityKg") is not None:
        return {
            "parcelCapacity": max(1, _safe_int(lane.get("planningParcelCapacity"), default=900)),
            "weightCapacityKg": max(1.0, _safe_float(lane.get("planningWeightCapacityKg"), default=7000.0)),
            "source": "LANE_CAPACITY_FIELDS",
        }

    lane_type = str(lane.get("laneType") if lane else "DEFAULT").upper()
    profile = _LANE_TYPE_CAPACITY.get(lane_type, _LANE_TYPE_CAPACITY["DEFAULT"])
    return {
        "parcelCapacity": int(profile["parcelCapacity"]),
        "weightCapacityKg": float(profile["weightCapacityKg"]),
        "source": f"LANE_TYPE_FALLBACK:{lane_type}",
    }


def _estimate_trip_count(total_parcels: int, total_weight_kg: float, parcel_capacity: int, weight_capacity_kg: float) -> int:
    parcel_trips = math.ceil(max(0, total_parcels) / max(1, parcel_capacity))
    weight_trips = math.ceil(max(0.0, total_weight_kg) / max(1.0, weight_capacity_kg))
    return max(1, parcel_trips, weight_trips)


def _required_vehicle_type_hint(lane: dict | None, fragment: dict) -> str:
    if fragment.get("dedicatedVehicleRequiredFlag") and fragment.get("adrPresentFlag"):
        return "DEDICATED_ADR"
    if fragment.get("dedicatedVehicleRequiredFlag"):
        return "DEDICATED"
    if fragment.get("adrPresentFlag"):
        return "ADR_CAPABLE"
    lane_type = str(lane.get("laneType") if lane else "DEFAULT").upper()
    if lane_type == "LINEHAUL":
        return "LINEHAUL_STANDARD"
    if lane_type == "FEEDER":
        return "FEEDER_STANDARD"
    return "GENERAL_STANDARD"


def _load_available_vehicles_by_origin(db) -> dict[str, list[dict]]:
    if "vehicles" not in db.list_collection_names():
        return {}

    vehicles = list(
        db.vehicles.find(
            {
                "isActive": True,
                "status": "AVAILABLE",
                "currentFacilityId": {"$ne": None},
            },
            {
                "vehicleCode": 1,
                "vehicleType": 1,
                "currentFacilityId": 1,
                "supportsLinehaul": 1,
                "supportsFeeder": 1,
                "capacityWeightKg": 1,
                "capacityLoadUnits": 1,
                "adrCertified": 1,
                "allowedAdrClasses": 1,
            },
        )
    )

    by_origin = defaultdict(list)
    for v in vehicles:
        by_origin[str(v.get("currentFacilityId"))].append(v)

    for key in by_origin:
        by_origin[key] = sorted(by_origin[key], key=lambda d: str(d.get("vehicleCode") or ""))
    return by_origin


def _suggest_vehicle_for_proposal(
    origin_facility_id,
    lane: dict | None,
    fragment: dict,
    planned_weight_kg: float,
    planned_parcel_count: int,
    available_by_origin: dict,
    reserved_vehicle_ids: set[str],
    options: dict,
) -> dict:
    if not options["autoSuggestVehicles"]:
        return {
            "suggestedVehicleId": None,
            "suggestedVehicleCode": None,
            "suggestedVehicleType": None,
            "matchingVehicleCount": 0,
            "vehiclePlanningStatus": "UNKNOWN",
            "suggestedVehicleReason": "Vehicle suggestion disabled by planner option.",
            "warning": None,
        }

    origin_key = str(origin_facility_id)
    candidates = available_by_origin.get(origin_key, [])

    lane_type = str(lane.get("laneType") if lane else "").upper()
    need_linehaul = lane_type == "LINEHAUL"
    need_feeder = lane_type == "FEEDER"
    require_adr = bool(fragment.get("adrPresentFlag") or fragment.get("dedicatedVehicleRequiredFlag"))
    required_classes = set(fragment.get("adrClasses") or [])

    filtered = []
    for v in candidates:
        vid = str(v.get("_id"))
        if vid in reserved_vehicle_ids:
            continue

        if need_linehaul and not bool(v.get("supportsLinehaul")):
            continue
        if need_feeder and not bool(v.get("supportsFeeder")):
            continue

        if require_adr and not bool(v.get("adrCertified")):
            continue

        if require_adr and required_classes:
            allowed = {str(x).strip().upper() for x in (v.get("allowedAdrClasses") or []) if str(x).strip()}
            if allowed and not required_classes.issubset(allowed):
                continue

        cap_weight = _safe_float(v.get("capacityWeightKg"), default=0.0)
        if cap_weight > 0 and cap_weight < planned_weight_kg:
            continue

        filtered.append(v)

    matching_count = len(filtered)

    if matching_count == 0:
        warning = "No suitable vehicle available at origin for this proposal."
        if require_adr:
            warning = "No suitable ADR-certified vehicle available at origin."
        return {
            "suggestedVehicleId": None,
            "suggestedVehicleCode": None,
            "suggestedVehicleType": None,
            "matchingVehicleCount": 0,
            "vehiclePlanningStatus": "SHORTAGE",
            "suggestedVehicleReason": "No candidate vehicles matched lane/capacity/safety requirements.",
            "warning": warning,
        }

    chosen = _pick_best_fit_vehicle(filtered, planned_weight_kg)
    chosen_id = str(chosen.get("_id"))
    reserved_vehicle_ids.add(chosen_id)

    threshold = int(options.get("minCandidateVehicleCountWarningThreshold") or 1)
    planning_status = "SUFFICIENT"
    warning = None
    if matching_count <= threshold:
        planning_status = "LIMITED"
        warning = f"Only {matching_count} candidate vehicle(s) available for this proposal."

    return {
        "suggestedVehicleId": chosen.get("_id"),
        "suggestedVehicleCode": chosen.get("vehicleCode"),
        "suggestedVehicleType": chosen.get("vehicleType"),
        "matchingVehicleCount": matching_count,
        "vehiclePlanningStatus": planning_status,
        "suggestedVehicleReason": (
            f"Selected best fit from {matching_count} candidate(s) at origin; "
            f"weight need {planned_weight_kg:.1f} kg."
        ),
        "warning": warning,
    }


def _pick_best_fit_vehicle(candidates: list[dict], planned_weight_kg: float) -> dict:
    def score(v):
        cap = _safe_float(v.get("capacityWeightKg"), default=0.0)
        if cap <= 0:
            return (10**9, str(v.get("vehicleCode") or ""))
        gap = max(0.0, cap - planned_weight_kg)
        return (gap, str(v.get("vehicleCode") or ""))

    ranked = sorted(candidates, key=score)
    return ranked[0]


def _build_generation_explanation(
    od_data: dict,
    fragment: dict,
    forecast: dict,
    seq_no: int,
    trip_count: int,
    capacity: dict,
    vehicle_suggestion: dict,
) -> str:
    forecast_txt = "with forecast uplift" if forecast["forecastIncludedFlag"] else "without forecast uplift"
    vehicle_txt = (
        f"vehicle {vehicle_suggestion['suggestedVehicleCode']} suggested"
        if vehicle_suggestion.get("suggestedVehicleCode")
        else "vehicle shortage"
    )
    return (
        f"{od_data['originFacilityCode']} -> {od_data['destinationFacilityCode']} {forecast_txt}; "
        f"compatibility={fragment['compatibilityStatus']}; proposal {seq_no}/{trip_count}; "
        f"method={forecast['demandEstimationMethod']}; capacity {capacity['parcelCapacity']} parcels/{int(capacity['weightCapacityKg'])} kg; "
        f"{vehicle_txt}."
    )


def _proposal_group_code(cycle_code: str, origin_code: str, destination_code: str, compatibility_key: str, run_id: str) -> str:
    run_suffix = run_id.split("-")[-1]
    return f"{cycle_code.strip().upper()}-{origin_code}-{destination_code}-{compatibility_key}-{run_suffix}"


def _build_lane_map(db, cycle: dict) -> dict[tuple[str, str], dict]:
    lane_query = {"isActive": True}
    scope_facility = cycle.get("scopeFacilityId")
    if scope_facility:
        lane_query["$or"] = [{"originFacilityId": scope_facility}, {"destinationFacilityId": scope_facility}]

    lane_map = {}
    lanes = list(db.lanes.find(lane_query).sort([("priorityRank", 1), ("laneCode", 1)]))
    for lane in lanes:
        key = (str(lane.get("originFacilityId")), str(lane.get("destinationFacilityId")))
        if key not in lane_map:
            lane_map[key] = lane
    return lane_map


def _select_generated_plans_for_regeneration(db, cycle: dict) -> tuple[list[ObjectId], int]:
    existing = list(
        db.trip_plans.find(
            {"planningCycleId": cycle["_id"], "proposalSource": "GENERATED_FROM_KNOWN_DEMAND"},
            {"_id": 1},
        )
    )

    if not existing:
        return [], 0

    plan_ids = [doc["_id"] for doc in existing if doc.get("_id")]
    locked_plan_ids = {
        t.get("tripPlanId")
        for t in db.trips.find({"tripPlanId": {"$in": plan_ids}}, {"tripPlanId": 1})
        if t.get("tripPlanId")
    }

    removable = []
    locked = 0
    for doc in existing:
        plan_id = doc.get("_id")
        if not plan_id:
            continue
        if plan_id in locked_plan_ids:
            locked += 1
            continue
        removable.append(plan_id)

    return removable, locked


def _determine_service_strategy(fragment: dict) -> str:
    mix = fragment.get("servicePriorityMix") or {}
    premium_count = int(mix.get("PREMIUM", 0)) + int(mix.get("EXPRESS", 0))
    total = int(fragment.get("knownShipmentCount") or 0)
    if total > 0 and premium_count == total:
        return ServiceStrategy.PREMIUM_PROTECTED.value
    return ServiceStrategy.MIXED.value


def _determine_target_load_factor(lane: dict | None) -> float:
    if lane and lane.get("defaultMinLoadFactor") is not None:
        try:
            value = float(lane.get("defaultMinLoadFactor"))
            return max(0.0, min(1.0, value))
        except (TypeError, ValueError):
            pass
    return _DEFAULT_TARGET_LOAD_FACTOR


def _compute_schedule(planning_date: datetime, lane: dict | None, sequence: int) -> tuple[datetime, datetime]:
    base_departure = planning_date.replace(hour=20, minute=0, second=0, microsecond=0)
    departure = base_departure + timedelta(minutes=20 * (sequence - 1))

    duration_min = _DEFAULT_DURATION_MIN
    if lane and lane.get("defaultDurationMin") is not None:
        try:
            duration_min = max(60, int(lane.get("defaultDurationMin")))
        except (TypeError, ValueError):
            duration_min = _DEFAULT_DURATION_MIN

    arrival = departure + timedelta(minutes=duration_min)
    return departure, arrival


def _next_generated_code(db, cycle_code: str) -> str:
    prefix = f"TP-{cycle_code.strip().upper()}-GEN"
    seq = 1
    while True:
        candidate = f"{prefix}-{seq:03d}"
        if db.trip_plans.find_one({"tripPlanCode": candidate}, {"_id": 1}) is None:
            return candidate
        seq += 1


def _cycle_planning_date(cycle: dict) -> datetime:
    dt = cycle.get("planningDate")
    if isinstance(dt, datetime):
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return utcnow().replace(hour=0, minute=0, second=0, microsecond=0)


def _to_bool(raw, default: bool) -> bool:
    if raw is None:
        return default
    val = str(raw).strip().lower()
    if val in {"on", "1", "true", "yes"}:
        return True
    if val in {"0", "false", "no"}:
        return False
    if val == "":
        return default
    return default


def _split_even_int(total: int, parts: int) -> list[int]:
    parts = max(1, parts)
    base = total // parts
    rem = total % parts
    return [base + (1 if i < rem else 0) for i in range(parts)]


def _split_even_float(total: float, parts: int, precision: int = 2) -> list[float]:
    parts = max(1, parts)
    rounded_total = round(float(total or 0), precision)
    base = round(rounded_total / parts, precision)
    out = [base for _ in range(parts)]
    delta = round(rounded_total - round(sum(out), precision), precision)
    out[-1] = round(out[-1] + delta, precision)
    return out


def _facility_lookup(db) -> dict[ObjectId, str]:
    docs = db.facilities.find({}, {"facilityCode": 1})
    return {doc["_id"]: doc.get("facilityCode") or "UNK" for doc in docs}


def _facility_code(lookup: dict[ObjectId, str], oid: ObjectId) -> str:
    return lookup.get(oid) or "UNK"


def _safe_float(raw, default: float) -> float:
    try:
        if raw in (None, ""):
            return default
        return float(raw)
    except (TypeError, ValueError):
        return default


def _safe_int(raw, default: int) -> int:
    try:
        if raw in (None, ""):
            return default
        return int(raw)
    except (TypeError, ValueError):
        return default

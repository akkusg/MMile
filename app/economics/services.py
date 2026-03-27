"""Service layer for Cost & Economics operations."""

from __future__ import annotations

from datetime import timedelta

from bson import ObjectId
from bson.errors import InvalidId

from app.common.audit import log_audit
from app.common.utils import utcnow
from app.common.validators import ValidationError
from app.economics import models
from app.extensions import get_db


_SCOPE_TYPES = {"NETWORK", "FACILITY", "LANE", "VEHICLE_TYPE", "TRIP"}

_DEFAULT_COSTS = {
    "currency": "RON",
    "baseTripCost": 140.0,
    "costPerKm": 1.35,
    "costPerMin": 0.28,
    "costPerParcel": 0.32,
    "targetLoadFactor": 0.80,
    "underfillPenaltyPerTrip": 28.0,
    "shortagePenaltyCost": 135.0,
    "delayPenaltyPerHour": 32.0,
    "discrepancyPenaltyCost": 72.0,
    "exceptionPenaltyCost": 58.0,
    "recoveryActionUnitCost": 42.0,
    "extraTripMultiplier": 1.55,
}


def list_cost_profiles(include_inactive: bool = False, scope_type: str | None = None) -> list[dict]:
    db = get_db()
    _ensure_indexes(db)

    query = {}
    if not include_inactive:
        query["isActive"] = True
    if scope_type:
        query["scopeType"] = str(scope_type).strip().upper()

    profiles = list(db.cost_profiles.find(query).sort([("scopeType", 1), ("profileCode", 1)]))
    _attach_profile_refs(profiles)
    return profiles


def get_cost_profile(profile_id: str) -> dict | None:
    db = get_db()
    _ensure_indexes(db)
    oid = _to_oid(profile_id)
    if oid is None:
        return None

    profile = db.cost_profiles.find_one({"_id": oid})
    if profile:
        _attach_profile_refs([profile])
    return profile


def create_cost_profile(data: dict, user_id=None) -> str:
    db = get_db()
    _ensure_indexes(db)

    doc = _normalize_profile_input(data, is_update=False)
    existing = db.cost_profiles.find_one({"profileCode": doc["profileCode"]}, {"_id": 1})
    if existing:
        raise ValidationError(f"Cost profile code '{doc['profileCode']}' is already in use.")

    now = utcnow()
    doc["createdAt"] = now
    doc["updatedAt"] = now

    result = db.cost_profiles.insert_one(doc)
    profile_id = str(result.inserted_id)

    log_audit(
        action="economics.cost_profile.created",
        entity_type="CostProfile",
        entity_id=profile_id,
        user_id=user_id,
        details={"profileCode": doc["profileCode"], "scopeType": doc["scopeType"]},
    )
    return profile_id


def update_cost_profile(profile_id: str, data: dict, user_id=None) -> None:
    db = get_db()
    _ensure_indexes(db)

    profile = get_cost_profile(profile_id)
    if profile is None:
        raise ValidationError("Cost profile not found.")

    update_fields = _normalize_profile_input(data, is_update=True)
    existing = db.cost_profiles.find_one(
        {"profileCode": update_fields["profileCode"], "_id": {"$ne": profile["_id"]}},
        {"_id": 1},
    )
    if existing:
        raise ValidationError(f"Cost profile code '{update_fields['profileCode']}' is already in use.")

    update_fields["updatedAt"] = utcnow()
    db.cost_profiles.update_one({"_id": profile["_id"]}, {"$set": update_fields})

    log_audit(
        action="economics.cost_profile.updated",
        entity_type="CostProfile",
        entity_id=profile_id,
        user_id=user_id,
        details={
            "profileCode": update_fields["profileCode"],
            "scopeType": update_fields["scopeType"],
            "isActive": update_fields["isActive"],
        },
    )


def delete_cost_profile(profile_id: str, user_id=None) -> None:
    db = get_db()
    _ensure_indexes(db)

    profile = get_cost_profile(profile_id)
    if profile is None:
        raise ValidationError("Cost profile not found.")

    db.cost_profiles.delete_one({"_id": profile["_id"]})

    log_audit(
        action="economics.cost_profile.deleted",
        entity_type="CostProfile",
        entity_id=profile_id,
        user_id=user_id,
        details={"profileCode": profile.get("profileCode"), "scopeType": profile.get("scopeType")},
    )


def build_trip_cost_estimate(
    plan: dict,
    trip: dict | None = None,
    feedback_row: dict | None = None,
    persist_snapshot: bool = False,
) -> dict:
    if not plan:
        return {}

    db = get_db()
    _ensure_indexes(db)

    lane = _load_lane_for_plan(db, plan)
    profile, method, profile_hints = _resolve_best_cost_profile(db, plan, trip, lane)

    inputs, fallback_hints = _derive_input_metrics(plan, trip, lane)
    penalties = _derive_disruption_flags(db, plan, trip, feedback_row)

    cfg = dict(_DEFAULT_COSTS)
    if profile:
        cfg.update({k: v for k, v in profile.items() if k in cfg and v is not None})

    base_cost = float(cfg["baseTripCost"])
    distance_cost = float(cfg["costPerKm"]) * float(inputs["distanceKm"])
    duration_cost = float(cfg["costPerMin"]) * float(inputs["durationMin"])
    parcel_cost = float(cfg["costPerParcel"]) * float(inputs["parcelCount"])

    underfill_penalty = 0.0
    load_gap = max(0.0, float(cfg["targetLoadFactor"]) - float(inputs["loadFactor"]))
    if load_gap > 0:
        underfill_penalty = float(cfg["underfillPenaltyPerTrip"]) * (load_gap / max(0.01, float(cfg["targetLoadFactor"])))

    shortage_penalty = float(cfg["shortagePenaltyCost"]) if penalties["shortageFlag"] else 0.0
    delay_penalty = float(cfg["delayPenaltyPerHour"]) * (float(penalties["delayMinutes"]) / 60.0)
    discrepancy_penalty = float(cfg["discrepancyPenaltyCost"]) if penalties["discrepancyFlag"] else 0.0
    exception_penalty = float(cfg["exceptionPenaltyCost"]) if penalties["exceptionHeavyFlag"] else 0.0
    recovery_penalty = float(cfg["recoveryActionUnitCost"]) * float(penalties["recoveryActionCount"])

    extra_trip_impact = 0.0
    if penalties["extraTripFlag"]:
        extra_trip_impact = base_cost * max(0.0, float(cfg["extraTripMultiplier"]) - 1.0)

    total = (
        base_cost
        + distance_cost
        + duration_cost
        + parcel_cost
        + underfill_penalty
        + shortage_penalty
        + delay_penalty
        + discrepancy_penalty
        + exception_penalty
        + recovery_penalty
        + extra_trip_impact
    )

    warnings = []
    warnings.extend(profile_hints)
    warnings.extend(fallback_hints)
    if penalties["exceptionHeavyFlag"]:
        warnings.append("Exception-heavy execution pattern increased risk-adjusted cost.")
    if penalties["shortageFlag"]:
        warnings.append("Vehicle shortage exposure added shortage and extra-trip impact.")

    estimated_cost = round(total, 2)
    parcel_count = int(inputs["parcelCount"])
    cost_per_parcel = round(estimated_cost / max(1, parcel_count), 2) if parcel_count > 0 else None

    risk_level = _derive_service_risk_level(penalties)
    tradeoff_tag = _derive_tradeoff_tag(estimated_cost, cost_per_parcel, risk_level)

    estimate = {
        "currency": cfg["currency"],
        "estimatedTripCost": estimated_cost,
        "costEstimationMethod": method,
        "costWarnings": warnings[:6],
        "components": {
            "baseCost": round(base_cost, 2),
            "distanceCost": round(distance_cost, 2),
            "durationCost": round(duration_cost, 2),
            "parcelCost": round(parcel_cost, 2),
            "underfillPenalty": round(underfill_penalty, 2),
            "shortagePenalty": round(shortage_penalty, 2),
            "delayPenalty": round(delay_penalty, 2),
            "discrepancyPenalty": round(discrepancy_penalty, 2),
            "exceptionPenalty": round(exception_penalty, 2),
            "recoveryPenalty": round(recovery_penalty, 2),
            "extraTripImpact": round(extra_trip_impact, 2),
        },
        "inputMetrics": {
            "distanceKm": round(float(inputs["distanceKm"]), 1),
            "durationMin": int(round(float(inputs["durationMin"]))),
            "parcelCount": parcel_count,
            "loadFactor": round(float(inputs["loadFactor"]), 3),
            "vehicleTypeName": inputs["vehicleTypeName"],
        },
        "disruptionFlags": penalties,
        "serviceIndicator": {
            "estimatedCostPerParcel": cost_per_parcel,
            "executionRiskLevel": risk_level,
            "tradeoffTag": tradeoff_tag,
        },
        "profileCode": profile.get("profileCode") if profile else None,
        "estimatedAt": utcnow(),
    }

    if persist_snapshot:
        _upsert_cost_snapshot(db, plan, trip, estimate)

    return estimate


def build_cycle_tradeoff_view(
    cycle_id: str,
    trip_plans: list[dict] | None = None,
    trips_by_plan: dict[str, dict] | None = None,
) -> dict:
    from app.dispatch import services as dispatch_svc
    from app.planning import trip_plan_services as tp_svc

    plans = trip_plans if trip_plans is not None else tp_svc.list_trip_plans(cycle_id)
    if not plans:
        return {
            "summary": {
                "proposalCount": 0,
                "estimatedTotalCost": 0.0,
                "avgEstimatedCost": 0.0,
                "avgCostPerParcel": None,
                "highRiskCount": 0,
            },
            "rows": [],
            "hints": [],
        }

    trip_map = trips_by_plan or dispatch_svc.get_trips_by_trip_plan_ids([str(p.get("_id")) for p in plans])

    rows = []
    total_cost = 0.0
    total_parcels = 0
    high_risk_count = 0
    method_counter = {}

    for plan in plans:
        trip = trip_map.get(str(plan.get("_id")))
        estimate = build_trip_cost_estimate(plan, trip=trip)

        risk_level = estimate["serviceIndicator"]["executionRiskLevel"]
        if risk_level == "HIGH":
            high_risk_count += 1

        total_cost += float(estimate.get("estimatedTripCost") or 0.0)
        total_parcels += int((estimate.get("inputMetrics") or {}).get("parcelCount") or 0)

        method = estimate.get("costEstimationMethod") or "UNKNOWN"
        method_counter[method] = method_counter.get(method, 0) + 1

        row = {
            "tripProposalId": str(plan.get("_id") or ""),
            "cycleId": str(plan.get("planningCycleId") or ""),
            "tripProposalCode": plan.get("tripPlanCode") or "-",
            "tripCode": (trip or {}).get("tripCode"),
            "laneCode": ((plan.get("_lane") or {}).get("laneCode") if isinstance(plan.get("_lane"), dict) else None) or "UNRESOLVED",
            "serviceStrategy": plan.get("serviceStrategy") or "-",
            "cost": estimate.get("estimatedTripCost") or 0.0,
            "costPerParcel": (estimate.get("serviceIndicator") or {}).get("estimatedCostPerParcel"),
            "risk": risk_level,
            "method": method,
            "warnings": list(estimate.get("costWarnings") or []),
            "tradeoffTag": (estimate.get("serviceIndicator") or {}).get("tradeoffTag"),
        }
        rows.append(row)

    rows = sorted(rows, key=lambda item: float(item.get("cost") or 0.0), reverse=True)

    avg_cost = round(total_cost / max(1, len(rows)), 2)
    avg_cost_per_parcel = round(total_cost / max(1, total_parcels), 2) if total_parcels > 0 else None

    hints = []
    high_risk_share = high_risk_count / max(1, len(rows))
    if high_risk_share >= 0.25:
        hints.append("A high share of proposals are costed with HIGH service risk; review shortage and exception-heavy lanes.")

    heuristic_share = sum(count for name, count in method_counter.items() if "HEURISTIC" in name or "NETWORK" in name)
    if heuristic_share / max(1, len(rows)) >= 0.35:
        hints.append("Many proposals rely on broad fallbacks. Add lane/facility cost profiles for better precision.")

    if avg_cost_per_parcel is not None and avg_cost_per_parcel > 6.5:
        hints.append("Average estimated cost per parcel is elevated. Consider consolidating low-load proposals.")

    return {
        "summary": {
            "proposalCount": len(rows),
            "estimatedTotalCost": round(total_cost, 2),
            "avgEstimatedCost": avg_cost,
            "avgCostPerParcel": avg_cost_per_parcel,
            "highRiskCount": high_risk_count,
        },
        "rows": rows,
        "hints": hints[:4],
    }


def build_lane_economics_snapshot(lane_id: str, max_proposals: int = 30) -> dict:
    db = get_db()
    _ensure_indexes(db)

    lane_oid = _to_oid(lane_id)
    if lane_oid is None:
        return {
            "summary": {
                "proposalCount": 0,
                "estimatedTotalCost": 0.0,
                "avgEstimatedCost": 0.0,
                "avgCostPerParcel": None,
                "highRiskCount": 0,
            },
            "disruptionCosts": {},
            "hints": [],
            "rows": [],
        }

    plans = list(
        db.trip_plans.find({"laneId": lane_oid}).sort([("plannedDepartureAt", -1), ("createdAt", -1)]).limit(max_proposals)
    )
    if not plans:
        return {
            "summary": {
                "proposalCount": 0,
                "estimatedTotalCost": 0.0,
                "avgEstimatedCost": 0.0,
                "avgCostPerParcel": None,
                "highRiskCount": 0,
            },
            "disruptionCosts": {
                "extraTripImpact": 0.0,
                "shortagePenalty": 0.0,
                "recoveryPenalty": 0.0,
                "discrepancyPenalty": 0.0,
                "exceptionPenalty": 0.0,
            },
            "hints": ["No trip proposals found for this lane yet."],
            "rows": [],
        }

    from app.dispatch import services as dispatch_svc

    trip_map = dispatch_svc.get_trips_by_trip_plan_ids([str(p.get("_id")) for p in plans])

    rows = []
    total_cost = 0.0
    total_parcels = 0
    high_risk_count = 0

    disruption_totals = {
        "extraTripImpact": 0.0,
        "shortagePenalty": 0.0,
        "recoveryPenalty": 0.0,
        "discrepancyPenalty": 0.0,
        "exceptionPenalty": 0.0,
    }

    for plan in plans:
        trip = trip_map.get(str(plan.get("_id")))
        estimate = build_trip_cost_estimate(plan, trip=trip)
        components = estimate.get("components") or {}

        total_cost += float(estimate.get("estimatedTripCost") or 0.0)
        total_parcels += int((estimate.get("inputMetrics") or {}).get("parcelCount") or 0)

        if (estimate.get("serviceIndicator") or {}).get("executionRiskLevel") == "HIGH":
            high_risk_count += 1

        for key in disruption_totals:
            disruption_totals[key] += float(components.get(key) or 0.0)

        rows.append(
            {
                "tripProposalCode": plan.get("tripPlanCode") or "-",
                "tripCode": (trip or {}).get("tripCode"),
                "estimatedCost": estimate.get("estimatedTripCost") or 0.0,
                "risk": (estimate.get("serviceIndicator") or {}).get("executionRiskLevel"),
                "method": estimate.get("costEstimationMethod"),
            }
        )

    avg_cost = round(total_cost / max(1, len(rows)), 2)
    avg_cost_per_parcel = round(total_cost / max(1, total_parcels), 2) if total_parcels > 0 else None

    hints = []
    if disruption_totals["shortagePenalty"] > 0 or disruption_totals["extraTripImpact"] > 0:
        hints.append("Shortage pressure is driving lane cost. Tighten vehicle commitment before release.")
    if disruption_totals["discrepancyPenalty"] > 0:
        hints.append("Reconciliation discrepancies are creating avoidable cost leakage.")
    if disruption_totals["recoveryPenalty"] > 0:
        hints.append("Frequent recovery actions are adding operational overhead on this lane.")
    if high_risk_count / max(1, len(rows)) >= 0.3:
        hints.append("Lane has elevated HIGH risk share; review planning assumptions and service strategy split.")

    return {
        "summary": {
            "proposalCount": len(rows),
            "estimatedTotalCost": round(total_cost, 2),
            "avgEstimatedCost": avg_cost,
            "avgCostPerParcel": avg_cost_per_parcel,
            "highRiskCount": high_risk_count,
        },
        "disruptionCosts": {k: round(v, 2) for k, v in disruption_totals.items()},
        "hints": hints[:4],
        "rows": rows[:8],
    }


def build_economics_dashboard(raw_filters: dict | None = None) -> dict:
    db = get_db()
    _ensure_indexes(db)

    filters = {
        "cycleId": str((raw_filters or {}).get("cycleId") or "").strip(),
        "laneId": str((raw_filters or {}).get("laneId") or "").strip(),
        "facilityId": str((raw_filters or {}).get("facilityId") or "").strip(),
        "horizonDays": _clamp_int((raw_filters or {}).get("horizonDays"), default=14, min_value=1, max_value=60),
    }

    query = {}

    cycle_oid = _to_oid(filters["cycleId"])
    lane_oid = _to_oid(filters["laneId"])
    facility_oid = _to_oid(filters["facilityId"])

    if cycle_oid:
        query["planningCycleId"] = cycle_oid
    else:
        cutoff = utcnow() - timedelta(days=filters["horizonDays"])
        query["$or"] = [{"plannedDepartureAt": {"$gte": cutoff}}, {"createdAt": {"$gte": cutoff}}]

    if lane_oid:
        query["laneId"] = lane_oid

    if facility_oid:
        query["$and"] = query.get("$and", [])
        query["$and"].append(
            {
                "$or": [
                    {"originFacilityId": facility_oid},
                    {"destinationFacilityId": facility_oid},
                ]
            }
        )

    plans = list(
        db.trip_plans.find(query).sort([("plannedDepartureAt", -1), ("createdAt", -1)]).limit(350)
    )

    _attach_plan_refs(db, plans)

    from app.dispatch import services as dispatch_svc

    trip_map = dispatch_svc.get_trips_by_trip_plan_ids([str(p.get("_id")) for p in plans])

    rows = []
    total_cost = 0.0
    total_parcels = 0
    converted_count = 0
    risk_counter = {"LOW": 0, "MEDIUM": 0, "HIGH": 0}

    disruption_totals = {
        "extraTripImpact": 0.0,
        "shortagePenalty": 0.0,
        "recoveryPenalty": 0.0,
        "discrepancyPenalty": 0.0,
        "exceptionPenalty": 0.0,
    }

    lane_agg = {}

    for plan in plans:
        trip = trip_map.get(str(plan.get("_id")))
        if trip:
            converted_count += 1

        estimate = build_trip_cost_estimate(plan, trip=trip)
        components = estimate.get("components") or {}

        total_cost += float(estimate.get("estimatedTripCost") or 0.0)
        parcel_count = int((estimate.get("inputMetrics") or {}).get("parcelCount") or 0)
        total_parcels += parcel_count

        risk = (estimate.get("serviceIndicator") or {}).get("executionRiskLevel") or "LOW"
        risk_counter[risk] = risk_counter.get(risk, 0) + 1

        for key in disruption_totals:
            disruption_totals[key] += float(components.get(key) or 0.0)

        lane_code = ((plan.get("_lane") or {}).get("laneCode") if isinstance(plan.get("_lane"), dict) else None) or "UNRESOLVED"
        lane_item = lane_agg.setdefault(
            lane_code,
            {
                "laneCode": lane_code,
                "proposalCount": 0,
                "totalCost": 0.0,
                "totalParcels": 0,
                "highRiskCount": 0,
                "disruptionCost": 0.0,
            },
        )
        lane_item["proposalCount"] += 1
        lane_item["totalCost"] += float(estimate.get("estimatedTripCost") or 0.0)
        lane_item["totalParcels"] += parcel_count
        lane_item["disruptionCost"] += float(
            components.get("extraTripImpact", 0.0)
            + components.get("shortagePenalty", 0.0)
            + components.get("recoveryPenalty", 0.0)
            + components.get("discrepancyPenalty", 0.0)
            + components.get("exceptionPenalty", 0.0)
        )
        if risk == "HIGH":
            lane_item["highRiskCount"] += 1

        rows.append(
            {
                "tripProposalId": str(plan.get("_id") or ""),
                "cycleId": str(plan.get("planningCycleId") or ""),
                "tripProposalCode": plan.get("tripPlanCode") or "-",
                "tripCode": (trip or {}).get("tripCode"),
                "laneCode": lane_code,
                "originFacilityCode": ((plan.get("_originFacility") or {}).get("facilityCode") if isinstance(plan.get("_originFacility"), dict) else None),
                "destinationFacilityCode": ((plan.get("_destinationFacility") or {}).get("facilityCode") if isinstance(plan.get("_destinationFacility"), dict) else None),
                "serviceStrategy": plan.get("serviceStrategy") or "-",
                "estimatedCost": round(float(estimate.get("estimatedTripCost") or 0.0), 2),
                "costPerParcel": (estimate.get("serviceIndicator") or {}).get("estimatedCostPerParcel"),
                "risk": risk,
                "tradeoffTag": (estimate.get("serviceIndicator") or {}).get("tradeoffTag"),
                "method": estimate.get("costEstimationMethod"),
                "warnings": list(estimate.get("costWarnings") or []),
            }
        )

    rows = sorted(rows, key=lambda item: float(item.get("estimatedCost") or 0.0), reverse=True)

    lane_rows = []
    for lane in lane_agg.values():
        lane_rows.append(
            {
                "laneCode": lane["laneCode"],
                "proposalCount": lane["proposalCount"],
                "totalCost": round(lane["totalCost"], 2),
                "avgCostPerParcel": round(lane["totalCost"] / max(1, lane["totalParcels"]), 2) if lane["totalParcels"] > 0 else None,
                "highRiskCount": lane["highRiskCount"],
                "disruptionCost": round(lane["disruptionCost"], 2),
            }
        )
    lane_rows = sorted(lane_rows, key=lambda item: float(item.get("totalCost") or 0.0), reverse=True)

    hints = []
    total_rows = len(rows)
    if total_rows > 0 and (risk_counter.get("HIGH", 0) / total_rows) >= 0.25:
        hints.append("HIGH service-risk share is elevated. Prioritize shortage and exception-heavy corridors.")

    fallback_rows = sum(1 for r in rows if "HEURISTIC" in str(r.get("method") or "") or "NETWORK" in str(r.get("method") or ""))
    if total_rows > 0 and (fallback_rows / total_rows) >= 0.30:
        hints.append("Many estimates use broad fallback methods. Add lane/facility profiles to improve confidence.")

    if disruption_totals["discrepancyPenalty"] > disruption_totals["shortagePenalty"] and disruption_totals["discrepancyPenalty"] > 0:
        hints.append("Discrepancy-related cost exceeds shortage penalties. Focus on unload reconciliation discipline.")

    if disruption_totals["recoveryPenalty"] > 0 and disruption_totals["recoveryPenalty"] >= 0.2 * max(1.0, total_cost):
        hints.append("Recovery effort cost is a material share of total estimated spend.")

    summary = {
        "proposalCount": total_rows,
        "convertedCount": converted_count,
        "estimatedTotalCost": round(total_cost, 2),
        "avgEstimatedCost": round(total_cost / max(1, total_rows), 2) if total_rows else 0.0,
        "estimatedCostPerParcel": round(total_cost / max(1, total_parcels), 2) if total_parcels > 0 else None,
        "highRiskCount": risk_counter.get("HIGH", 0),
        "mediumRiskCount": risk_counter.get("MEDIUM", 0),
        "lowRiskCount": risk_counter.get("LOW", 0),
    }

    return {
        "filters": filters,
        "summary": summary,
        "disruptionCosts": {k: round(v, 2) for k, v in disruption_totals.items()},
        "tripRows": rows[:80],
        "laneRows": lane_rows[:40],
        "hints": hints[:5],
    }


def list_dashboard_filter_options() -> dict:
    db = get_db()
    cycles = list(
        db.planning_cycles.find({}, {"cycleCode": 1, "planningDate": 1}).sort("planningDate", -1).limit(40)
    )
    lanes = list(
        db.lanes.find({"isActive": True}, {"laneCode": 1, "originFacilityId": 1, "destinationFacilityId": 1})
        .sort("laneCode", 1)
        .limit(500)
    )
    facilities = list(
        db.facilities.find({"isActive": True}, {"facilityCode": 1, "name": 1}).sort("facilityCode", 1).limit(400)
    )
    return {
        "cycles": cycles,
        "lanes": lanes,
        "facilities": facilities,
    }


def list_profile_form_options() -> dict:
    db = get_db()
    return {
        "facilities": list(db.facilities.find({"isActive": True}, {"facilityCode": 1, "name": 1}).sort("facilityCode", 1)),
        "lanes": list(db.lanes.find({"isActive": True}, {"laneCode": 1}).sort("laneCode", 1)),
        "tripPlans": list(db.trip_plans.find({}, {"tripPlanCode": 1}).sort("createdAt", -1).limit(200)),
        "scopeTypes": ["NETWORK", "FACILITY", "LANE", "VEHICLE_TYPE", "TRIP"],
    }


def _normalize_profile_input(data: dict, is_update: bool) -> dict:
    profile_code = str(data.get("profileCode") or "").strip().upper()
    if not profile_code:
        raise ValidationError("Profile code is required.")

    scope_type = str(data.get("scopeType") or "").strip().upper()
    if scope_type not in _SCOPE_TYPES:
        raise ValidationError("Invalid scope type.")

    scope_ref_id = _to_oid(data.get("scopeRefId"))
    scope_ref_code = str(data.get("scopeRefCode") or "").strip().upper() or None

    if scope_type in {"FACILITY", "LANE", "TRIP"} and scope_ref_id is None:
        raise ValidationError(f"{scope_type} scope requires a valid reference ID.")

    if scope_type == "VEHICLE_TYPE" and not scope_ref_code:
        raise ValidationError("VEHICLE_TYPE scope requires a vehicle type code.")

    if scope_type == "NETWORK":
        scope_ref_id = None
        scope_ref_code = None

    if scope_type in {"FACILITY", "LANE", "TRIP"}:
        scope_ref_code = None

    currency = str(data.get("currency") or "").strip().upper() or _DEFAULT_COSTS["currency"]

    doc = {
        "profileCode": profile_code,
        "name": str(data.get("name") or "").strip() or profile_code,
        "scopeType": scope_type,
        "scopeRefId": scope_ref_id,
        "scopeRefCode": scope_ref_code,
        "currency": currency,
        "baseTripCost": _as_non_negative_float(data.get("baseTripCost"), "baseTripCost", _DEFAULT_COSTS["baseTripCost"]),
        "costPerKm": _as_non_negative_float(data.get("costPerKm"), "costPerKm", _DEFAULT_COSTS["costPerKm"]),
        "costPerMin": _as_non_negative_float(data.get("costPerMin"), "costPerMin", _DEFAULT_COSTS["costPerMin"]),
        "costPerParcel": _as_non_negative_float(data.get("costPerParcel"), "costPerParcel", _DEFAULT_COSTS["costPerParcel"]),
        "targetLoadFactor": _as_bounded_float(data.get("targetLoadFactor"), "targetLoadFactor", 0.0, 1.0, _DEFAULT_COSTS["targetLoadFactor"]),
        "underfillPenaltyPerTrip": _as_non_negative_float(
            data.get("underfillPenaltyPerTrip"), "underfillPenaltyPerTrip", _DEFAULT_COSTS["underfillPenaltyPerTrip"]
        ),
        "shortagePenaltyCost": _as_non_negative_float(
            data.get("shortagePenaltyCost"), "shortagePenaltyCost", _DEFAULT_COSTS["shortagePenaltyCost"]
        ),
        "delayPenaltyPerHour": _as_non_negative_float(
            data.get("delayPenaltyPerHour"), "delayPenaltyPerHour", _DEFAULT_COSTS["delayPenaltyPerHour"]
        ),
        "discrepancyPenaltyCost": _as_non_negative_float(
            data.get("discrepancyPenaltyCost"), "discrepancyPenaltyCost", _DEFAULT_COSTS["discrepancyPenaltyCost"]
        ),
        "exceptionPenaltyCost": _as_non_negative_float(
            data.get("exceptionPenaltyCost"), "exceptionPenaltyCost", _DEFAULT_COSTS["exceptionPenaltyCost"]
        ),
        "recoveryActionUnitCost": _as_non_negative_float(
            data.get("recoveryActionUnitCost"), "recoveryActionUnitCost", _DEFAULT_COSTS["recoveryActionUnitCost"]
        ),
        "extraTripMultiplier": _as_non_negative_float(
            data.get("extraTripMultiplier"), "extraTripMultiplier", _DEFAULT_COSTS["extraTripMultiplier"]
        ),
        "notes": str(data.get("notes") or "").strip() or None,
        "isActive": bool(data.get("isActive", True)),
    }

    if not is_update and scope_type == "TRIP" and doc["scopeRefId"] is None:
        raise ValidationError("Trip scope must reference a trip plan or trip.")

    return doc


def _resolve_best_cost_profile(db, plan: dict, trip: dict | None, lane: dict | None) -> tuple[dict | None, str, list[str]]:
    candidates = []

    if trip and trip.get("_id"):
        candidates.append(("TRIP", trip.get("_id"), None, "COST_PROFILE_TRIP"))
    if plan.get("_id"):
        candidates.append(("TRIP", plan.get("_id"), None, "COST_PROFILE_TRIP"))
    if plan.get("laneId"):
        candidates.append(("LANE", plan.get("laneId"), None, "COST_PROFILE_LANE"))
    if plan.get("originFacilityId"):
        candidates.append(("FACILITY", plan.get("originFacilityId"), None, "COST_PROFILE_FACILITY"))

    vehicle_type = str((trip or {}).get("vehicleTypeName") or plan.get("vehicleTypeName") or "").strip().upper()
    if vehicle_type:
        candidates.append(("VEHICLE_TYPE", None, vehicle_type, "COST_PROFILE_VEHICLE_TYPE"))

    candidates.append(("NETWORK", None, None, "COST_PROFILE_NETWORK"))

    for scope_type, scope_ref_id, scope_ref_code, method in candidates:
        query = {"scopeType": scope_type, "isActive": True}
        if scope_type in {"FACILITY", "LANE", "TRIP"}:
            query["scopeRefId"] = scope_ref_id
        if scope_type == "VEHICLE_TYPE":
            query["scopeRefCode"] = scope_ref_code

        profile = db.cost_profiles.find_one(query, sort=[("updatedAt", -1)])
        if profile:
            hints = []
            if method == "COST_PROFILE_NETWORK":
                hints.append("Using network-level profile; add lane/facility profile for higher precision.")
            return profile, method, hints

    return None, "HEURISTIC_BASELINE", ["No active cost profile matched. Heuristic baseline model applied."]


def _derive_input_metrics(plan: dict, trip: dict | None, lane: dict | None) -> tuple[dict, list[str]]:
    hints = []

    distance_km = _to_float((lane or {}).get("defaultDistanceKm"))
    if distance_km is None or distance_km <= 0:
        distance_km = 120.0
        hints.append("Distance fallback used (120 km) due to missing lane defaultDistanceKm.")

    duration_min = _to_float((lane or {}).get("defaultDurationMin"))
    if duration_min is None or duration_min <= 0:
        duration_min = _scheduled_duration_minutes(plan)
        if duration_min is None:
            duration_min = 180.0
            hints.append("Duration fallback used (180 min) due to missing lane/schedule data.")
        else:
            hints.append("Duration derived from planned departure/arrival because lane defaultDurationMin is missing.")

    parcel_count = (
        _to_int((trip or {}).get("actualParcelCount"))
        or _to_int(plan.get("plannedParcelCount"))
        or 0
    )
    if parcel_count <= 0:
        parcel_count = 1
        hints.append("Parcel count fallback used (1) because planned/actual counts are unavailable.")

    load_factor = _to_float(plan.get("targetLoadFactor"))
    if load_factor is None:
        load_factor = _to_float((lane or {}).get("defaultMinLoadFactor"))
    if load_factor is None:
        load_factor = 0.80
        hints.append("Load factor fallback used (0.80) due to missing planning and lane values.")

    vehicle_type_name = str((trip or {}).get("vehicleTypeName") or plan.get("vehicleTypeName") or "").strip() or None

    return {
        "distanceKm": max(1.0, float(distance_km)),
        "durationMin": max(1.0, float(duration_min)),
        "parcelCount": max(0, int(parcel_count)),
        "loadFactor": min(1.2, max(0.1, float(load_factor))),
        "vehicleTypeName": vehicle_type_name,
    }, hints


def _derive_disruption_flags(db, plan: dict, trip: dict | None, feedback_row: dict | None) -> dict:
    feedback = feedback_row or {}

    shortage_flag = bool(feedback.get("hasShortageIssue")) or str(plan.get("vehiclePlanningStatus") or "") == "SHORTAGE"
    discrepancy_flag = bool(feedback.get("hasReconciliationIssue"))
    exception_heavy = str(feedback.get("executionOutcomeStatus") or "") == "EXCEPTION_HEAVY"

    delay_minutes = _to_float(feedback.get("arrivalDelayMinutes")) or 0.0
    delay_issue = bool(feedback.get("hasDelayIssue")) or delay_minutes > 0
    if delay_issue and delay_minutes <= 0:
        delay_minutes = 60.0

    trip_oid = (trip or {}).get("_id")
    plan_oid = plan.get("_id")

    exception_count = 0
    if trip_oid:
        exception_count = db.exception_cases.count_documents({"tripId": trip_oid, "status": {"$ne": "RESOLVED"}})
        exception_heavy = exception_heavy or exception_count >= 2

    recovery_query = {"status": {"$nin": ["CANCELLED", "EXPIRED"]}}
    refs = []
    if trip_oid:
        refs.append({"tripId": trip_oid})
    if plan_oid:
        refs.append({"tripPlanId": plan_oid})
    if plan.get("laneId"):
        refs.append({"laneId": plan.get("laneId")})
    if refs:
        recovery_query["$or"] = refs
        recovery_action_count = db.recovery_actions.count_documents(recovery_query)
    else:
        recovery_action_count = 0

    extra_trip_flag = shortage_flag and not trip_oid

    return {
        "shortageFlag": shortage_flag,
        "delayMinutes": round(float(delay_minutes), 1),
        "discrepancyFlag": discrepancy_flag,
        "exceptionHeavyFlag": bool(exception_heavy),
        "recoveryActionCount": int(recovery_action_count),
        "extraTripFlag": bool(extra_trip_flag),
        "openExceptionCount": int(exception_count),
    }


def _derive_service_risk_level(penalties: dict) -> str:
    if penalties.get("shortageFlag") or penalties.get("exceptionHeavyFlag"):
        return "HIGH"
    if penalties.get("discrepancyFlag") or float(penalties.get("delayMinutes") or 0) > 45:
        return "MEDIUM"
    return "LOW"


def _derive_tradeoff_tag(estimated_cost: float, cost_per_parcel: float | None, risk_level: str) -> str:
    if risk_level == "HIGH" and estimated_cost >= 900:
        return "COSTLY_AND_RISKY"
    if risk_level == "HIGH":
        return "RISK_BIASED"
    if (cost_per_parcel or 0) >= 6.5:
        return "COST_HEAVY"
    return "BALANCED"


def _upsert_cost_snapshot(db, plan: dict, trip: dict | None, estimate: dict) -> None:
    trip_plan_id = plan.get("_id")
    trip_id = (trip or {}).get("_id")
    if not trip_plan_id:
        return

    doc = {
        "planRunId": plan.get("planningCycleId"),
        "tripProposalId": trip_plan_id,
        "tripId": trip_id,
        "laneId": plan.get("laneId"),
        "estimatedTripCost": estimate.get("estimatedTripCost"),
        "currency": estimate.get("currency"),
        "costEstimationMethod": estimate.get("costEstimationMethod"),
        "costWarnings": list(estimate.get("costWarnings") or []),
        "components": dict(estimate.get("components") or {}),
        "serviceIndicator": dict(estimate.get("serviceIndicator") or {}),
        "estimatedAt": estimate.get("estimatedAt") or utcnow(),
        "updatedAt": utcnow(),
    }

    if trip_id:
        existing = db.cost_estimate_snapshots.find_one({"tripProposalId": trip_plan_id, "tripId": trip_id}, {"_id": 1})
    else:
        existing = db.cost_estimate_snapshots.find_one({"tripProposalId": trip_plan_id, "tripId": None}, {"_id": 1})

    if existing:
        db.cost_estimate_snapshots.update_one({"_id": existing["_id"]}, {"$set": doc})
    else:
        db.cost_estimate_snapshots.insert_one(doc)


def _attach_profile_refs(profiles: list[dict]) -> None:
    if not profiles:
        return

    db = get_db()
    lane_ids = {p.get("scopeRefId") for p in profiles if p.get("scopeType") == "LANE" and p.get("scopeRefId")}
    facility_ids = {p.get("scopeRefId") for p in profiles if p.get("scopeType") == "FACILITY" and p.get("scopeRefId")}
    trip_ids = {p.get("scopeRefId") for p in profiles if p.get("scopeType") == "TRIP" and p.get("scopeRefId")}

    lanes = {
        item["_id"]: item
        for item in db.lanes.find({"_id": {"$in": list(lane_ids)}}, {"laneCode": 1})
    } if lane_ids else {}

    facilities = {
        item["_id"]: item
        for item in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
    } if facility_ids else {}

    trip_plans = {
        item["_id"]: item
        for item in db.trip_plans.find({"_id": {"$in": list(trip_ids)}}, {"tripPlanCode": 1})
    } if trip_ids else {}

    trips = {
        item["_id"]: item
        for item in db.trips.find({"_id": {"$in": list(trip_ids)}}, {"tripCode": 1})
    } if trip_ids else {}

    for profile in profiles:
        scope = profile.get("scopeType")
        if scope == "LANE":
            profile["_scopeRef"] = lanes.get(profile.get("scopeRefId"))
        elif scope == "FACILITY":
            profile["_scopeRef"] = facilities.get(profile.get("scopeRefId"))
        elif scope == "TRIP":
            profile["_scopeRef"] = trips.get(profile.get("scopeRefId")) or trip_plans.get(profile.get("scopeRefId"))


def _attach_plan_refs(db, plans: list[dict]) -> None:
    if not plans:
        return

    lane_ids = {p.get("laneId") for p in plans if p.get("laneId")}
    origin_ids = {p.get("originFacilityId") for p in plans if p.get("originFacilityId")}
    destination_ids = {p.get("destinationFacilityId") for p in plans if p.get("destinationFacilityId")}
    facility_ids = origin_ids | destination_ids

    lanes = {
        item["_id"]: item
        for item in db.lanes.find({"_id": {"$in": list(lane_ids)}}, {"laneCode": 1, "laneType": 1})
    } if lane_ids else {}

    facilities = {
        item["_id"]: item
        for item in db.facilities.find({"_id": {"$in": list(facility_ids)}}, {"facilityCode": 1, "name": 1})
    } if facility_ids else {}

    for plan in plans:
        plan["_lane"] = lanes.get(plan.get("laneId"))
        plan["_originFacility"] = facilities.get(plan.get("originFacilityId"))
        plan["_destinationFacility"] = facilities.get(plan.get("destinationFacilityId"))


def _load_lane_for_plan(db, plan: dict) -> dict | None:
    lane_id = plan.get("laneId")
    if not lane_id:
        return None
    return db.lanes.find_one(
        {"_id": lane_id},
        {
            "laneCode": 1,
            "defaultDistanceKm": 1,
            "defaultDurationMin": 1,
            "defaultMinLoadFactor": 1,
        },
    )


def _scheduled_duration_minutes(plan: dict) -> float | None:
    dep = plan.get("plannedDepartureAt")
    arr = plan.get("plannedArrivalAt")
    if not dep or not arr:
        return None
    try:
        minutes = (arr - dep).total_seconds() / 60.0
    except Exception:  # pragma: no cover - defensive conversion only
        return None
    return minutes if minutes > 0 else None


def _as_non_negative_float(raw, field_name: str, default_value: float) -> float:
    if raw is None or raw == "":
        return float(default_value)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValidationError(f"{field_name} must be numeric.")
    if value < 0:
        raise ValidationError(f"{field_name} cannot be negative.")
    return float(value)


def _as_bounded_float(raw, field_name: str, minimum: float, maximum: float, default_value: float) -> float:
    if raw is None or raw == "":
        return float(default_value)
    try:
        value = float(raw)
    except (TypeError, ValueError):
        raise ValidationError(f"{field_name} must be numeric.")
    if value < minimum or value > maximum:
        raise ValidationError(f"{field_name} must be between {minimum} and {maximum}.")
    return float(value)


def _clamp_int(raw, default: int, min_value: int, max_value: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    return max(min_value, min(max_value, value))


def _to_oid(raw) -> ObjectId | None:
    if isinstance(raw, ObjectId):
        return raw
    if not raw:
        return None
    try:
        return ObjectId(str(raw))
    except (InvalidId, TypeError):
        return None


def _to_float(raw) -> float | None:
    if raw is None or raw == "":
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _to_int(raw) -> int | None:
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _ensure_indexes(db) -> None:
    models.ensure_indexes(db)

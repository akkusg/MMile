from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.common.validators import ValidationError
from app.economics import services as economics_svc


economics_bp = Blueprint("economics", __name__, template_folder="templates")


@economics_bp.route("/")
def index():
    filters = {
        "cycleId": (request.args.get("cycleId") or "").strip(),
        "laneId": (request.args.get("laneId") or "").strip(),
        "facilityId": (request.args.get("facilityId") or "").strip(),
        "horizonDays": (request.args.get("horizonDays") or "14").strip(),
    }

    dashboard = economics_svc.build_economics_dashboard(filters)
    options = economics_svc.list_dashboard_filter_options()

    return render_template(
        "economics/index.html",
        dashboard=dashboard,
        options=options,
    )


@economics_bp.route("/cost-profiles/")
def cost_profile_list():
    include_inactive = request.args.get("includeInactive") == "1"
    scope_type = (request.args.get("scopeType") or "").strip().upper() or None

    profiles = economics_svc.list_cost_profiles(include_inactive=include_inactive, scope_type=scope_type)

    return render_template(
        "economics/cost_profiles/list.html",
        profiles=profiles,
        include_inactive=include_inactive,
        scope_type=scope_type or "",
        scope_types=["NETWORK", "FACILITY", "LANE", "VEHICLE_TYPE", "TRIP"],
    )


@economics_bp.route("/cost-profiles/new", methods=["GET", "POST"])
def cost_profile_new():
    options = economics_svc.list_profile_form_options()
    form_data = {
        "scopeType": "NETWORK",
        "currency": "RON",
        "targetLoadFactor": "0.80",
        "extraTripMultiplier": "1.55",
        "isActive": True,
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        try:
            profile_id = economics_svc.create_cost_profile(form_data)
            flash("Cost profile created.", "success")
            return redirect(url_for("economics.cost_profile_edit", profile_id=profile_id))
        except ValidationError as exc:
            flash(str(exc), "danger")

    return render_template(
        "economics/cost_profiles/form.html",
        profile=None,
        form_data=form_data,
        options=options,
        action_url=url_for("economics.cost_profile_new"),
    )


@economics_bp.route("/cost-profiles/<profile_id>/edit", methods=["GET", "POST"])
def cost_profile_edit(profile_id):
    profile = economics_svc.get_cost_profile(profile_id)
    if profile is None:
        flash("Cost profile not found.", "warning")
        return redirect(url_for("economics.cost_profile_list"))

    options = economics_svc.list_profile_form_options()

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        try:
            economics_svc.update_cost_profile(profile_id, form_data)
            flash("Cost profile updated.", "success")
            return redirect(url_for("economics.cost_profile_edit", profile_id=profile_id))
        except ValidationError as exc:
            flash(str(exc), "danger")
    else:
        form_data = {
            "profileCode": profile.get("profileCode") or "",
            "name": profile.get("name") or "",
            "scopeType": profile.get("scopeType") or "NETWORK",
            "scopeRefId": str(profile.get("scopeRefId") or ""),
            "scopeRefCode": profile.get("scopeRefCode") or "",
            "currency": profile.get("currency") or "RON",
            "baseTripCost": profile.get("baseTripCost") if profile.get("baseTripCost") is not None else "",
            "costPerKm": profile.get("costPerKm") if profile.get("costPerKm") is not None else "",
            "costPerMin": profile.get("costPerMin") if profile.get("costPerMin") is not None else "",
            "costPerParcel": profile.get("costPerParcel") if profile.get("costPerParcel") is not None else "",
            "targetLoadFactor": profile.get("targetLoadFactor") if profile.get("targetLoadFactor") is not None else "",
            "underfillPenaltyPerTrip": profile.get("underfillPenaltyPerTrip") if profile.get("underfillPenaltyPerTrip") is not None else "",
            "shortagePenaltyCost": profile.get("shortagePenaltyCost") if profile.get("shortagePenaltyCost") is not None else "",
            "delayPenaltyPerHour": profile.get("delayPenaltyPerHour") if profile.get("delayPenaltyPerHour") is not None else "",
            "discrepancyPenaltyCost": profile.get("discrepancyPenaltyCost") if profile.get("discrepancyPenaltyCost") is not None else "",
            "exceptionPenaltyCost": profile.get("exceptionPenaltyCost") if profile.get("exceptionPenaltyCost") is not None else "",
            "recoveryActionUnitCost": profile.get("recoveryActionUnitCost") if profile.get("recoveryActionUnitCost") is not None else "",
            "extraTripMultiplier": profile.get("extraTripMultiplier") if profile.get("extraTripMultiplier") is not None else "",
            "notes": profile.get("notes") or "",
            "isActive": bool(profile.get("isActive", True)),
        }

    return render_template(
        "economics/cost_profiles/form.html",
        profile=profile,
        form_data=form_data,
        options=options,
        action_url=url_for("economics.cost_profile_edit", profile_id=profile_id),
    )


@economics_bp.route("/cost-profiles/<profile_id>/delete", methods=["POST"])
def cost_profile_delete(profile_id):
    try:
        economics_svc.delete_cost_profile(profile_id)
        flash("Cost profile deleted.", "success")
    except ValidationError as exc:
        flash(str(exc), "danger")
    return redirect(url_for("economics.cost_profile_list"))

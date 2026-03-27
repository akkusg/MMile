from flask import Blueprint, render_template, request, redirect, url_for, flash

from . import services as network_svc
from . import lane_services as lane_svc
from app.economics import services as economics_svc
from app.common.validators import ValidationError
from app.common.enums import FacilityType, LaneType, SorterScanningMode

network_bp = Blueprint("network", __name__, template_folder="templates")

_FACILITY_TYPES = list(FacilityType)
_LANE_TYPES = list(LaneType)
_SORTER_SCANNING_MODES = [mode.value for mode in SorterScanningMode]


@network_bp.route("/")
def index():
    return redirect(url_for("network.facility_list"))


# ──────────────────────────────────────────────────────────────
# Facility list
# ──────────────────────────────────────────────────────────────

@network_bp.route("/facilities/")
def facility_list():
    show_inactive = request.args.get("show_inactive") == "1"
    facilities = network_svc.list_facilities(show_inactive=show_inactive)
    return render_template(
        "network/facilities/list.html",
        facilities=facilities,
        show_inactive=show_inactive,
    )


# ──────────────────────────────────────────────────────────────
# Create facility
# ──────────────────────────────────────────────────────────────

@network_bp.route("/facilities/new", methods=["GET", "POST"])
def facility_new():
    form_data = {}

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        form_data["hasAutomatedSorter"] = "hasAutomatedSorter" in request.form
        form_data["sorterSupportsBarcode"] = "sorterSupportsBarcode" in request.form
        form_data["sorterSupportsQrCode"] = "sorterSupportsQrCode" in request.form
        form_data["sorterIsActive"] = "sorterIsActive" in request.form
        try:
            facility_id = network_svc.create_facility(form_data)
            flash("Facility created successfully.", "success")
            return redirect(url_for("network.facility_detail", facility_id=facility_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "network/facilities/form.html",
        facility=None,
        form_data=form_data,
        facility_types=_FACILITY_TYPES,
        sorter_scanning_modes=_SORTER_SCANNING_MODES,
        action_url=url_for("network.facility_new"),
    )


# ──────────────────────────────────────────────────────────────
# Facility detail
# ──────────────────────────────────────────────────────────────

@network_bp.route("/facilities/<facility_id>")
def facility_detail(facility_id):
    facility = network_svc.get_facility(facility_id)
    if facility is None:
        flash("Facility not found.", "warning")
        return redirect(url_for("network.facility_list"))
    from app.recovery_actions import services as recovery_svc

    recovery_actions = recovery_svc.list_recovery_actions(
        facility_id=facility_id,
        open_only=True,
        sort_by="updatedAt",
        sort_dir="desc",
        limit=8,
    )
    return render_template("network/facilities/detail.html", facility=facility, recovery_actions=recovery_actions)


# ──────────────────────────────────────────────────────────────
# Edit facility
# ──────────────────────────────────────────────────────────────

@network_bp.route("/facilities/<facility_id>/edit", methods=["GET", "POST"])
def facility_edit(facility_id):
    facility = network_svc.get_facility(facility_id)
    if facility is None:
        flash("Facility not found.", "warning")
        return redirect(url_for("network.facility_list"))

    form_data = dict(facility)  # pre-populate with current values on GET

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"] = "isActive" in request.form
        form_data["hasAutomatedSorter"] = "hasAutomatedSorter" in request.form
        form_data["sorterSupportsBarcode"] = "sorterSupportsBarcode" in request.form
        form_data["sorterSupportsQrCode"] = "sorterSupportsQrCode" in request.form
        form_data["sorterIsActive"] = "sorterIsActive" in request.form
        try:
            network_svc.update_facility(facility_id, form_data)
            flash("Facility updated successfully.", "success")
            return redirect(url_for("network.facility_detail", facility_id=facility_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "network/facilities/form.html",
        facility=facility,
        form_data=form_data,
        facility_types=_FACILITY_TYPES,
        sorter_scanning_modes=_SORTER_SCANNING_MODES,
        action_url=url_for("network.facility_edit", facility_id=facility_id),
    )


# ──────────────────────────────────────────────────────────────
# Lane list
# ──────────────────────────────────────────────────────────────

@network_bp.route("/lanes/")
def lane_list():
    show_inactive = request.args.get("show_inactive") == "1"
    lanes = lane_svc.list_lanes(show_inactive=show_inactive)
    return render_template(
        "network/lanes/list.html",
        lanes=lanes,
        show_inactive=show_inactive,
    )


# ──────────────────────────────────────────────────────────────
# Create lane
# ──────────────────────────────────────────────────────────────

@network_bp.route("/lanes/new", methods=["GET", "POST"])
def lane_new():
    active_facilities = network_svc.list_facilities(show_inactive=False)
    form_data = {}

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"]                  = "isActive" in request.form
        form_data["supportsPremiumProtection"] = "supportsPremiumProtection" in request.form
        form_data["supportsReroute"]           = "supportsReroute" in request.form
        try:
            lane_id = lane_svc.create_lane(form_data)
            flash("Lane created successfully.", "success")
            return redirect(url_for("network.lane_detail", lane_id=lane_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "network/lanes/form.html",
        lane=None,
        form_data=form_data,
        lane_types=_LANE_TYPES,
        facilities=active_facilities,
        action_url=url_for("network.lane_new"),
    )


# ──────────────────────────────────────────────────────────────
# Lane detail
# ──────────────────────────────────────────────────────────────

@network_bp.route("/lanes/<lane_id>")
def lane_detail(lane_id):
    lane = lane_svc.get_lane(lane_id)
    if lane is None:
        flash("Lane not found.", "warning")
        return redirect(url_for("network.lane_list"))
    from app.planning import services as planning_svc
    from app.recovery_actions import services as recovery_svc

    lane_feedback_hints = planning_svc.get_lane_feedback_hints(lane_id)
    lane_economics = economics_svc.build_lane_economics_snapshot(lane_id)
    recovery_actions = recovery_svc.list_recovery_actions(
        lane_id=lane_id,
        open_only=True,
        sort_by="updatedAt",
        sort_dir="desc",
        limit=8,
    )
    return render_template(
        "network/lanes/detail.html",
        lane=lane,
        lane_feedback_hints=lane_feedback_hints,
        lane_economics=lane_economics,
        recovery_actions=recovery_actions,
    )


# ──────────────────────────────────────────────────────────────
# Edit lane
# ──────────────────────────────────────────────────────────────

@network_bp.route("/lanes/<lane_id>/edit", methods=["GET", "POST"])
def lane_edit(lane_id):
    lane = lane_svc.get_lane(lane_id)
    if lane is None:
        flash("Lane not found.", "warning")
        return redirect(url_for("network.lane_list"))

    active_facilities = network_svc.list_facilities(show_inactive=False)
    form_data = dict(lane)  # pre-populate on GET
    # Store facility IDs as strings so the template can match them in <option> values.
    form_data["originFacilityId"]      = str(lane.get("originFacilityId", ""))
    form_data["destinationFacilityId"] = str(lane.get("destinationFacilityId", ""))

    if request.method == "POST":
        form_data = request.form.to_dict()
        form_data["isActive"]                  = "isActive" in request.form
        form_data["supportsPremiumProtection"] = "supportsPremiumProtection" in request.form
        form_data["supportsReroute"]           = "supportsReroute" in request.form
        try:
            lane_svc.update_lane(lane_id, form_data)
            flash("Lane updated successfully.", "success")
            return redirect(url_for("network.lane_detail", lane_id=lane_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "network/lanes/form.html",
        lane=lane,
        form_data=form_data,
        lane_types=_LANE_TYPES,
        facilities=active_facilities,
        action_url=url_for("network.lane_edit", lane_id=lane_id),
    )


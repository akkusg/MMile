from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.common.enums import VehicleOwnershipType, VehicleStatus, VehicleType
from app.common.validators import ValidationError
from app.network import services as facility_svc
from app.vehicles import services as vehicle_svc

vehicles_bp = Blueprint("vehicles", __name__, template_folder="templates")

_VEHICLE_TYPES = list(VehicleType)
_STATUSES = list(VehicleStatus)
_OWNERSHIP_TYPES = list(VehicleOwnershipType)


@vehicles_bp.route("/")
def index():
    return redirect(url_for("vehicles.vehicle_list"))


@vehicles_bp.route("/vehicles/")
def vehicle_list():
    filters = {
        "vehicleType": request.args.get("vehicleType", "").strip(),
        "status": request.args.get("status", "").strip(),
        "ownershipType": request.args.get("ownershipType", "").strip(),
        "currentFacilityId": request.args.get("currentFacilityId", "").strip(),
        "supportsLinehaul": request.args.get("supportsLinehaul", "").strip(),
        "supportsFeeder": request.args.get("supportsFeeder", "").strip(),
        "adrCertified": request.args.get("adrCertified", "").strip(),
        "isActive": request.args.get("isActive", "").strip(),
    }

    sort_by = request.args.get("sortBy", "vehicleCode").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    vehicles = vehicle_svc.list_vehicles(
        vehicle_type=filters["vehicleType"] or None,
        status=filters["status"] or None,
        ownership_type=filters["ownershipType"] or None,
        current_facility_id=filters["currentFacilityId"] or None,
        supports_linehaul=_parse_bool_filter(filters["supportsLinehaul"]),
        supports_feeder=_parse_bool_filter(filters["supportsFeeder"]),
        adr_certified=_parse_bool_filter(filters["adrCertified"]),
        is_active=_parse_bool_filter(filters["isActive"]),
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    summary = vehicle_svc.get_vehicle_summary()
    active_facilities = facility_svc.list_facilities(show_inactive=False)

    return render_template(
        "vehicles/list.html",
        vehicles=vehicles,
        summary=summary,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        vehicle_types=_VEHICLE_TYPES,
        statuses=_STATUSES,
        ownership_types=_OWNERSHIP_TYPES,
        active_facilities=active_facilities,
    )


@vehicles_bp.route("/vehicles/new", methods=["GET", "POST"])
def vehicle_new():
    active_facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "status": VehicleStatus.AVAILABLE.value,
        "ownershipType": VehicleOwnershipType.OWNED.value,
        "isActive": True,
    }

    if request.method == "POST":
        form_data = _form_to_data(request)
        try:
            vehicle_id = vehicle_svc.create_vehicle(form_data)
            flash("Vehicle created.", "success")
            return redirect(url_for("vehicles.vehicle_detail", vehicle_id=vehicle_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "vehicles/form.html",
        vehicle=None,
        form_data=form_data,
        vehicle_types=_VEHICLE_TYPES,
        statuses=_STATUSES,
        ownership_types=_OWNERSHIP_TYPES,
        active_facilities=active_facilities,
        action_url=url_for("vehicles.vehicle_new"),
    )


@vehicles_bp.route("/vehicles/<vehicle_id>")
def vehicle_detail(vehicle_id):
    vehicle = vehicle_svc.get_vehicle(vehicle_id)
    if vehicle is None:
        flash("Vehicle not found.", "warning")
        return redirect(url_for("vehicles.vehicle_list"))

    linked_trips = vehicle_svc.list_linked_trips(vehicle.get("vehicleCode", ""), limit=12)

    return render_template(
        "vehicles/detail.html",
        vehicle=vehicle,
        linked_trips=linked_trips,
    )


@vehicles_bp.route("/vehicles/<vehicle_id>/edit", methods=["GET", "POST"])
def vehicle_edit(vehicle_id):
    vehicle = vehicle_svc.get_vehicle(vehicle_id)
    if vehicle is None:
        flash("Vehicle not found.", "warning")
        return redirect(url_for("vehicles.vehicle_list"))

    active_facilities = facility_svc.list_facilities(show_inactive=False)

    if request.method == "POST":
        form_data = _form_to_data(request)
        try:
            vehicle_svc.update_vehicle(vehicle_id, form_data)
            flash("Vehicle updated.", "success")
            return redirect(url_for("vehicles.vehicle_detail", vehicle_id=vehicle_id))
        except ValidationError as e:
            flash(str(e), "danger")
    else:
        form_data = dict(vehicle)
        form_data["homeFacilityId"] = str(vehicle.get("homeFacilityId") or "")
        form_data["currentFacilityId"] = str(vehicle.get("currentFacilityId") or "")
        form_data["allowedAdrClasses"] = ", ".join(vehicle.get("allowedAdrClasses") or [])

    return render_template(
        "vehicles/form.html",
        vehicle=vehicle,
        form_data=form_data,
        vehicle_types=_VEHICLE_TYPES,
        statuses=_STATUSES,
        ownership_types=_OWNERSHIP_TYPES,
        active_facilities=active_facilities,
        action_url=url_for("vehicles.vehicle_edit", vehicle_id=vehicle_id),
    )


def _form_to_data(req):
    data = req.form.to_dict()
    data["adrCertified"] = "adrCertified" in req.form
    data["supportsLinehaul"] = "supportsLinehaul" in req.form
    data["supportsFeeder"] = "supportsFeeder" in req.form
    data["isActive"] = "isActive" in req.form
    return data


def _parse_bool_filter(raw: str) -> bool | None:
    val = (raw or "").strip().lower()
    if val == "":
        return None
    if val in ("1", "true", "yes"):
        return True
    if val in ("0", "false", "no"):
        return False
    return None

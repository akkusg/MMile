from flask import Blueprint, flash, redirect, render_template, request, url_for

from app.common.enums import (
    ShipmentPackingGroup,
    ShipmentServicePriority,
    ShipmentTransportProfileStatus,
)
from app.common.validators import ValidationError
from app.network import services as facility_svc
from app.shipments import services as shipment_svc

shipments_bp = Blueprint("shipments", __name__, template_folder="templates")

_SERVICE_PRIORITIES = list(ShipmentServicePriority)
_TRANSPORT_PROFILE_STATUSES = list(ShipmentTransportProfileStatus)
_PACKING_GROUPS = list(ShipmentPackingGroup)


@shipments_bp.route("/")
def shipment_list():
    filters = {
        "servicePriority": request.args.get("servicePriority", "").strip(),
        "isAdr": request.args.get("isAdr", "").strip(),
        "transportProfileStatus": request.args.get("transportProfileStatus", "").strip(),
        "requiresDedicatedVehicle": request.args.get("requiresDedicatedVehicle", "").strip(),
        "originFacilityId": request.args.get("originFacilityId", "").strip(),
        "destinationFacilityId": request.args.get("destinationFacilityId", "").strip(),
    }

    sort_by = request.args.get("sortBy", "shipmentNo").strip()
    sort_dir = request.args.get("sortDir", "asc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "asc"

    shipments = shipment_svc.list_shipments(
        service_priority=filters["servicePriority"] or None,
        is_adr=_parse_bool_filter(filters["isAdr"]),
        transport_profile_status=filters["transportProfileStatus"] or None,
        requires_dedicated=_parse_bool_filter(filters["requiresDedicatedVehicle"]),
        origin_facility_id=filters["originFacilityId"] or None,
        destination_facility_id=filters["destinationFacilityId"] or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    summary = shipment_svc.get_shipment_summary()
    active_facilities = facility_svc.list_facilities(show_inactive=False)

    return render_template(
        "shipments/list.html",
        shipments=shipments,
        summary=summary,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        service_priorities=_SERVICE_PRIORITIES,
        transport_profile_statuses=_TRANSPORT_PROFILE_STATUSES,
        active_facilities=active_facilities,
    )


@shipments_bp.route("/new", methods=["GET", "POST"])
def shipment_new():
    active_facilities = facility_svc.list_facilities(show_inactive=False)
    form_data = {
        "servicePriority": ShipmentServicePriority.STANDARD.value,
        "transportProfileStatus": ShipmentTransportProfileStatus.NORMAL.value,
        "status": "IN_NETWORK",
    }

    if request.method == "POST":
        form_data = _form_to_data(request)
        try:
            shipment_id = shipment_svc.create_shipment(form_data)
            flash("Shipment created.", "success")
            return redirect(url_for("shipments.shipment_detail", shipment_id=shipment_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "shipments/form.html",
        shipment=None,
        form_data=form_data,
        service_priorities=_SERVICE_PRIORITIES,
        transport_profile_statuses=_TRANSPORT_PROFILE_STATUSES,
        packing_groups=_PACKING_GROUPS,
        active_facilities=active_facilities,
        action_url=url_for("shipments.shipment_new"),
    )


@shipments_bp.route("/<shipment_id>")
def shipment_detail(shipment_id):
    shipment = shipment_svc.get_shipment(shipment_id)
    if shipment is None:
        flash("Shipment not found.", "warning")
        return redirect(url_for("shipments.shipment_list"))
    return render_template("shipments/detail.html", shipment=shipment)


@shipments_bp.route("/<shipment_id>/edit", methods=["GET", "POST"])
def shipment_edit(shipment_id):
    shipment = shipment_svc.get_shipment(shipment_id)
    if shipment is None:
        flash("Shipment not found.", "warning")
        return redirect(url_for("shipments.shipment_list"))

    active_facilities = facility_svc.list_facilities(show_inactive=False)

    if request.method == "POST":
        form_data = _form_to_data(request)
        try:
            shipment_svc.update_shipment(shipment_id, form_data)
            flash("Shipment updated.", "success")
            return redirect(url_for("shipments.shipment_detail", shipment_id=shipment_id))
        except ValidationError as e:
            flash(str(e), "danger")
    else:
        form_data = dict(shipment)
        form_data["originFacilityId"] = str(shipment.get("originFacilityId") or "")
        form_data["destinationFacilityId"] = str(shipment.get("destinationFacilityId") or "")
        form_data["subsidiaryRiskClasses"] = ", ".join(shipment.get("subsidiaryRiskClasses") or [])

    return render_template(
        "shipments/form.html",
        shipment=shipment,
        form_data=form_data,
        service_priorities=_SERVICE_PRIORITIES,
        transport_profile_statuses=_TRANSPORT_PROFILE_STATUSES,
        packing_groups=_PACKING_GROUPS,
        active_facilities=active_facilities,
        action_url=url_for("shipments.shipment_edit", shipment_id=shipment_id),
    )


def _form_to_data(req):
    data = req.form.to_dict()
    data["isAdr"] = "isAdr" in req.form
    data["limitedQuantityFlag"] = "limitedQuantityFlag" in req.form
    data["exceptedQuantityFlag"] = "exceptedQuantityFlag" in req.form
    data["requiresSegregation"] = "requiresSegregation" in req.form
    data["requiresDedicatedVehicle"] = "requiresDedicatedVehicle" in req.form
    return data


def _parse_bool_filter(raw: str) -> bool | None:
    v = (raw or "").strip().lower()
    if v == "":
        return None
    if v in ("1", "true", "yes"):
        return True
    if v in ("0", "false", "no"):
        return False
    return None

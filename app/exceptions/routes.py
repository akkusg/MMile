from datetime import datetime

from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.exceptions import services as exc_svc
from app.common.validators import ValidationError
from app.common.enums import (
    ExceptionCaseType,
    ExceptionSeverity,
    ExceptionState,
    DetectedByType,
)
from app.network import services as facility_svc
from app.dispatch import services as dispatch_svc

exceptions_bp = Blueprint("exceptions", __name__, template_folder="templates")


_CASE_TYPES = [x.value for x in ExceptionCaseType]
_SEVERITIES = [x.value for x in ExceptionSeverity]
_STATUSES = [x.value for x in ExceptionState]
_DETECTED_BY_TYPES = [x.value for x in DetectedByType]


@exceptions_bp.route("/")
def index():
    case_type = request.args.get("caseType", "").strip()
    severity = request.args.get("severity", "").strip()
    status = request.args.get("status", "").strip()
    facility_id = request.args.get("facilityId", "").strip()
    sort_by = request.args.get("sortBy", "detectedAt").strip()
    sort_dir = request.args.get("sortDir", "desc").strip().lower()
    if sort_dir not in ("asc", "desc"):
        sort_dir = "desc"

    cases = exc_svc.list_exception_cases(
        case_type=case_type or None,
        severity=severity or None,
        status=status or None,
        facility_id=facility_id or None,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )

    facilities = facility_svc.list_facilities(show_inactive=True)

    summary = {
        "total": len(cases),
        "open": 0,
        "critical": 0,
        "resolved": 0,
    }
    for c in cases:
        if c.get("status") == "OPEN":
            summary["open"] += 1
        if c.get("severity") == "CRITICAL":
            summary["critical"] += 1
        if c.get("status") == "RESOLVED":
            summary["resolved"] += 1

    return render_template(
        "exceptions/list.html",
        cases=cases,
        filters={
            "caseType": case_type,
            "severity": severity,
            "status": status,
            "facilityId": facility_id,
        },
        sort_by=sort_by,
        sort_dir=sort_dir,
        case_types=_CASE_TYPES,
        severities=_SEVERITIES,
        statuses=_STATUSES,
        facilities=facilities,
        summary=summary,
    )


@exceptions_bp.route("/new", methods=["GET", "POST"])
def case_new():
    trips = dispatch_svc.list_trips()
    facilities = facility_svc.list_facilities(show_inactive=True)

    form_data = {
        "caseCode": request.args.get("caseCode", "").strip(),
        "caseType": request.args.get("caseType", "").strip(),
        "facilityId": request.args.get("facilityId", "").strip(),
        "tripId": request.args.get("tripId", "").strip(),
        "detectedAt": datetime.now().strftime("%Y-%m-%dT%H:%M"),
        "status": "OPEN",
        "detectedByType": "USER",
        "severity": "MEDIUM",
        "summary": request.args.get("summary", "").strip(),
        "details": request.args.get("details", "").strip(),
        "rootCauseCode": request.args.get("rootCauseCode", "").strip(),
    }

    if request.method == "POST":
        form_data = request.form.to_dict()
        try:
            case_id = exc_svc.create_exception_case(form_data)
            flash("Exception case created.", "success")
            return redirect(url_for("exceptions.case_detail", case_id=case_id))
        except ValidationError as e:
            flash(str(e), "danger")

    return render_template(
        "exceptions/form.html",
        form_data=form_data,
        action_url=url_for("exceptions.case_new"),
        case_types=_CASE_TYPES,
        severities=_SEVERITIES,
        statuses=_STATUSES,
        detected_by_types=_DETECTED_BY_TYPES,
        trips=trips,
        facilities=facilities,
    )


@exceptions_bp.route("/<case_id>")
def case_detail(case_id):
    case = exc_svc.get_exception_case(case_id)
    if case is None:
        flash("Exception case not found.", "warning")
        return redirect(url_for("exceptions.index"))
    from app.recovery_actions import services as recovery_svc

    recovery_actions = recovery_svc.list_recovery_actions(
        exception_case_id=case_id,
        open_only=True,
        sort_by="updatedAt",
        sort_dir="desc",
        limit=8,
    )
    return render_template(
        "exceptions/detail.html",
        case=case,
        statuses=_STATUSES,
        recovery_actions=recovery_actions,
    )


@exceptions_bp.route("/<case_id>/status", methods=["POST"])
def case_update_status(case_id):
    status = request.form.get("status", "")
    resolution_summary = request.form.get("resolutionSummary", "")
    try:
        exc_svc.update_exception_case_status(case_id, status=status, resolution_summary=resolution_summary)
        flash("Exception status updated.", "success")
    except ValidationError as e:
        flash(str(e), "danger")
    return redirect(url_for("exceptions.case_detail", case_id=case_id))

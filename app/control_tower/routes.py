from flask import Blueprint, render_template, request

from app.control_tower import services as ct_svc


control_tower_bp = Blueprint("control_tower", __name__, template_folder="templates")


@control_tower_bp.route("/")
def index():
    payload = ct_svc.build_control_tower_view(request.args.to_dict())
    return render_template(
        "control_tower/index.html",
        summary=payload["summary"],
        trip_rows=payload["tripRows"],
        facility_rows=payload["facilityRows"],
        lane_rows=payload["laneRows"],
        recovery_effectiveness=payload["recoveryEffectiveness"],
        recovery_insights=payload["recoveryInsights"],
        filters=payload["filters"],
        options=payload["options"],
        risk_legend=payload["riskLegend"],
        stress_legend=payload["stressLegend"],
        last_updated=payload["lastUpdated"],
    )

import os
from flask import Flask
from app.config import get_config

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def create_app(config_name=None):
    app = Flask(
        __name__,
        template_folder=os.path.join(BASE_DIR, "templates"),
        static_folder=os.path.join(BASE_DIR, "static"),
    )
    app.config.from_object(get_config(config_name))

    from app.extensions import init_extensions
    init_extensions(app)

    _register_blueprints(app)
    _register_cli_commands(app)

    return app


def _register_blueprints(app):
    from app.main.routes import main_bp
    from app.control_tower.routes import control_tower_bp
    from app.recovery_actions.routes import recovery_actions_bp
    from app.auth.routes import auth_bp
    from app.network.routes import network_bp
    from app.planning.routes import planning_bp
    from app.dispatch.routes import dispatch_bp
    from app.monitoring.routes import monitoring_bp
    from app.hub_ops.routes import hub_ops_bp
    from app.exceptions.routes import exceptions_bp
    from app.analytics.routes import analytics_bp
    from app.economics.routes import economics_bp
    from app.shipments.routes import shipments_bp
    from app.vehicles.routes import vehicles_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(control_tower_bp, url_prefix="/control-tower")
    app.register_blueprint(recovery_actions_bp, url_prefix="/recovery-actions")
    app.register_blueprint(auth_bp,        url_prefix="/auth")
    app.register_blueprint(network_bp,     url_prefix="/network")
    app.register_blueprint(planning_bp,    url_prefix="/planning")
    app.register_blueprint(dispatch_bp,    url_prefix="/dispatch")
    app.register_blueprint(monitoring_bp,  url_prefix="/monitoring")
    app.register_blueprint(hub_ops_bp,     url_prefix="/hub-ops")
    app.register_blueprint(exceptions_bp,  url_prefix="/exceptions")
    app.register_blueprint(analytics_bp,   url_prefix="/analytics")
    app.register_blueprint(economics_bp,   url_prefix="/economics")
    app.register_blueprint(shipments_bp,   url_prefix="/shipments")
    app.register_blueprint(vehicles_bp,    url_prefix="/fleet")


def _register_cli_commands(app):
    from app.demo_seed import register_demo_seed_command

    register_demo_seed_command(app)

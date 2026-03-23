from pymongo import MongoClient
from flask import g

_mongo_client = None


def init_extensions(app):
    """Initialise extensions and attach teardown hooks to the app."""
    global _mongo_client
    _mongo_client = MongoClient(app.config["MONGO_URI"])

    @app.teardown_appcontext
    def close_db_context(exc):
        # Drop the per-request db reference; the shared client stays alive.
        g.pop("db", None)


def get_db():
    """Return the MongoDB database for the current application context."""
    from flask import current_app

    if "db" not in g:
        g.db = _mongo_client[current_app.config["MONGO_DB_NAME"]]
    return g.db

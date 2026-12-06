"""Keep the test suite away from developer and production databases.

The tests create, seed and modify data. ``Settings`` normally reads the
project ``.env``, which may point at a real database, so the suite must run
only against an explicitly supplied test database.
"""

import os

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.config import Settings, get_settings


def check_test_database_url(url: str | None) -> str | None:
    """Return why ``url`` is not a safe test database, or ``None`` if it is."""
    if not url:
        return (
            "DATABASE_URL is not set. Export a test database URL, e.g. "
            "postgresql+psycopg://expense_test:expense_test@localhost:5432/expense_test"
        )
    try:
        database = make_url(url).database or ""
    except ArgumentError:
        return "DATABASE_URL is not a valid database URL."
    if "test" not in database.lower():
        return (
            f"Refusing to run tests against database {database!r}: "
            "the database name must contain 'test'."
        )
    return None


def isolate_settings_from_dotenv() -> str | None:
    """Stop ``Settings`` from reading ``.env`` and validate ``DATABASE_URL``.

    Must run before any module that calls ``get_settings()`` at import time
    (for example ``app.db.session``).
    """
    Settings.model_config["env_file"] = None
    get_settings.cache_clear()
    return check_test_database_url(os.environ.get("DATABASE_URL"))

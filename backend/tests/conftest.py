import os
from urllib.parse import urlparse
import pytest


@pytest.fixture(scope="session", autouse=True)
def verify_isolated_test_environment():
    """Guard against accidentally running integration tests against the primary database."""
    db_url = os.environ.get("DATABASE_URL", "")
    pg_db = os.environ.get("POSTGRES_DB", "")
    if db_url:
        parsed_db = urlparse(db_url).path.lstrip("/")
        if parsed_db == "urlshortener":
            raise RuntimeError(
                "Refusing to run tests against primary 'urlshortener' database. Use an isolated test DB."
            )
    if pg_db == "urlshortener" and not db_url:
        raise RuntimeError(
            "Refusing to run tests with POSTGRES_DB='urlshortener'. Use an isolated test DB."
        )

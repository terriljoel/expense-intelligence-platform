import pytest

from app.core.config import Settings
from tests.db_guard import check_test_database_url


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "postgresql+psycopg://user:secret@ep-example.neon.tech/neondb",
        "postgresql+psycopg://expense_app:secret@localhost:5432/expense_intelligence",
        "not a database url",
    ],
)
def test_non_test_database_urls_are_rejected(url: str | None) -> None:
    assert check_test_database_url(url) is not None


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://expense_test:expense_test@localhost:5432/expense_test",
        "postgresql+psycopg://expense_test:expense_test@localhost:54329/expense_test",
    ],
)
def test_test_database_urls_are_accepted(url: str) -> None:
    assert check_test_database_url(url) is None


def test_rejection_message_does_not_echo_credentials() -> None:
    message = check_test_database_url(
        "postgresql+psycopg://user:supersecret@ep-example.neon.tech/neondb"
    )
    assert message is not None
    assert "supersecret" not in message


def test_settings_do_not_read_the_project_dotenv_during_tests() -> None:
    assert Settings.model_config.get("env_file") is None

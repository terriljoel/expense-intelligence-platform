"""Record failed logins so repeated failures can lock an email (task 9)."""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "023_login_failures"
down_revision: str | None = "022_recurring_frequencies"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "login_failures",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("btrim(email) <> ''", name="login_failures_email_not_blank"),
    )
    op.create_index(
        "login_failures_email_failed_at_idx", "login_failures", ["email", "failed_at"]
    )
    op.create_index("login_failures_failed_at_idx", "login_failures", ["failed_at"])


def downgrade() -> None:
    op.drop_index("login_failures_failed_at_idx", table_name="login_failures")
    op.drop_index("login_failures_email_failed_at_idx", table_name="login_failures")
    op.drop_table("login_failures")

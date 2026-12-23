"""Remove persisted FHIR response bodies from idempotency records."""

from collections.abc import Sequence

from alembic import op

revision: str = "b72f1c9e4d10"
down_revision: str | Sequence[str] | None = "a41e8b72c903"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Remove stored FHIR response payloads."""
    op.drop_column("idempotency_records", "response_body")


def downgrade() -> None:
    """Restore the response-body column."""
    import sqlalchemy as sa
    from sqlalchemy.dialects import postgresql

    op.add_column(
        "idempotency_records",
        sa.Column(
            "response_body",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )

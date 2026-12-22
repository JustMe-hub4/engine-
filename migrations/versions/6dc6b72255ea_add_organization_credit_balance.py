"""add organization credit balance

Revision ID: 6dc6b72255ea
Revises: c6c320a33b14
Create Date: 2026-12-21 13:49:41.694842
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6dc6b72255ea"
down_revision: str | Sequence[str] | None = "c6c320a33b14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add organization credit balance and enforce non-negative values."""
    op.add_column(
        "organizations",
        sa.Column(
            "credits_remaining",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_organizations_credits_nonnegative",
        "organizations",
        "credits_remaining >= 0",
    )


def downgrade() -> None:
    """Remove organization credit balance."""
    op.drop_constraint(
        "ck_organizations_credits_nonnegative",
        "organizations",
        type_="check",
    )
    op.drop_column("organizations", "credits_remaining")

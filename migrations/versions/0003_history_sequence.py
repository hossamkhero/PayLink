"""A per-payment sequence for the state history, so its order is explicit.

`created_at` is `now()`, which Postgres fixes at transaction start: several transitions applied in
one request all share a timestamp and came back in heap order. The sequence makes the order a
property of the row. `transition()` holds the payment row lock while it computes the next value, so
two events on the same payment cannot take the same number.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-07
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "payment_state_history",
        sa.Column("sequence", sa.Integer(), nullable=False, server_default="0"),
    )
    op.alter_column("payment_state_history", "sequence", server_default=None)
    op.create_unique_constraint(
        op.f("uq_payment_state_history_payment_id_sequence"),
        "payment_state_history",
        ["payment_id", "sequence"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_payment_state_history_payment_id_sequence"),
        "payment_state_history",
        type_="unique",
    )
    op.drop_column("payment_state_history", "sequence")

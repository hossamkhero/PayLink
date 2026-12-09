"""One payment per inquiry.

The idempotency key only stops a retry of the same request. Two tabs, or an app that makes a new key
per tap, send the same inquiry under different keys; without this constraint both become payments
and the total is held twice. Postgres treats NULLs as distinct, so payments without an inquiry are
unaffected.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_unique_constraint(op.f("uq_payment_inquiry_id"), "payment", ["inquiry_id"])


def downgrade() -> None:
    op.drop_constraint(op.f("uq_payment_inquiry_id"), "payment", type_="unique")

"""one approval per order, one booking at a time (additive only: no earlier table is changed)

Revision ID: 0008
Revises: 0007
"""
from alembic import op

from app import models as m
from app.database import Base

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

T = [x.__table__ for x in (m.OrderApproval, m.CapacityLock)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    """Removes only what this release added. Export the records first if they are still needed."""
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

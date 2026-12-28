"""root cause intelligence (additive only: no earlier table is changed)

Revision ID: 0007
Revises: 0006
"""
from alembic import op

from app import models as m
from app.database import Base

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

T = [x.__table__ for x in (m.ReasonCode, m.Machine, m.DowntimeEvent, m.OrderDelivery, m.QualityInspection, m.ImportMapping, m.CostAssumption, m.Investigation, m.InvestigationLog)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    """Removes only what this release added. Export the records first if they are still needed."""
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

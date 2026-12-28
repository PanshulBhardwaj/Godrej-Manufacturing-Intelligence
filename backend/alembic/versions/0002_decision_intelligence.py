"""decision intelligence tables (additive only)

Revision ID: 0002
Revises: 0001
"""
from alembic import op

from app import models
from app.database import Base

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

T = [m.__table__ for m in (models.PlantProfile, models.ProductEconomics, models.Destination, models.LogisticsLane, models.CustomerOrder,
                           models.OrderAllocation, models.Decision, models.AgentRun)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

"""automation engine tables (additive only)

Revision ID: 0003
Revises: 0002
"""
from alembic import op

from app import models
from app.database import Base

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

T = [m.__table__ for m in (models.Automation, models.AutomationEvent, models.AutomationRun, models.AutomationStep, models.OrderInbox)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

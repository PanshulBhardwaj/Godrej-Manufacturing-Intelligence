"""lines, shifts, calendars, materials, recipes, staff, replay (additive only: no earlier table is changed)

Revision ID: 0009
Revises: 0008
"""
from alembic import op

from app import models as m
from app.database import Base

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

T = [x.__table__ for x in m.RESOURCE_TABLES]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    """Removes only what this release added. Export the records first if they are still needed."""
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

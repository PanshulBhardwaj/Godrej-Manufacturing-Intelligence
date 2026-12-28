"""manpower cost (additive only)

Revision ID: 0006
Revises: 0005
"""
from alembic import op

from app import models
from app.database import Base

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

T = [models.WorkforceRecord.__table__]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

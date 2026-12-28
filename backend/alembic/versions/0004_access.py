"""users and conversations (additive only)

Revision ID: 0004
Revises: 0003
"""
from alembic import op

from app import models
from app.database import Base

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

T = [m.__table__ for m in (models.AppUser, models.Conversation, models.ConversationTurn)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

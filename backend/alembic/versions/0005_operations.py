"""operations data, versions, outcomes, sessions, integrations (additive only)

Revision ID: 0005
Revises: 0004
"""
from alembic import op

from app import models
from app.database import Base

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

T = [m.__table__ for m in (models.SalesRecord, models.StockRecord, models.PurchaseRecord, models.EnvironmentRecord, models.DatasetVersion, models.DataCorrection,
                              models.DecisionOutcome, models.UserCredential, models.AppSession, models.Integration, models.IntegrationRun)]


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind(), tables=T, checkfirst=True)


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind(), tables=T, checkfirst=True)

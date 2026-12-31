"""indexes for finding the plan lines of an order and the decisions of a dataset or an order (no data is changed)

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

NEW = (("ix_oa_order", "order_allocations", ["order_id"]), ("ix_decisions_ds_status", "decisions", ["dataset_id", "status"]), ("ix_decisions_order", "decisions", ["order_id"]))


def upgrade() -> None:
    for name, table, cols in NEW:
        op.create_index(name, table, cols, if_not_exists=True)


def downgrade() -> None:
    for name, table, _ in NEW:
        op.drop_index(name, table_name=table, if_exists=True)

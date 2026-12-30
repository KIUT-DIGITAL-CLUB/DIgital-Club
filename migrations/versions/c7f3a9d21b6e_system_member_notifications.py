"""Allow member notifications without an admin message batch.

Revision ID: c7f3a9d21b6e
Revises: bacaa08da2ca
Create Date: 2026-12-29 14:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c7f3a9d21b6e'
down_revision = 'bacaa08da2ca'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('member_notification') as batch_op:
        batch_op.alter_column('batch_id', existing_type=sa.Integer(), nullable=True)


def downgrade():
    with op.batch_alter_table('member_notification') as batch_op:
        batch_op.alter_column('batch_id', existing_type=sa.Integer(), nullable=False)

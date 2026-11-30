"""Carry a bounded correlation id through the ML job lifecycle.

Revision ID: p4q5r6s7t8u9
Revises: n3o4p5q6r7s8
Create Date: 2026-11-29
"""

from alembic import op
import sqlalchemy as sa


revision = 'p4q5r6s7t8u9'
down_revision = 'n3o4p5q6r7s8'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('ml_background_job') as batch_op:
        batch_op.add_column(sa.Column('correlation_id', sa.String(64), nullable=True))
        batch_op.create_index('idx_ml_job_correlation', ['correlation_id'], unique=False)


def downgrade():
    with op.batch_alter_table('ml_background_job') as batch_op:
        batch_op.drop_index('idx_ml_job_correlation')
        batch_op.drop_column('correlation_id')

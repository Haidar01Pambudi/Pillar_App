"""rename issue.tittle to issue.title
Revision ID: 0003
Revises: 0002
Create Date: 2026-12-01 00:00:00
"""
from alembic import op


revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Postgres keeps dependent views (0002) working across a column rename.
    op.alter_column('issue', 'tittle', new_column_name='title')


def downgrade() -> None:
    op.alter_column('issue', 'title', new_column_name='tittle')

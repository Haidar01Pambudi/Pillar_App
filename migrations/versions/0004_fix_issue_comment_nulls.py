"""issue_comment: author_id nullable (ON DELETE SET NULL), body NOT NULL
Revision ID: 0004
Revises: 0003
Create Date: 2026-12-03 00:00:00
"""
from alembic import op


revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('issue_comment', 'author_id', nullable=True)
    op.execute("UPDATE issue_comment SET body = '' WHERE body IS NULL")
    op.alter_column('issue_comment', 'body', nullable=False)


def downgrade() -> None:
    op.alter_column('issue_comment', 'body', nullable=True)
    op.alter_column('issue_comment', 'author_id', nullable=False)

"""add consent table

Revision ID: 325145964d0f
Revises: c599ffdab36f
Create Date: 2026-11-14 18:28:04.410577
"""
from alembic import op
import sqlalchemy as sa


revision = '325145964d0f'
down_revision = 'c599ffdab36f'
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "consent",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("person_id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("scope", sa.String(), nullable=False),
        sa.Column("granted_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("granted_by", sa.String(), nullable=False),
    )
    op.create_index("ix_consent_lookup", "consent", ["person_id", "source", "scope"])


def downgrade() -> None:
    op.drop_index("ix_consent_lookup", table_name="consent")
    op.drop_table("consent")
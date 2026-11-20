"""scores confidence

Adds two real columns to the scores table, so code no longer has to read them out of the
explanation text:

  confidence    FLOAT NULL    how sure the engine was of the score (0 to 1)
  low_evidence  BOOLEAN NULL  True when the evidence was thin

Existing computed rows are filled from their explanation text, the same way the code read it
before ("evidence confidence 0.64", and the "[LOW EVIDENCE]" prefix). Manager overrides keep
NULL in both columns: they are manager-confirmed, which the readers already handle.
The explanation text is not changed.

Revision ID: 9b1f4c7d2e60
Revises: 325145964d0f
Create Date: 2026-11-19 12:00:00
"""
import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "9b1f4c7d2e60"
down_revision: Union[str, None] = "325145964d0f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OVERRIDE_VERSION = "manager-override"
LOW_PREFIX = "[LOW EVIDENCE]"
_CONFIDENCE = re.compile(r"evidence confidence ([0-9]*\.?[0-9]+)")


def upgrade() -> None:
    op.add_column("scores", sa.Column("confidence", sa.Float(), nullable=True))
    op.add_column("scores", sa.Column("low_evidence", sa.Boolean(), nullable=True))

    bind = op.get_bind()
    scores = sa.table(
        "scores",
        sa.column("id", sa.Integer),
        sa.column("explanation", sa.Text),
        sa.column("profile_version", sa.String),
        sa.column("confidence", sa.Float),
        sa.column("low_evidence", sa.Boolean),
    )
    rows = bind.execute(
        sa.select(scores.c.id, scores.c.explanation, scores.c.profile_version)).all()
    for row_id, explanation, version in rows:
        if version == OVERRIDE_VERSION:
            continue
        text = explanation or ""
        match = _CONFIDENCE.search(text)
        bind.execute(
            sa.update(scores).where(scores.c.id == row_id).values(
                confidence=float(match.group(1)) if match else None,
                low_evidence=text.startswith(LOW_PREFIX)))


def downgrade() -> None:
    # The explanation text still holds the same information, so nothing is lost for the app.
    with op.batch_alter_table("scores") as batch:
        batch.drop_column("low_evidence")
        batch.drop_column("confidence")
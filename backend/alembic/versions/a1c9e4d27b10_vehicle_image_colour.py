"""vehicle image colour: a car is only shown with photos of its own colour

Revision ID: a1c9e4d27b10
Revises: 84f51b4a7791
"""

import sqlalchemy as sa

from alembic import op

revision: str = "a1c9e4d27b10"
down_revision: str | None = "84f51b4a7791"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column("vehicle_images", sa.Column("colour", sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column("vehicle_images", "colour")

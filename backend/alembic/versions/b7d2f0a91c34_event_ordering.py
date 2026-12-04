"""session_events: conversation position and item ids; one row per (session, seq)

Revision ID: b7d2f0a91c34
Revises: a1c9e4d27b10
"""

import sqlalchemy as sa

from alembic import op

revision = "b7d2f0a91c34"
down_revision = "a1c9e4d27b10"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("session_events", sa.Column("item_id", sa.String(80), nullable=True))
    op.add_column("session_events", sa.Column("previous_item_id", sa.String(80), nullable=True))
    op.add_column("session_events", sa.Column("position", sa.BigInteger(), nullable=True))
    events = sa.table("session_events", sa.column("id", sa.BigInteger), sa.column("session_id", sa.Uuid),
                      sa.column("seq", sa.Integer), sa.column("position", sa.BigInteger),
                      sa.column("created_at", sa.DateTime(timezone=True)))
    # Old rows: order by when they were written, and renumber so duplicate sequence numbers disappear.
    micros = sa.cast(sa.func.extract("epoch", events.c.created_at) * 1_000_000, sa.BigInteger)
    op.execute(events.update().values(position=micros))
    numbered = sa.select(events.c.id, sa.func.row_number().over(
        partition_by=events.c.session_id, order_by=events.c.id).label("n")).subquery()
    op.execute(events.update().values(seq=numbered.c.n).where(events.c.id == numbered.c.id))
    op.alter_column("session_events", "position", nullable=False)
    op.drop_index("ix_session_events_session_seq", table_name="session_events")
    op.create_index("ix_session_events_session_seq", "session_events", ["session_id", "seq"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_session_events_session_seq", table_name="session_events")
    op.create_index("ix_session_events_session_seq", "session_events", ["session_id", "seq"])
    for col in ("position", "previous_item_id", "item_id"):
        op.drop_column("session_events", col)

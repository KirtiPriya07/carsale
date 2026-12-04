"""indexes for the queries that run on every session

Revision ID: c3e8a5d41f72
Revises: b7d2f0a91c34
"""

from alembic import op

revision = "c3e8a5d41f72"
down_revision = "b7d2f0a91c34"
branch_labels = None
depends_on = None

INDEXES = (("ix_sessions_status_lease", "sessions", ["status", "lease_until"]),
           ("ix_session_events_session_kind", "session_events", ["session_id", "kind"]),
           ("ix_usage_events_created", "usage_events", ["created_at"]))


def upgrade() -> None:
    for name, table, columns in INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _ in INDEXES:
        op.drop_index(name, table_name=table)

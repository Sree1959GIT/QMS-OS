"""agent channel events: the chat simulator's idempotency record

Written by hand against the models at c4e8a1f05b27 (MVP-2 slice 6; R-90, R-91, R-100;
docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md, section (e)).

Additive: table agent_channel_events (one row per answered inbound event, unique per channel and event id; the
question text is not stored, only the SHA-256 of the canonical request), and a function and trigger that refuse
UPDATE and DELETE of its rows (names on the guard's allowlist, R-63; statements equal
qms_os.models.AGENT_CHANNEL_IMMUTABLE_PG).

Revision ID: d2a7c4e91f06
Revises: c4e8a1f05b27
Create Date: 2026-12-09 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'd2a7c4e91f06'
down_revision: Union[str, Sequence[str], None] = 'c4e8a1f05b27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('agent_channel_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('channel', sa.String(length=32), nullable=False),
    sa.Column('event_id', sa.String(length=128), nullable=False),
    sa.Column('channel_message_id', sa.String(length=128), nullable=False),
    sa.Column('session_id', sa.String(length=128), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('agent_profile_id', sa.Integer(), nullable=True),
    sa.Column('request_sha256', sa.String(length=64), nullable=False),
    sa.Column('response_id', sa.String(length=64), nullable=False),
    sa.Column('trace_id', sa.String(length=64), nullable=False),
    sa.Column('policy_status', sa.String(length=32), nullable=False),
    sa.Column('integration_mode', sa.String(length=16), nullable=False),
    sa.Column('response', sa.JSON(), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("integration_mode IN ('simulated')", name='ck_agent_channel_events_mode'),
    sa.CheckConstraint("policy_status IN ('answered', 'no_authorised_source', 'held')",
                       name='ck_agent_channel_events_status'),
    sa.CheckConstraint('length(request_sha256) = 64', name='ck_agent_channel_events_request_sha256'),
    sa.ForeignKeyConstraint(['agent_profile_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('channel', 'event_id', name='uq_agent_channel_events_event')
    )
    op.execute("CREATE FUNCTION agent_channel_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS "
               "$$ BEGIN RAISE EXCEPTION 'agent channel events are immutable (R-100)'; END $$")
    op.execute('CREATE TRIGGER agent_channel_events_immutable BEFORE UPDATE OR DELETE ON agent_channel_events FOR '
               'EACH ROW EXECUTE FUNCTION agent_channel_rows_immutable()')


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

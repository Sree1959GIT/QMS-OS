"""voice channel: enrolments, voice events and transcripts; audio/ogg voice originals

Written by hand against the models at e5b19c3a7d42 (MVP-3 slice 1; R-104 B, R-105 B, R-107 A, R-115;
docs/adr/0010-mvp3-voice-answers-and-review-screens.md, sections (a) to (d)).

Additive: tables voice_channel_enrolments (partial unique indexes: one active enrolment per channel user id and per
person and channel), voice_events (unique per channel and event id, and per channel and update id) and
voice_transcripts (unique per event and version), and functions and triggers that refuse UPDATE and DELETE of voice
events and transcripts, DELETE of enrolments and any UPDATE of an enrolment other than revoking it once (names on the
guard's allowlist, R-63; statements equal qms_os.models.VOICE_IMMUTABLE_PG).

One reviewed, non-additive change (R-107 A, R-115, as R-97 for DOCX), allowed by name in
tests/test_migrations_static.py: the CHECK constraint ``ck_evidence_objects_mime`` is replaced by one that allows
every earlier value plus ``audio/ogg``. No column changes (``mime`` is already 128 characters).

Revision ID: a7e3c5d29f14
Revises: e5b19c3a7d42
Create Date: 2026-12-10 20:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'a7e3c5d29f14'
down_revision: Union[str, Sequence[str], None] = 'e5b19c3a7d42'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint('ck_evidence_objects_mime', 'evidence_objects', type_='check')
    op.create_check_constraint(
        'ck_evidence_objects_mime', 'evidence_objects',
        "mime IN ('text/plain', 'text/markdown', 'application/json', 'application/pdf', "
        "'image/png', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', "
        "'audio/ogg')")
    op.create_table('voice_channel_enrolments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('channel', sa.String(length=32), nullable=False),
    sa.Column('channel_user_id', sa.String(length=20), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('enrolled_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoke_reason', sa.String(length=200), nullable=True),
    sa.CheckConstraint('length(channel_user_id) BETWEEN 1 AND 20 AND replace(replace(replace(replace(replace(rep'
                       "lace(replace(replace(replace(replace(channel_user_id, '0', ''), '1', ''), '2', ''), '3',"
                       " ''), '4', ''), '5', ''), '6', ''), '7', ''), '8', ''), '9', '') = ''",
                       name='ck_voice_channel_enrolments_user_id'),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_voice_channel_enrolments_active_user', 'voice_channel_enrolments',
                    ['channel', 'channel_user_id'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'),
                    sqlite_where=sa.text('revoked_at IS NULL'))
    op.create_index('uq_voice_channel_enrolments_active_person', 'voice_channel_enrolments',
                    ['channel', 'person_id'], unique=True, postgresql_where=sa.text('revoked_at IS NULL'),
                    sqlite_where=sa.text('revoked_at IS NULL'))
    op.create_table('voice_events',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('channel', sa.String(length=32), nullable=False),
    sa.Column('event_id', sa.String(length=128), nullable=False),
    sa.Column('channel_message_id', sa.String(length=128), nullable=False),
    sa.Column('session_id', sa.String(length=128), nullable=False),
    sa.Column('enrolment_id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('audio_sha256', sa.String(length=64), nullable=False),
    sa.Column('audio_mime', sa.String(length=128), nullable=False),
    sa.Column('duration_ms', sa.Integer(), nullable=False),
    sa.Column('request_sha256', sa.String(length=64), nullable=False),
    sa.Column('integration_mode', sa.String(length=16), nullable=False),
    sa.Column('receipt', sa.JSON(), nullable=False),
    sa.Column('received_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("integration_mode IN ('simulated')", name='ck_voice_events_mode'),
    sa.CheckConstraint('length(request_sha256) = 64', name='ck_voice_events_request_sha256'),
    sa.CheckConstraint('duration_ms BETWEEN 1 AND 60000', name='ck_voice_events_duration'),
    sa.ForeignKeyConstraint(['audio_sha256'], ['evidence_objects.sha256'], ),
    sa.ForeignKeyConstraint(['enrolment_id'], ['voice_channel_enrolments.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('channel', 'event_id', name='uq_voice_events_event'),
    sa.UniqueConstraint('channel', 'channel_message_id', name='uq_voice_events_update')
    )
    op.create_table('voice_transcripts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('voice_event_id', sa.Integer(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('previous_id', sa.Integer(), nullable=True),
    sa.Column('audio_sha256', sa.String(length=64), nullable=False),
    sa.Column('provider_id', sa.String(length=64), nullable=False),
    sa.Column('provider_version', sa.String(length=64), nullable=False),
    sa.Column('integration_mode', sa.String(length=16), nullable=False),
    sa.Column('data_class', sa.String(length=16), nullable=False),
    sa.Column('text', sa.String(length=500), nullable=False),
    sa.Column('confidences', sa.JSON(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('unverified', 'confirmed', 'corrected')", name='ck_voice_transcripts_status'),
    sa.CheckConstraint("integration_mode IN ('simulated')", name='ck_voice_transcripts_mode'),
    sa.CheckConstraint("data_class IN ('public', 'internal', 'confidential')", name='ck_voice_transcripts_class'),
    sa.CheckConstraint("(status = 'unverified' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                       "(status <> 'unverified' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL)",
                       name='ck_voice_transcripts_decision'),
    sa.ForeignKeyConstraint(['audio_sha256'], ['evidence_objects.sha256'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['previous_id'], ['voice_transcripts.id'], ),
    sa.ForeignKeyConstraint(['voice_event_id'], ['voice_events.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('voice_event_id', 'version_no', name='uq_voice_transcripts_version')
    )
    op.execute('CREATE FUNCTION voice_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN '
               "RAISE EXCEPTION 'voice channel rows are immutable (R-115)'; END $$")
    op.execute('CREATE FUNCTION voice_enrolment_revoke() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF'
               ' OLD.revoked_at IS NULL AND NEW.revoked_at IS NOT NULL AND NEW.channel = OLD.channel AND'
               ' NEW.channel_user_id = OLD.channel_user_id AND NEW.person_id = OLD.person_id AND '
               "NEW.enrolled_at = OLD.enrolled_at THEN RETURN NEW; END IF; RAISE EXCEPTION 'a voice "
               "channel enrolment changes only by being revoked (R-115)'; END $$")
    op.execute('CREATE TRIGGER voice_events_immutable BEFORE UPDATE OR DELETE ON voice_events FOR EACH '
               'ROW EXECUTE FUNCTION voice_rows_immutable()')
    op.execute('CREATE TRIGGER voice_transcripts_immutable BEFORE UPDATE OR DELETE ON voice_transcripts '
               'FOR EACH ROW EXECUTE FUNCTION voice_rows_immutable()')
    op.execute('CREATE TRIGGER voice_channel_enrolments_no_delete BEFORE DELETE ON '
               'voice_channel_enrolments FOR EACH ROW EXECUTE FUNCTION voice_rows_immutable()')
    op.execute('CREATE TRIGGER voice_channel_enrolment_revoke BEFORE UPDATE ON voice_channel_enrolments '
               'FOR EACH ROW EXECUTE FUNCTION voice_enrolment_revoke()')


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

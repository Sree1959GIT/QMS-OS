"""memory banks: items, their versions and lesson proposals for the shared bank

Written by hand against the models at 3a05654afd20 (MVP-4 slice 8; R-132 A, R-148;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (g)).

Additive only: three new tables. ``memory_items`` holds one row per memory item in one bank (CHECK constraints on the
status, kind, classification, version and source: a source is a document revision or a voice transcript, never a mail
original); ``memory_lesson_proposals`` the proposed changes to the shared lessons bank (CHECK constraints on the action
and the fields each needs, the classification (public or internal), the proposer, and the decision, which is never the
proposer's); ``memory_item_versions`` one row per (item, version), unique, with CHECK constraints tying the version to
the expected version, the first row to ``write`` and an agent to ``write`` only. No trigger (as R-143, R-144, R-146,
R-147). No existing table, row or constraint changes and nothing is dropped.

Revision ID: f45d7584bc7b
Revises: 3a05654afd20
Create Date: 2026-12-14 14:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'f45d7584bc7b'
down_revision: Union[str, Sequence[str], None] = '3a05654afd20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

SOURCE_CHECK = ("(source_kind IS NULL AND source_ref IS NULL) OR (source_kind IN ('document_revision', "
                "'voice_transcript') AND source_ref IS NOT NULL)")


def upgrade() -> None:
    op.create_table('memory_items',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('bank_id', sa.String(length=120), nullable=False),
    sa.Column('owner_id', sa.Integer(), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('classification', sa.String(length=16), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('source_kind', sa.String(length=32), nullable=True),
    sa.Column('source_ref', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('active', 'expired')", name='ck_memory_items_status'),
    sa.CheckConstraint("kind IN ('preference', 'lesson', 'reference')", name='ck_memory_items_kind'),
    sa.CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                       name='ck_memory_items_classification'),
    sa.CheckConstraint('version >= 1', name='ck_memory_items_version'),
    sa.CheckConstraint(SOURCE_CHECK, name='ck_memory_items_source'),
    sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_memory_items_bank', 'memory_items', ['bank_id'], unique=False)
    op.create_table('memory_lesson_proposals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('item_id', sa.Integer(), nullable=True),
    sa.Column('item_digest', sa.String(length=64), nullable=True),
    sa.Column('text', sa.Text(), nullable=True),
    sa.Column('classification', sa.String(length=16), nullable=True),
    sa.Column('source_kind', sa.String(length=32), nullable=True),
    sa.Column('source_ref', sa.String(length=64), nullable=True),
    sa.Column('proposer_kind', sa.String(length=8), nullable=False),
    sa.Column('proposed_by_id', sa.Integer(), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=True),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("action IN ('add', 'correct', 'expire', 'restore')", name='ck_memory_lessons_action'),
    sa.CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name='ck_memory_lessons_status'),
    sa.CheckConstraint("classification IS NULL OR classification IN ('public', 'internal')",
                       name='ck_memory_lessons_classification'),
    sa.CheckConstraint("(action = 'add' AND item_id IS NULL AND item_digest IS NULL AND text IS NOT NULL AND "
                       "classification IS NOT NULL) OR (action = 'correct' AND item_id IS NOT NULL AND item_digest IS "
                       "NOT NULL AND text IS NOT NULL AND classification IS NOT NULL) OR (action IN ('expire', "
                       "'restore') AND item_id IS NOT NULL AND item_digest IS NOT NULL AND text IS NULL AND "
                       "classification IS NULL AND source_kind IS NULL)", name='ck_memory_lessons_shape'),
    sa.CheckConstraint(SOURCE_CHECK, name='ck_memory_lessons_source'),
    sa.CheckConstraint("(proposer_kind = 'person' AND agent_id IS NULL) OR (proposer_kind = 'agent' AND agent_id IS "
                       "NOT NULL)", name='ck_memory_lessons_proposer'),
    sa.CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                       "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                       "decided_by_id <> proposed_by_id)", name='ck_memory_lessons_decision'),
    sa.CheckConstraint('length(digest) = 64', name='ck_memory_lessons_digest'),
    sa.ForeignKeyConstraint(['item_id'], ['memory_items.id'], ),
    sa.ForeignKeyConstraint(['proposed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['agent_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('memory_item_versions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('item_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('expected_version', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('actor_kind', sa.String(length=8), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=True),
    sa.Column('lesson_id', sa.Integer(), nullable=True),
    sa.Column('confirmed_digest', sa.String(length=64), nullable=True),
    sa.Column('content_json', sa.Text(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("action IN ('write', 'correct', 'expire', 'restore')", name='ck_memory_item_versions_action'),
    sa.CheckConstraint('version = expected_version + 1', name='ck_memory_item_versions_version'),
    sa.CheckConstraint("(expected_version = 0 AND action = 'write' AND confirmed_digest IS NULL) OR "
                       "(expected_version >= 1 AND action <> 'write' AND confirmed_digest IS NOT NULL)",
                       name='ck_memory_item_versions_start'),
    sa.CheckConstraint("(actor_kind = 'person' AND agent_id IS NULL) OR (actor_kind = 'agent' AND agent_id IS NOT "
                       "NULL AND action = 'write' AND lesson_id IS NULL)", name='ck_memory_item_versions_actor'),
    sa.CheckConstraint('length(digest) = 64', name='ck_memory_item_versions_digest'),
    sa.ForeignKeyConstraint(['item_id'], ['memory_items.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['agent_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['lesson_id'], ['memory_lesson_proposals.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('item_id', 'version', name='uq_memory_item_versions_version')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

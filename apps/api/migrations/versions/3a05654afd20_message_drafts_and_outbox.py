"""external message drafts, their actions, the outbox and the simulated sender's deliveries

Written by hand against the models at d6f1a9c3e74b (MVP-4 slice 7; R-136 A, R-147;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (k)).

Additive only: four new tables. ``message_drafts`` holds the drafts (CHECK constraints on the status, the version and
the decision, which only the draft's own person makes); ``message_draft_actions`` one row per (draft, version), unique,
so two writers with the same expected version can never both commit, with CHECK constraints tying the version to the
expected version, the first row to ``create`` and an agent to ``create`` and ``revise`` only; ``outbox`` one row per
draft and per idempotency key, both unique, delivered once and only by the ``simulated`` sender (CHECK);
``simulated_deliveries`` one row per idempotency key, unique. No trigger (as R-143, R-144, R-146). No existing table,
row or constraint changes and nothing is dropped; the audit module's ``notifications`` is untouched.

Revision ID: 3a05654afd20
Revises: d6f1a9c3e74b
Create Date: 2026-12-14 10:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '3a05654afd20'
down_revision: Union[str, Sequence[str], None] = 'd6f1a9c3e74b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('message_drafts',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('sender_id', sa.Integer(), nullable=False),
    sa.Column('from_address', sa.String(length=200), nullable=False),
    sa.Column('recipients', sa.Text(), nullable=False),
    sa.Column('subject', sa.String(length=300), nullable=False),
    sa.Column('body', sa.Text(), nullable=False),
    sa.Column('attachments', sa.Text(), nullable=False),
    sa.Column('in_reply_to', sa.String(length=64), nullable=True),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'approved', 'discarded')", name='ck_message_drafts_status'),
    sa.CheckConstraint('version >= 1', name='ck_message_drafts_version'),
    sa.CheckConstraint("(status = 'draft' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                       "(status <> 'draft' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
                       "AND decided_by_id = sender_id)", name='ck_message_drafts_decision'),
    sa.ForeignKeyConstraint(['sender_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['in_reply_to'], ['evidence_objects.sha256'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('message_draft_actions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('draft_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('expected_version', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('actor_kind', sa.String(length=8), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=True),
    sa.Column('confirmed_digest', sa.String(length=64), nullable=True),
    sa.Column('content_json', sa.Text(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("action IN ('create', 'revise', 'approve', 'discard')",
                       name='ck_message_draft_actions_action'),
    sa.CheckConstraint('version = expected_version + 1', name='ck_message_draft_actions_version'),
    sa.CheckConstraint("(expected_version = 0 AND action = 'create' AND confirmed_digest IS NULL) OR "
                       "(expected_version >= 1 AND action <> 'create' AND confirmed_digest IS NOT NULL)",
                       name='ck_message_draft_actions_start'),
    sa.CheckConstraint("(actor_kind = 'person' AND agent_id IS NULL) OR (actor_kind = 'agent' AND agent_id IS NOT "
                       "NULL AND action IN ('create', 'revise'))", name='ck_message_draft_actions_actor'),
    sa.CheckConstraint('length(digest) = 64', name='ck_message_draft_actions_digest'),
    sa.ForeignKeyConstraint(['draft_id'], ['message_drafts.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['agent_id'], ['agent_profiles.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('draft_id', 'version', name='uq_message_draft_actions_version')
    )
    op.create_table('outbox',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('draft_id', sa.Integer(), nullable=False),
    sa.Column('draft_version', sa.Integer(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('envelope_json', sa.Text(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=64), nullable=False),
    sa.Column('approved_by_id', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('sender_mode', sa.String(length=16), nullable=True),
    sa.Column('external_message_id', sa.String(length=64), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('delivered_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('pending', 'delivered')", name='ck_outbox_status'),
    sa.CheckConstraint("(status = 'pending' AND delivered_at IS NULL AND external_message_id IS NULL AND "
                       "sender_mode IS NULL) OR (status = 'delivered' AND delivered_at IS NOT NULL AND "
                       "external_message_id IS NOT NULL AND sender_mode = 'simulated')", name='ck_outbox_delivery'),
    sa.CheckConstraint('length(digest) = 64 AND length(idempotency_key) = 64', name='ck_outbox_hashes'),
    sa.ForeignKeyConstraint(['draft_id'], ['message_drafts.id'], ),
    sa.ForeignKeyConstraint(['approved_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('draft_id', name='uq_outbox_draft'),
    sa.UniqueConstraint('idempotency_key', name='uq_outbox_idempotency_key')
    )
    op.create_table('simulated_deliveries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('idempotency_key', sa.String(length=64), nullable=False),
    sa.Column('external_message_id', sa.String(length=64), nullable=False),
    sa.Column('envelope_digest', sa.String(length=64), nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('length(idempotency_key) = 64 AND length(envelope_digest) = 64',
                       name='ck_simulated_deliveries_hashes'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('idempotency_key', name='uq_simulated_deliveries_key')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

"""mail sync: cursors per mailbox scope, committed batches, provider message revisions

Written by hand against the models at 3d8f1b6c5e27 (MVP-4 slice 3; R-128 A, R-143;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (c)).

Additive only: three new tables. ``mail_sync_messages`` holds one row per (provider, mailbox, stable message id,
revision), unique, so a replayed or duplicated change can never be recorded twice; ``mail_sync_batches`` one row per
committed provider page; ``mail_sync_cursors`` one cursor per provider and mailbox scope, with a version for
compare-and-set. No existing table, row or constraint changes and nothing is dropped.

Revision ID: 5b9e2d7c4a18
Revises: 3d8f1b6c5e27
Create Date: 2026-12-12 18:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '5b9e2d7c4a18'
down_revision: Union[str, Sequence[str], None] = '3d8f1b6c5e27'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('mail_sync_cursors',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider_id', sa.String(length=64), nullable=False),
    sa.Column('scope_id', sa.Integer(), nullable=False),
    sa.Column('cursor', sa.String(length=512), nullable=True),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('version >= 1', name='ck_mail_sync_cursors_version'),
    sa.ForeignKeyConstraint(['scope_id'], ['mailbox_scopes.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider_id', 'scope_id', name='uq_mail_sync_cursors_provider_scope')
    )
    op.create_table('mail_sync_batches',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider_id', sa.String(length=64), nullable=False),
    sa.Column('scope_id', sa.Integer(), nullable=False),
    sa.Column('started_by_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('cursor_before', sa.String(length=512), nullable=True),
    sa.Column('cursor_after', sa.String(length=512), nullable=True),
    sa.Column('seen', sa.Integer(), nullable=False),
    sa.Column('stored', sa.Integer(), nullable=False),
    sa.Column('already_present', sa.Integer(), nullable=False),
    sa.Column('refused', sa.Integer(), nullable=False),
    sa.Column('conflicts', sa.Integer(), nullable=False),
    sa.Column('out_of_scope', sa.Integer(), nullable=False),
    sa.Column('committed_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("kind IN ('delta', 'full')", name='ck_mail_sync_batches_kind'),
    sa.CheckConstraint('seen >= 0 AND stored >= 0 AND already_present >= 0 AND refused >= 0 AND conflicts >= 0 '
                       'AND out_of_scope >= 0', name='ck_mail_sync_batches_counts'),
    sa.ForeignKeyConstraint(['scope_id'], ['mailbox_scopes.id'], ),
    sa.ForeignKeyConstraint(['started_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('mail_sync_messages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('provider_id', sa.String(length=64), nullable=False),
    sa.Column('mailbox_ref', sa.String(length=200), nullable=False),
    sa.Column('provider_message_id', sa.String(length=256), nullable=False),
    sa.Column('revision', sa.String(length=128), nullable=False),
    sa.Column('folder', sa.String(length=100), nullable=False),
    sa.Column('outcome', sa.String(length=8), nullable=False),
    sa.Column('reason', sa.String(length=64), nullable=True),
    sa.Column('sha256', sa.String(length=64), nullable=True),
    sa.Column('mailbox_message_id', sa.Integer(), nullable=True),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("outcome IN ('stored', 'refused')", name='ck_mail_sync_messages_outcome'),
    sa.CheckConstraint("(outcome = 'stored' AND sha256 IS NOT NULL AND mailbox_message_id IS NOT NULL "
                       "AND reason IS NULL) OR (outcome = 'refused' AND sha256 IS NULL "
                       "AND mailbox_message_id IS NULL AND reason IS NOT NULL)",
                       name='ck_mail_sync_messages_outcome_fields'),
    sa.ForeignKeyConstraint(['batch_id'], ['mail_sync_batches.id'], ),
    sa.ForeignKeyConstraint(['mailbox_message_id'], ['mailbox_messages.id'], ),
    sa.ForeignKeyConstraint(['sha256'], ['evidence_objects.sha256'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('provider_id', 'mailbox_ref', 'provider_message_id', 'revision',
                        name='uq_mail_sync_messages_key')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

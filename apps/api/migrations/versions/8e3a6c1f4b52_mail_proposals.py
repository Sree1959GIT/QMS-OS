"""mail proposals: facts drawn from stored mail originals by deterministic rules, for a human to accept or discard

Written by hand against the models at 5b9e2d7c4a18 (MVP-4 slice 4; R-129 A, R-144;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (d)).

Additive only: one new table. ``mail_proposals`` holds one row per (mailbox, original, rules, kind, span), unique, so
a replayed or duplicated message can never give a second set of proposals; CHECK constraints keep the kind, the
status, the span and the decision fields consistent. No existing table, row or constraint changes and nothing is
dropped.

Revision ID: 8e3a6c1f4b52
Revises: 5b9e2d7c4a18
Create Date: 2026-12-13 09:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '8e3a6c1f4b52'
down_revision: Union[str, Sequence[str], None] = '5b9e2d7c4a18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('mail_proposals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('mailbox_ref', sa.String(length=200), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('batch_id', sa.Integer(), nullable=False),
    sa.Column('rules', sa.String(length=32), nullable=False),
    sa.Column('parser', sa.String(length=32), nullable=False),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('span_start', sa.Integer(), nullable=False),
    sa.Column('span_end', sa.Integer(), nullable=False),
    sa.Column('value', sa.String(length=300), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("kind IN ('owner', 'due_date', 'commitment', 'complaint')", name='ck_mail_proposals_kind'),
    sa.CheckConstraint("status IN ('proposed', 'accepted', 'discarded')", name='ck_mail_proposals_status'),
    sa.CheckConstraint('span_start >= 0 AND span_end > span_start', name='ck_mail_proposals_span'),
    sa.CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                       "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL)",
                       name='ck_mail_proposals_decision'),
    sa.ForeignKeyConstraint(['batch_id'], ['mail_sync_batches.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['sha256'], ['evidence_objects.sha256'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('mailbox_ref', 'sha256', 'rules', 'kind', 'span_start', 'span_end',
                        name='uq_mail_proposals_fact')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

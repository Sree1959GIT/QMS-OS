"""vault notes: the last export of each note, and hand edits read back as proposals

Written by hand against the models at f45d7584bc7b (MVP-4 slice 9; R-133 A, R-149;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (h)).

Additive only: two new tables. ``vault_notes`` holds one row per (vault, revision), unique: the bytes last exported and
their SHA-256. ``vault_note_proposals`` holds what a hand edit changed, with CHECK constraints on the status, the
classification, the digest and the decision, which is never made by the vault's person. No trigger (as R-143, R-144,
R-146 to R-148). No existing table, row or constraint changes and nothing is dropped.

Revision ID: a91c3e5d7b26
Revises: f45d7584bc7b
Create Date: 2026-12-15 14:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'a91c3e5d7b26'
down_revision: Union[str, Sequence[str], None] = 'f45d7584bc7b'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('vault_notes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('vault_id', sa.String(length=64), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('note_sha256', sa.String(length=64), nullable=False),
    sa.Column('content', sa.Text(), nullable=False),
    sa.Column('handled_sha256', sa.String(length=64), nullable=True),
    sa.Column('exported_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('length(note_sha256) = 64', name='ck_vault_notes_sha256'),
    sa.ForeignKeyConstraint(['agent_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('vault_id', 'revision_id', name='uq_vault_notes_revision')
    )
    op.create_index('ix_vault_notes_agent', 'vault_notes', ['agent_id'], unique=False)
    op.create_table('vault_note_proposals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('vault_id', sa.String(length=64), nullable=False),
    sa.Column('agent_id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('base_sha256', sa.String(length=64), nullable=False),
    sa.Column('edited_sha256', sa.String(length=64), nullable=False),
    sa.Column('delta', sa.Text(), nullable=False),
    sa.Column('classification', sa.String(length=16), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('proposed', 'approved', 'rejected')", name='ck_vault_note_proposals_status'),
    sa.CheckConstraint("classification IN ('public', 'internal', 'confidential')",
                       name='ck_vault_note_proposals_classification'),
    sa.CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL) OR "
                       "(status <> 'proposed' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                       "decided_by_id <> person_id)", name='ck_vault_note_proposals_decision'),
    sa.CheckConstraint('length(digest) = 64', name='ck_vault_note_proposals_digest'),
    sa.ForeignKeyConstraint(['agent_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

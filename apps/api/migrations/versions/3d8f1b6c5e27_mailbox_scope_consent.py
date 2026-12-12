"""mailbox scopes: grant, owner opt-in, revocation; mail originals filed in mailboxes

Written by hand against the models at 9c2e6b4d1a70 (MVP-4 slice 2; R-127 A, R-142;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (b)).

Additive only: nullable columns on ``mailbox_scopes`` (declared empty since R-31) for the grant, the owner's opt-in,
the owner's withdrawal and the revocation; a partial unique index (one open scope per mailbox); and a new table
``mailbox_messages`` filing a stored mail original in one folder of one mailbox. No row changes, no constraint is
replaced and nothing is dropped.

Revision ID: 3d8f1b6c5e27
Revises: 9c2e6b4d1a70
Create Date: 2026-12-12 14:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = '3d8f1b6c5e27'
down_revision: Union[str, Sequence[str], None] = '9c2e6b4d1a70'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('mailbox_scopes', sa.Column('folders', sa.Text(), nullable=True))
    op.add_column('mailbox_scopes', sa.Column('granted_by_id', sa.Integer(), nullable=True))
    op.add_column('mailbox_scopes', sa.Column('opted_in_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('mailbox_scopes', sa.Column('opted_out_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('mailbox_scopes', sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('mailbox_scopes', sa.Column('revoked_by_id', sa.Integer(), nullable=True))
    op.create_foreign_key('mailbox_scopes_granted_by_id_fkey', 'mailbox_scopes', 'users', ['granted_by_id'], ['id'])
    op.create_foreign_key('mailbox_scopes_revoked_by_id_fkey', 'mailbox_scopes', 'users', ['revoked_by_id'], ['id'])
    op.create_index('uq_mailbox_scopes_open_mailbox', 'mailbox_scopes', ['mailbox_ref'], unique=True,
                    postgresql_where=sa.text('revoked_at IS NULL AND opted_out_at IS NULL'),
                    sqlite_where=sa.text('revoked_at IS NULL AND opted_out_at IS NULL'))
    op.create_table('mailbox_messages',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('mailbox_ref', sa.String(length=200), nullable=False),
    sa.Column('folder', sa.String(length=100), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('filed_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['sha256'], ['evidence_objects.sha256'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('mailbox_ref', 'folder', 'sha256', name='uq_mailbox_messages_mailbox_folder_sha256')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

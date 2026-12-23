"""versions of a connector's configuration and their two-person approval

Written by hand against the models at c3f8a1d75e20 (MVP-4 slice 13; R-130 A, R-153;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (e)).

Additive only: one new table. ``connector_versions`` holds one row per (connector, version), unique, with CHECK
constraints on the status, on who decided and when in each status, and on an approver who is not the proposer; a
partial unique index allows at most one approved version per connector. No trigger (as R-143, R-144, R-146, R-147). No
existing table, row or constraint changes and nothing is dropped.

Revision ID: e27b9c04f6a8
Revises: c3f8a1d75e20
Create Date: 2026-12-22 15:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'e27b9c04f6a8'
down_revision: Union[str, Sequence[str], None] = 'c3f8a1d75e20'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('connector_versions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('connector', sa.String(length=32), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('config_json', sa.Text(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('proposed_by_id', sa.Integer(), nullable=False),
    sa.Column('proposed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('approved_by_id', sa.Integer(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_by_id', sa.Integer(), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("status IN ('proposed', 'approved', 'superseded', 'revoked')",
                       name='ck_connector_versions_status'),
    sa.CheckConstraint('version >= 1', name='ck_connector_versions_version'),
    sa.CheckConstraint('length(digest) = 64', name='ck_connector_versions_digest'),
    sa.CheckConstraint('approved_by_id <> proposed_by_id', name='ck_connector_versions_two_people'),
    sa.CheckConstraint("(status = 'proposed' AND approved_by_id IS NULL AND approved_at IS NULL AND "
                       "ended_by_id IS NULL AND ended_at IS NULL) OR "
                       "(status = 'approved' AND approved_by_id IS NOT NULL AND approved_at IS NOT NULL AND "
                       "ended_by_id IS NULL AND ended_at IS NULL) OR "
                       "(status IN ('superseded', 'revoked') AND approved_by_id IS NOT NULL AND "
                       "approved_at IS NOT NULL AND ended_by_id IS NOT NULL AND ended_at IS NOT NULL)",
                       name='ck_connector_versions_decision'),
    sa.ForeignKeyConstraint(['proposed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['approved_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['ended_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('connector', 'version', name='uq_connector_versions_version')
    )
    op.create_index('uq_connector_versions_approved', 'connector_versions', ['connector'], unique=True,
                    postgresql_where=sa.text("status = 'approved'"), sqlite_where=sa.text("status = 'approved'"))


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

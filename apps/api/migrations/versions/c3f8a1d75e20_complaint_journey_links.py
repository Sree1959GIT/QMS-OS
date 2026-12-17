"""links from a complaint to the mail proposal it came from and to its reply drafts

Written by hand against the models at b84d2f6a1c93 (MVP-4 slice 11; R-135 A, R-136 A, R-151;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, sections (j) and (k)).

Additive only: two new tables. ``complaint_mail_sources`` holds the mail proposal a person accepted into a complaint,
one per complaint and one complaint per proposal (both unique), so the same proposal can never become two complaints;
``complaint_replies`` holds the complaint a reply draft answers, one complaint per draft (unique). No trigger (as
R-143, R-144, R-146, R-147). No existing table, row or constraint changes and nothing is dropped.

Revision ID: c3f8a1d75e20
Revises: b84d2f6a1c93
Create Date: 2026-12-16 21:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c3f8a1d75e20'
down_revision: Union[str, Sequence[str], None] = 'b84d2f6a1c93'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('complaint_mail_sources',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('complaint_id', sa.Integer(), nullable=False),
    sa.Column('proposal_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['complaint_id'], ['complaints.id'], ),
    sa.ForeignKeyConstraint(['proposal_id'], ['mail_proposals.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('complaint_id', name='uq_complaint_mail_sources_complaint'),
    sa.UniqueConstraint('proposal_id', name='uq_complaint_mail_sources_proposal')
    )
    op.create_table('complaint_replies',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('complaint_id', sa.Integer(), nullable=False),
    sa.Column('draft_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['complaint_id'], ['complaints.id'], ),
    sa.ForeignKeyConstraint(['draft_id'], ['message_drafts.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('draft_id', name='uq_complaint_replies_draft')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

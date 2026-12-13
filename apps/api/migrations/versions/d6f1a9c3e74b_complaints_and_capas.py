"""complaints and CAPAs: records with the section 9 work-item states, their evidence links and their transitions

Written by hand against the models at 8e3a6c1f4b52 (MVP-4 slice 6; R-135 A, R-146;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (j)).

Additive only: four new tables. ``complaints`` and ``capas`` hold the records (CHECK constraints on the status, the
version and the blocked state); ``complaint_evidence`` one link per (complaint, kind, ref_id), unique;
``work_item_transitions`` one row per (item kind, item id, version), unique, so two writers with the same expected
version can never both commit, with CHECK constraints tying the version to the expected version and the first row of
an item to version 1. No trigger (as R-143, R-144). No existing table, row or constraint changes and nothing is
dropped; the audit module's ``corrective_actions`` is untouched.

Revision ID: d6f1a9c3e74b
Revises: 8e3a6c1f4b52
Create Date: 2026-12-13 16:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd6f1a9c3e74b'
down_revision: Union[str, Sequence[str], None] = '8e3a6c1f4b52'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

STATES = ("'detected', 'triaged', 'proposed', 'evidence_checked', 'human_review', 'approved', "
          "'rejected', 'executed', 'independently_verified', 'closed', 'rework', 'blocked'")
BLOCKABLE = ("'detected', 'triaged', 'proposed', 'evidence_checked', 'human_review', 'approved', "
             "'rejected', 'executed', 'independently_verified', 'rework'")


def _record_columns() -> list:
    return [
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=24), nullable=False),
        sa.Column('summary', sa.String(length=300), nullable=False),
        sa.Column('detail', sa.Text(), nullable=False),
        sa.Column('owner_id', sa.Integer(), nullable=True),
        sa.Column('proposal', sa.Text(), nullable=True),
        sa.Column('due_date', sa.Date(), nullable=True),
        sa.Column('blocked_from', sa.String(length=24), nullable=True),
        sa.Column('approved_by_id', sa.Integer(), nullable=True),
        sa.Column('verified_by_id', sa.Integer(), nullable=True),
        sa.Column('closed_by_id', sa.Integer(), nullable=True),
        sa.Column('created_by_id', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), nullable=False),
    ]


def _record_constraints(table: str) -> list:
    return [
        sa.CheckConstraint(f"status IN ({STATES})", name=f'ck_{table}_status'),
        sa.CheckConstraint('version >= 1', name=f'ck_{table}_version'),
        sa.CheckConstraint("(status = 'blocked' AND blocked_from IS NOT NULL AND "
                           f"blocked_from IN ({BLOCKABLE})) OR "
                           "(status <> 'blocked' AND blocked_from IS NULL)", name=f'ck_{table}_blocked'),
        sa.ForeignKeyConstraint(['owner_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['approved_by_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['verified_by_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['closed_by_id'], ['users.id'], ),
        sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
    ]


def upgrade() -> None:
    op.create_table('complaints',
    sa.Column('id', sa.Integer(), nullable=False),
    *_record_columns(),
    *_record_constraints('complaints')
    )
    op.create_table('capas',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('complaint_id', sa.Integer(), nullable=False),
    *_record_columns(),
    *_record_constraints('capas'),
    sa.ForeignKeyConstraint(['complaint_id'], ['complaints.id'], )
    )
    op.create_table('complaint_evidence',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('complaint_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=24), nullable=False),
    sa.Column('ref_id', sa.Integer(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.CheckConstraint("kind IN ('mail_message', 'channel_event', 'voice_event', 'document_revision')",
                       name='ck_complaint_evidence_kind'),
    sa.CheckConstraint('length(sha256) = 64', name='ck_complaint_evidence_sha256'),
    sa.ForeignKeyConstraint(['complaint_id'], ['complaints.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('complaint_id', 'kind', 'ref_id', name='uq_complaint_evidence_link')
    )
    op.create_table('work_item_transitions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('item_kind', sa.String(length=16), nullable=False),
    sa.Column('item_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=24), nullable=False),
    sa.Column('from_status', sa.String(length=24), nullable=True),
    sa.Column('to_status', sa.String(length=24), nullable=False),
    sa.Column('expected_version', sa.Integer(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('actor_id', sa.Integer(), nullable=False),
    sa.Column('authority', sa.String(length=16), nullable=False),
    sa.Column('machine', sa.String(length=16), nullable=False),
    sa.Column('confirmed_digest', sa.String(length=64), nullable=True),
    sa.Column('payload_json', sa.Text(), nullable=False),
    sa.Column('payload_digest', sa.String(length=64), nullable=False),
    sa.Column('result_digest', sa.String(length=64), nullable=False),
    sa.Column('at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("item_kind IN ('complaint', 'capa')", name='ck_work_item_transitions_kind'),
    sa.CheckConstraint("authority IN ('registrant', 'MA', 'owner', 'verifier')",
                       name='ck_work_item_transitions_authority'),
    sa.CheckConstraint('version = expected_version + 1', name='ck_work_item_transitions_version'),
    sa.CheckConstraint("(expected_version = 0 AND action IN ('register', 'raise') AND from_status IS NULL "
                       "AND confirmed_digest IS NULL) OR (expected_version >= 1 AND action NOT IN ('register', "
                       "'raise') AND from_status IS NOT NULL AND confirmed_digest IS NOT NULL)",
                       name='ck_work_item_transitions_start'),
    sa.CheckConstraint('length(payload_digest) = 64 AND length(result_digest) = 64',
                       name='ck_work_item_transitions_digests'),
    sa.ForeignKeyConstraint(['actor_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('item_kind', 'item_id', 'version', name='uq_work_item_transitions_version')
    )


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

"""approval of technical connections up the reporting line, and the organisation's time zone

Written against the models at c3d80b5f2e17 (MVP-4 slice 14a; ADR 0012 (2) and (3), R-155, R-156, R-160;
docs/adr/0012-organisation-structure-and-connection-approval.md).

``connector_versions`` gets the proposer's position, the calendar the proposal keeps, the approving position, the use
limit, the holder's confirmation, the activation and why a version ended; two new tables hold the steps of the route and
the pauses. Its two CHECK constraints on the status and the decision are replaced by ones that allow three more
statuses, a reviewed change allowed by name in tests/test_migrations_static.py: every row that is valid today stays
valid. ``org_structure`` gets the time zone, empty until the organisation saves it. No row is changed: a version of
slice 13 keeps its status as history, has no position, and is never usable (OC-6).

Revision ID: d94e6a2b7f18
Revises: c3d80b5f2e17
Create Date: 2026-12-24 23:30:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'd94e6a2b7f18'
down_revision: Union[str, Sequence[str], None] = 'c3d80b5f2e17'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('org_structure', sa.Column('time_zone', sa.String(length=64), nullable=True))
    op.create_check_constraint('ck_org_structure_time_zone', 'org_structure',
                               "time_zone IS NULL OR (step_limit_days IS NOT NULL AND length(time_zone) BETWEEN 1 AND "
                               "64)")
    op.add_column('connector_versions', sa.Column('proposer_position_id', sa.Integer(), nullable=True))
    op.add_column('connector_versions', sa.Column('calendar_json', sa.Text(), nullable=True))
    op.add_column('connector_versions', sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('connector_versions', sa.Column('approving_position_id', sa.Integer(), nullable=True))
    op.add_column('connector_versions', sa.Column('approved_as_deputy', sa.Boolean(), nullable=True))
    op.add_column('connector_versions', sa.Column('use_by', sa.DateTime(timezone=True), nullable=True))
    op.add_column('connector_versions', sa.Column('confirmed_by_id', sa.Integer(), nullable=True))
    op.add_column('connector_versions', sa.Column('confirmed_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('connector_versions', sa.Column('activated_by_id', sa.Integer(), nullable=True))
    op.add_column('connector_versions', sa.Column('activated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('connector_versions', sa.Column('end_reason', sa.String(length=32), nullable=True))
    op.add_column('connector_versions', sa.Column('rejection_reason', sa.String(length=500), nullable=True))
    op.create_foreign_key('fk_connector_versions_proposer_position_id', 'connector_versions', 'org_positions',
                          ['proposer_position_id'], ['id'])
    op.create_foreign_key('fk_connector_versions_approving_position_id', 'connector_versions', 'org_positions',
                          ['approving_position_id'], ['id'])
    op.create_foreign_key('fk_connector_versions_confirmed_by_id', 'connector_versions', 'users',
                          ['confirmed_by_id'], ['id'])
    op.create_foreign_key('fk_connector_versions_activated_by_id', 'connector_versions', 'users',
                          ['activated_by_id'], ['id'])
    op.drop_constraint('ck_connector_versions_status', 'connector_versions', type_='check')
    op.create_check_constraint('ck_connector_versions_status', 'connector_versions',
                               "status IN ('proposed', 'approved', 'superseded', 'revoked', 'rejected', 'lapsed', "
                               "'void')")
    op.drop_constraint('ck_connector_versions_decision', 'connector_versions', type_='check')
    op.create_check_constraint('ck_connector_versions_decision', 'connector_versions',
                               "(status = 'proposed' AND approved_by_id IS NULL AND ended_by_id IS NULL AND ended_at "
                               "IS NULL) OR (status = 'approved' AND approved_by_id IS NOT NULL AND ended_by_id IS "
                               "NULL AND ended_at IS NULL) OR (status = 'superseded' AND ended_by_id IS NOT NULL AND "
                               "ended_at IS NOT NULL) OR (status = 'revoked' AND approved_by_id IS NOT NULL AND "
                               "ended_by_id IS NOT NULL AND ended_at IS NOT NULL) OR (status = 'rejected' AND "
                               "approved_by_id IS NULL AND ended_by_id IS NOT NULL AND ended_at IS NOT NULL AND "
                               "ended_by_id <> proposed_by_id AND rejection_reason IS NOT NULL) OR (status = "
                               "'lapsed' AND ended_by_id IS NULL AND ended_at IS NOT NULL AND end_reason IS NOT "
                               "NULL) OR (status = 'void' AND approved_by_id IS NULL AND ended_by_id IS NULL AND "
                               "ended_at IS NOT NULL AND end_reason IS NOT NULL)")
    op.create_check_constraint('ck_connector_versions_approval', 'connector_versions',
                               "(approved_by_id IS NULL) = (approved_at IS NULL)")
    op.create_check_constraint('ck_connector_versions_route', 'connector_versions',
                               "(proposer_position_id IS NULL AND calendar_json IS NULL AND checked_at IS NULL AND "
                               "approving_position_id IS NULL) OR (proposer_position_id IS NOT NULL AND "
                               "calendar_json IS NOT NULL AND checked_at IS NOT NULL AND (approving_position_id IS "
                               "NULL) = (approved_at IS NULL))")
    op.create_check_constraint('ck_connector_versions_given', 'connector_versions',
                               "(approving_position_id IS NULL AND approved_as_deputy IS NULL AND use_by IS NULL AND "
                               "confirmed_by_id IS NULL AND activated_by_id IS NULL) OR (approving_position_id IS "
                               "NOT NULL AND approved_as_deputy IS NOT NULL AND use_by IS NOT NULL)")
    op.create_check_constraint('ck_connector_versions_confirmation', 'connector_versions',
                               "(confirmed_by_id IS NULL AND confirmed_at IS NULL) OR (confirmed_by_id IS NOT NULL "
                               "AND confirmed_at IS NOT NULL AND approved_as_deputy AND confirmed_by_id <> "
                               "proposed_by_id)")
    op.create_check_constraint('ck_connector_versions_activation', 'connector_versions',
                               "(activated_by_id IS NULL AND activated_at IS NULL) OR (activated_by_id IS NOT NULL "
                               "AND activated_at IS NOT NULL AND activated_at < use_by)")
    op.create_table('connector_approval_steps',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('limit_days', sa.Integer(), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('outcome', sa.String(length=16), nullable=True),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('as_deputy', sa.Boolean(), nullable=True),
    sa.CheckConstraint('ordinal >= 1 AND limit_days BETWEEN 1 AND 30', name='ck_connector_approval_steps_numbers'),
    sa.CheckConstraint("(started_at IS NULL AND due_at IS NULL AND ended_at IS NULL AND outcome IS NULL AND "
                       "decided_by_id IS NULL AND as_deputy IS NULL) OR (started_at IS NOT NULL AND due_at IS NOT "
                       "NULL AND (outcome IS NULL) = (ended_at IS NULL) AND ((outcome IN ('approved', 'rejected') "
                       "AND decided_by_id IS NOT NULL AND as_deputy IS NOT NULL) OR ((outcome IS NULL OR outcome IN "
                       "('passed_over', 'ran_out', 'ended')) AND decided_by_id IS NULL AND as_deputy IS NULL)))",
                       name="ck_connector_approval_steps_outcome"),
    sa.ForeignKeyConstraint(['version_id'], ['connector_versions.id'], ),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('version_id', 'ordinal', name='uq_connector_approval_steps_ordinal'),
    sa.UniqueConstraint('version_id', 'position_id', name='uq_connector_approval_steps_position')
    )
    op.create_table('connector_pauses',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=False),
    sa.Column('reason', sa.String(length=32), nullable=False),
    sa.Column('paused_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('resumed_by_id', sa.Integer(), nullable=True),
    sa.Column('resumed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("(resumed_by_id IS NULL) = (resumed_at IS NULL)",
                       name="ck_connector_pauses_resumed"),
    sa.ForeignKeyConstraint(['version_id'], ['connector_versions.id'], ),
    sa.ForeignKeyConstraint(['resumed_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_connector_pauses_open', 'connector_pauses', ['version_id'], unique=True,
                    postgresql_where=sa.text('resumed_at IS NULL'), sqlite_where=sa.text('resumed_at IS NULL'))


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

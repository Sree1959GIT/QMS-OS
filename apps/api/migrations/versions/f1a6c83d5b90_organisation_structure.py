"""the organisation's structure: positions, reporting lines, holders, deputies, powers, limits and changes

Written against the models at e27b9c04f6a8 (MVP-4 slice 13b; R-154, R-158;
docs/adr/0012-organisation-structure-and-connection-approval.md, section (1)).

Additive only: seven new tables and one nullable column, ``holidays.removed_at``. CHECK constraints hold the ranges of
the limits, the dates and who may decide; partial unique indexes allow one topmost position, one current reporting line
per position, one holding without an end per position and one current power of a kind. Triggers refuse every DELETE and
any change to a closed row, a decided change or the content of a proposal. No existing row or constraint changes and
nothing is dropped.

Revision ID: f1a6c83d5b90
Revises: e27b9c04f6a8
Create Date: 2026-12-24 13:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'f1a6c83d5b90'
down_revision: Union[str, Sequence[str], None] = 'e27b9c04f6a8'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('holidays', sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True))
    op.create_table('org_structure',
    sa.Column('id', sa.Integer(), autoincrement=False, nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('step_limit_days', sa.Integer(), nullable=True),
    sa.Column('use_limit_days', sa.Integer(), nullable=True),
    sa.Column('working_week', sa.String(length=7), nullable=True),
    sa.CheckConstraint("id = 1",
                       name='ck_org_structure_one'),
    sa.CheckConstraint("version >= 1",
                       name='ck_org_structure_version'),
    sa.CheckConstraint("(step_limit_days IS NULL AND use_limit_days IS NULL AND working_week IS NULL) OR "
                       "(step_limit_days IS NOT NULL AND use_limit_days IS NOT NULL AND working_week IS NOT NULL AND"
                       " step_limit_days BETWEEN 1 AND 30 AND use_limit_days BETWEEN 1 AND 30 AND "
                       "length(working_week) = 7 AND working_week <> '0000000')",
                       name='ck_org_structure_limits'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('org_positions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('title', sa.String(length=120), nullable=False),
    sa.Column('department_id', sa.Integer(), nullable=True),
    sa.Column('topmost', sa.Boolean(), nullable=False),
    sa.Column('step_limit_days', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("step_limit_days BETWEEN 1 AND 30",
                       name='ck_org_positions_step_limit'),
    sa.CheckConstraint("closed_at IS NULL OR NOT topmost",
                       name='ck_org_positions_topmost_open'),
    sa.ForeignKeyConstraint(['department_id'], ['departments.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_org_positions_topmost', 'org_positions', ['topmost'], unique=True,
                    postgresql_where=sa.text('topmost'), sqlite_where=sa.text('topmost'))
    op.create_table('org_reporting_lines',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('above_id', sa.Integer(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("position_id <> above_id",
                       name='ck_org_reporting_lines_not_itself'),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.ForeignKeyConstraint(['above_id'], ['org_positions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_org_reporting_lines_current', 'org_reporting_lines', ['position_id'], unique=True,
                    postgresql_where=sa.text('closed_at IS NULL'), sqlite_where=sa.text('closed_at IS NULL'))
    op.create_table('org_position_holders',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("ends_at > starts_at",
                       name='ck_org_position_holders_dates'),
    sa.CheckConstraint("closed_at < ends_at",
                       name='ck_org_position_holders_closed'),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_org_position_holders_open', 'org_position_holders', ['position_id'], unique=True,
                    postgresql_where=sa.text('ends_at IS NULL AND closed_at IS NULL'),
                    sqlite_where=sa.text('ends_at IS NULL AND closed_at IS NULL'))
    op.create_table('org_position_deputies',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('person_id', sa.Integer(), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('ends_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("ends_at > starts_at",
                       name='ck_org_position_deputies_dates'),
    sa.CheckConstraint("closed_at < ends_at",
                       name='ck_org_position_deputies_closed'),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.ForeignKeyConstraint(['person_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('org_position_powers',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=False),
    sa.Column('action', sa.String(length=16), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('starts_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("action IN ('propose', 'approve')",
                       name='ck_org_position_powers_action'),
    sa.CheckConstraint("kind IN ('technical_connection')",
                       name='ck_org_position_powers_kind'),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_org_position_powers_current', 'org_position_powers', ['position_id', 'action', 'kind'],
                    unique=True, postgresql_where=sa.text('closed_at IS NULL'),
                    sqlite_where=sa.text('closed_at IS NULL'))
    op.create_table('org_structure_changes',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=32), nullable=False),
    sa.Column('position_id', sa.Integer(), nullable=True),
    sa.Column('change_json', sa.Text(), nullable=False),
    sa.Column('base_version', sa.Integer(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('proposed_by_id', sa.Integer(), nullable=False),
    sa.Column('proposed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('decided_by_id', sa.Integer(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.CheckConstraint("status IN ('proposed', 'approved', 'rejected')",
                       name='ck_org_structure_changes_status'),
    sa.CheckConstraint("length(digest) = 64",
                       name='ck_org_structure_changes_digest'),
    sa.CheckConstraint("decided_by_id <> proposed_by_id",
                       name='ck_org_structure_changes_two_people'),
    sa.CheckConstraint("(status = 'proposed' AND decided_by_id IS NULL AND decided_at IS NULL AND reason IS NULL) OR"
                       " (status = 'approved' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND reason IS"
                       " NULL) OR (status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL AND "
                       "reason IS NOT NULL)",
                       name='ck_org_structure_changes_decision'),
    sa.ForeignKeyConstraint(['position_id'], ['org_positions.id'], ),
    sa.ForeignKeyConstraint(['proposed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['decided_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.execute("CREATE FUNCTION org_structure_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE "
               "EXCEPTION 'organisation structure history is immutable (R-154)'; END $$")
    op.execute("CREATE TRIGGER org_structure_no_delete BEFORE DELETE ON org_structure FOR EACH ROW EXECUTE FUNCTION "
               "org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_positions_no_delete BEFORE DELETE ON org_positions FOR EACH ROW EXECUTE FUNCTION "
               "org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_positions_closed BEFORE UPDATE ON org_positions FOR EACH ROW WHEN (OLD.closed_at "
               "IS NOT NULL) EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_reporting_lines_no_delete BEFORE DELETE ON org_reporting_lines FOR EACH ROW "
               "EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_reporting_lines_close_only BEFORE UPDATE ON org_reporting_lines FOR EACH ROW WHEN"
               " (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND NEW.position_id ="
               " OLD.position_id AND NEW.above_id = OLD.above_id AND NEW.starts_at = OLD.starts_at)) EXECUTE "
               "FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_holders_no_delete BEFORE DELETE ON org_position_holders FOR EACH ROW "
               "EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_holders_close_only BEFORE UPDATE ON org_position_holders FOR EACH ROW "
               "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
               "NEW.position_id = OLD.position_id AND NEW.person_id = OLD.person_id AND NEW.starts_at = "
               "OLD.starts_at AND NEW.ends_at IS NOT DISTINCT FROM OLD.ends_at)) EXECUTE FUNCTION "
               "org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_deputies_no_delete BEFORE DELETE ON org_position_deputies FOR EACH ROW "
               "EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_deputies_close_only BEFORE UPDATE ON org_position_deputies FOR EACH ROW "
               "WHEN (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND "
               "NEW.position_id = OLD.position_id AND NEW.person_id = OLD.person_id AND NEW.starts_at = "
               "OLD.starts_at AND NEW.ends_at = OLD.ends_at)) EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_powers_no_delete BEFORE DELETE ON org_position_powers FOR EACH ROW "
               "EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_position_powers_close_only BEFORE UPDATE ON org_position_powers FOR EACH ROW WHEN"
               " (NOT (OLD.closed_at IS NULL AND NEW.closed_at IS NOT NULL AND NEW.id = OLD.id AND NEW.position_id ="
               " OLD.position_id AND NEW.action = OLD.action AND NEW.kind = OLD.kind AND NEW.starts_at = "
               "OLD.starts_at)) EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_structure_changes_no_delete BEFORE DELETE ON org_structure_changes FOR EACH ROW "
               "EXECUTE FUNCTION org_structure_rows_immutable()")
    op.execute("CREATE TRIGGER org_structure_changes_decided BEFORE UPDATE ON org_structure_changes FOR EACH ROW "
               "WHEN (OLD.status <> 'proposed' OR NEW.kind <> OLD.kind OR NEW.change_json <> OLD.change_json OR "
               "NEW.base_version <> OLD.base_version OR NEW.digest <> OLD.digest OR NEW.proposed_by_id <> "
               "OLD.proposed_by_id OR NEW.proposed_at <> OLD.proposed_at) EXECUTE FUNCTION "
               "org_structure_rows_immutable()")


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

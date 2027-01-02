"""the audit trail fixed in the database

Written by hand against the models at d94e6a2b7f18 (slice P1-1 of docs/adr/0013-production-1-plan.md; R-184). One
trigger function and two triggers on ``audit_events``: a row trigger refuses every UPDATE and DELETE, a statement
trigger refuses emptying the table as a whole, also when that comes by CASCADE from another table. No table, column or
row changes: the events that exist stay as they are. The owner of the database can still switch a trigger off, drop it
or drop the table.

Revision ID: 7b1f4d9c2e58
Revises: d94e6a2b7f18
Create Date: 2027-01-01 22:30:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = '7b1f4d9c2e58'
down_revision: Union[str, Sequence[str], None] = 'd94e6a2b7f18'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # R-184: the same statements as qms_os.models.AUDIT_FIXED_PG
    op.execute("CREATE FUNCTION audit_events_append_only() RETURNS trigger LANGUAGE plpgsql AS "
               "$$ BEGIN RAISE EXCEPTION 'audit_events is append-only: no event is changed or deleted (R-184)'; END $$")
    op.execute("CREATE TRIGGER audit_events_no_change BEFORE UPDATE OR DELETE ON audit_events "
               "FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()")
    op.execute("CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events "
               "FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()")


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

"""account admin and Quality Manager are two people

Written against the models at f1a6c83d5b90 (MVP-4 slice 13c; R-159;
docs/adr/0012-organisation-structure-and-connection-approval.md).

One function and two triggers on ``users`` refuse a row that becomes both ``account_admin`` and ``MA``. No table,
column, constraint or row is changed: a person who is both already stays both, silently changed by nobody, and is
listed by the ``access-segregation`` review until the operator or an org admin takes one of the two away.

Revision ID: c3d80b5f2e17
Revises: f1a6c83d5b90
Create Date: 2026-12-24 20:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'c3d80b5f2e17'
down_revision: Union[str, Sequence[str], None] = 'f1a6c83d5b90'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE FUNCTION users_it_or_quality() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE "
               "EXCEPTION 'one person cannot be both account admin and Quality Manager (R-159)'; END $$")
    op.execute("CREATE TRIGGER users_it_or_quality_new BEFORE INSERT ON users FOR EACH ROW "
               "WHEN (NEW.platform_role = 'account_admin' AND NEW.role = 'MA') EXECUTE FUNCTION "
               "users_it_or_quality()")
    op.execute("CREATE TRIGGER users_it_or_quality_change BEFORE UPDATE ON users FOR EACH ROW "
               "WHEN (NEW.platform_role = 'account_admin' AND NEW.role = 'MA' AND "
               "NOT (OLD.platform_role = 'account_admin' AND OLD.role = 'MA')) EXECUTE FUNCTION "
               "users_it_or_quality()")


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

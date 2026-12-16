"""the complaint_intake role profile name

Written by hand against the models at a91c3e5d7b26 (MVP-4 slice 10; R-137 A, R-150;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (l)).

One change, reviewed under R-150 (the same review as R-94) and allowed by name in tests/test_migrations_static.py: the
CHECK constraint ``ck_agent_role_profiles_key`` is replaced by one that allows both earlier names plus
``complaint_intake`` (16 characters, the column's width). No table, column, trigger or row is changed or removed.

Revision ID: b84d2f6a1c93
Revises: a91c3e5d7b26
Create Date: 2026-12-16 17:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = 'b84d2f6a1c93'
down_revision: Union[str, Sequence[str], None] = 'a91c3e5d7b26'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint('ck_agent_role_profiles_key', 'agent_role_profiles', type_='check')
    op.create_check_constraint('ck_agent_role_profiles_key', 'agent_role_profiles',
                               "profile_key IN ('quality', 'project', 'complaint_intake')")


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

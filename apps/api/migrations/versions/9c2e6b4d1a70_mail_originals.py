"""mail originals: message/rfc822 in the interim evidence store

Written by hand against the models at a7e3c5d29f14 (MVP-4 slice 1; R-126 A, R-141;
docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md, section (a)).

One reviewed, non-additive change (R-126 A, R-141, as R-97 for DOCX and R-115 for audio/ogg), allowed by name in
tests/test_migrations_static.py: the CHECK constraint ``ck_evidence_objects_mime`` is replaced by one that allows
every earlier value plus ``message/rfc822``. No table, column or other change (``mime`` is already 128 characters;
parsed mail is rebuilt from the original and not stored in slice 1).

Revision ID: 9c2e6b4d1a70
Revises: a7e3c5d29f14
Create Date: 2026-12-12 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op


revision: str = '9c2e6b4d1a70'
down_revision: Union[str, Sequence[str], None] = 'a7e3c5d29f14'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint('ck_evidence_objects_mime', 'evidence_objects', type_='check')
    op.create_check_constraint(
        'ck_evidence_objects_mime', 'evidence_objects',
        "mime IN ('text/plain', 'text/markdown', 'application/json', 'application/pdf', "
        "'image/png', 'application/vnd.openxmlformats-officedocument.wordprocessingml.document', "
        "'audio/ogg', 'message/rfc822')")


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

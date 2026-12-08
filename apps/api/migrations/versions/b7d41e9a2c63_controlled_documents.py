"""controlled documents, revisions, approvals, grants and obsoletions

Written by hand against the models at f06d2c9357ad (MVP-2 slices 1 and 2; R-85, R-86, R-93;
docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md, sections (b) and (g)). Additive only: tables documents,
document_revisions, document_revision_approvals, document_grants and document_obsoletions, with CHECK constraints on
their value columns (declared on the models too). document_chunks is MVP-2 slice 3 and is not created here.

Added by hand (R-85, R-86): trigger functions and triggers that let a document change only from active to obsolete,
freeze an approved, superseded or obsolete revision (the only changes allowed are approved -> superseded and approved
-> obsolete, content columns unchanged), refuse DELETE of documents, revisions and obsoletions, and refuse UPDATE and
DELETE of approval rows and of decided obsoletions. They do not stop a database owner from emptying a table as a whole
or dropping it. The names are on the guard's allowlist (tests/test_migrations_static.py, R-63); the statements equal
qms_os.models.DOCUMENTS_IMMUTABLE_PG.

Revision ID: b7d41e9a2c63
Revises: f06d2c9357ad
Create Date: 2026-12-08 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7d41e9a2c63'
down_revision: Union[str, Sequence[str], None] = 'f06d2c9357ad'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CLASSIFICATION = "classification IN ('public', 'internal', 'confidential')"


def upgrade() -> None:
    op.create_table('documents',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('doc_ref', sa.String(length=64), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('owning_department_id', sa.Integer(), nullable=False),
    sa.Column('classification', sa.String(length=16), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('obsoleted_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint(CLASSIFICATION, name='ck_documents_classification'),
    sa.CheckConstraint("status IN ('active', 'obsolete')", name='ck_documents_status'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['owning_department_id'], ['departments.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('doc_ref', name='uq_documents_doc_ref')
    )
    op.create_table('document_revisions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.Column('revision_label', sa.String(length=32), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('effective_date', sa.Date(), nullable=True),
    sa.Column('expiry_date', sa.Date(), nullable=True),
    sa.Column('classification', sa.String(length=16), nullable=False),
    sa.Column('evidence_sha256', sa.String(length=64), nullable=False),
    sa.Column('mime_type', sa.String(length=128), nullable=False),
    sa.Column('submitted_digest', sa.String(length=64), nullable=True),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('submitted_by_id', sa.Integer(), nullable=True),
    sa.Column('superseded_by_revision_id', sa.Integer(), nullable=True),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'approved', 'superseded', 'obsolete')",
                       name='ck_document_revisions_status'),
    sa.CheckConstraint(CLASSIFICATION, name='ck_document_revisions_classification'),
    sa.CheckConstraint('expiry_date IS NULL OR expiry_date > effective_date', name='ck_document_revisions_expiry'),
    sa.CheckConstraint('length(evidence_sha256) = 64', name='ck_document_revisions_evidence_sha256'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['submitted_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['superseded_by_revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('document_id', 'revision_label', name='uq_document_revisions_label')
    )
    op.create_table('document_revision_approvals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('approver_id', sa.Integer(), nullable=False),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('effective_date', sa.Date(), nullable=False),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('revision_id', name='uq_document_revision_approvals_revision')
    )
    op.create_table('document_grants',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('role', sa.String(length=16), nullable=False),
    sa.Column('max_classification', sa.String(length=16), nullable=False),
    sa.Column('granted_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("max_classification IN ('public', 'internal', 'confidential')",
                       name='ck_document_grants_max_classification'),
    sa.CheckConstraint("role IN ('MA', 'AUDITOR', 'AUDITEE', 'MD', 'VIEWER')", name='ck_document_grants_role'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('document_obsoletions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('document_id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('reason', sa.String(length=500), nullable=False),
    sa.Column('proposed_by_id', sa.Integer(), nullable=False),
    sa.Column('proposed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('approver_id', sa.Integer(), nullable=True),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['proposed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('document_id', name='uq_document_obsoletions_document')
    )
    op.execute('CREATE FUNCTION document_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTI'
               "ON 'document rows are immutable (R-85)'; END $$")
    op.execute("CREATE FUNCTION document_frozen() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF OLD.status = 'acti"
               "ve' AND NEW.status = 'obsolete' AND NEW.obsoleted_at IS NOT NULL AND NEW.doc_ref = OLD.doc_ref AND N"
               'EW.title = OLD.title AND NEW.owning_department_id = OLD.owning_department_id AND NEW.classification '
               '= OLD.classification AND NEW.created_by_id = OLD.created_by_id THEN RETURN NEW; END IF; RAISE EXCEPT'
               "ION 'a document changes only from active to obsolete (R-85)'; END $$")
    op.execute('CREATE FUNCTION document_revision_frozen() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF OLD.statu'
               "s = 'approved' AND ((NEW.status = 'superseded' AND NEW.superseded_by_revision_id IS NOT NULL) OR (NE"
               "W.status = 'obsolete' AND NEW.superseded_by_revision_id IS NOT DISTINCT FROM OLD.superseded_by_revis"
               'ion_id)) AND NEW.document_id = OLD.document_id AND NEW.revision_label = OLD.revision_label AND NEW.e'
               'ffective_date IS NOT DISTINCT FROM OLD.effective_date AND NEW.expiry_date IS NOT DISTINCT FROM OLD.e'
               'xpiry_date AND NEW.classification = OLD.classification AND NEW.evidence_sha256 = OLD.evidence_sha256'
               ' AND NEW.mime_type = OLD.mime_type AND NEW.submitted_digest IS NOT DISTINCT FROM OLD.submitted_diges'
               "t AND NEW.created_by_id = OLD.created_by_id THEN RETURN NEW; END IF; RAISE EXCEPTION 'an approved, s"
               "uperseded or obsolete document revision is frozen (R-85)'; END $$")
    op.execute('CREATE TRIGGER document_frozen BEFORE UPDATE ON documents FOR EACH ROW EXECUTE FUNCTION document_fro'
               'zen()')
    op.execute('CREATE TRIGGER documents_no_delete BEFORE DELETE ON documents FOR EACH ROW EXECUTE FUNCTION document'
               '_rows_immutable()')
    op.execute('CREATE TRIGGER document_revision_frozen BEFORE UPDATE ON document_revisions FOR EACH ROW WHEN (OLD.s'
               "tatus IN ('approved', 'superseded', 'obsolete')) EXECUTE FUNCTION document_revision_frozen()")
    op.execute('CREATE TRIGGER document_revisions_no_delete BEFORE DELETE ON document_revisions FOR EACH ROW EXECUTE'
               ' FUNCTION document_rows_immutable()')
    op.execute('CREATE TRIGGER document_revision_approvals_immutable BEFORE UPDATE OR DELETE ON document_revision_ap'
               'provals FOR EACH ROW EXECUTE FUNCTION document_rows_immutable()')
    op.execute('CREATE TRIGGER document_obsoletions_decided BEFORE UPDATE ON document_obsoletions FOR EACH ROW WHEN '
               '(OLD.approved_at IS NOT NULL) EXECUTE FUNCTION document_rows_immutable()')
    op.execute('CREATE TRIGGER document_obsoletions_no_delete BEFORE DELETE ON document_obsoletions FOR EACH ROW EXE'
               'CUTE FUNCTION document_rows_immutable()')


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

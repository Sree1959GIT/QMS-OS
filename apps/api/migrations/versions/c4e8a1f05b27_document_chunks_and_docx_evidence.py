"""document ingestions, chunks, the retrieval index, and DOCX in the evidence store

Written by hand against the models at b7d41e9a2c63 (MVP-2 slice 3; R-83, R-88, R-94;
docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md, sections (a) and (c)).

Additive: tables document_ingestions, document_chunks (with ``search_vector``, a stored tsvector over
``to_tsvector('simple', text)`` and a GIN index, PostgreSQL only; listed in qms_os.models.PG_ONLY_SCHEMA) and
retrieval_index_entries; triggers that refuse UPDATE and DELETE of ingestions and chunks (names on the guard's
allowlist, R-63; statements equal qms_os.models.CHUNKS_IMMUTABLE_PG).

The one non-additive change, reviewed under R-94 (a reviewed change to R-50) and allowed by name in
tests/test_migrations_static.py: ``evidence_objects.mime`` is widened from 64 to 128 characters (the DOCX type has
71) and its CHECK constraint ``ck_evidence_objects_mime`` is replaced by one that allows every earlier value plus
the DOCX type. No row is changed or removed.

Revision ID: c4e8a1f05b27
Revises: b7d41e9a2c63
Create Date: 2026-12-08 18:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = 'c4e8a1f05b27'
down_revision: Union[str, Sequence[str], None] = 'b7d41e9a2c63'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column('evidence_objects', 'mime', existing_type=sa.String(length=64), type_=sa.String(length=128),
                    existing_nullable=False)
    op.drop_constraint('ck_evidence_objects_mime', 'evidence_objects', type_='check')
    op.create_check_constraint(
        'ck_evidence_objects_mime', 'evidence_objects',
        "mime IN ('text/plain', 'text/markdown', 'application/json', 'application/pdf', 'image/png', "
        "'application/vnd.openxmlformats-officedocument.wordprocessingml.document')")
    op.create_table('document_ingestions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('ingester_version', sa.String(length=32), nullable=False),
    sa.Column('text_sha256', sa.String(length=64), nullable=False),
    sa.Column('text_length', sa.Integer(), nullable=False),
    sa.Column('chunk_count', sa.Integer(), nullable=False),
    sa.Column('ingested_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint('length(text_sha256) = 64', name='ck_document_ingestions_text_sha256'),
    sa.CheckConstraint('chunk_count >= 0', name='ck_document_ingestions_chunk_count'),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('revision_id', 'ingester_version', name='uq_document_ingestions_revision_version')
    )
    op.create_table('document_chunks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('ingester_version', sa.String(length=32), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('section', sa.String(length=300), nullable=True),
    sa.Column('page', sa.Integer(), nullable=True),
    sa.Column('char_start', sa.Integer(), nullable=False),
    sa.Column('char_end', sa.Integer(), nullable=False),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('sha256', sa.String(length=64), nullable=False),
    sa.Column('search_vector', postgresql.TSVECTOR(),
              sa.Computed("to_tsvector('simple'::regconfig, text)", persisted=True), nullable=True),
    sa.CheckConstraint('char_start >= 0 AND char_end > char_start', name='ck_document_chunks_span'),
    sa.CheckConstraint('length(sha256) = 64', name='ck_document_chunks_sha256'),
    sa.CheckConstraint('page IS NULL OR page >= 1', name='ck_document_chunks_page'),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('revision_id', 'ingester_version', 'ordinal', name='uq_document_chunks_ordinal')
    )
    op.create_index('ix_document_chunks_search_vector', 'document_chunks', ['search_vector'],
                    postgresql_using='gin')
    op.create_table('retrieval_index_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('adapter_id', sa.String(length=32), nullable=False),
    sa.Column('revision_id', sa.Integer(), nullable=False),
    sa.Column('ingester_version', sa.String(length=32), nullable=False),
    sa.Column('indexed_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('removed_at', sa.DateTime(timezone=True), nullable=True),
    sa.ForeignKeyConstraint(['revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.execute('CREATE TRIGGER document_ingestions_immutable BEFORE UPDATE OR DELETE ON document_ingestions FOR EAC'
               'H ROW EXECUTE FUNCTION document_rows_immutable()')
    op.execute('CREATE TRIGGER document_chunks_immutable BEFORE UPDATE OR DELETE ON document_chunks FOR EACH ROW EX'
               'ECUTE FUNCTION document_rows_immutable()')


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

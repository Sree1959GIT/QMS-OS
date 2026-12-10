"""skill registry and Hermes role profiles as governed records

Written by hand against the models at d2a7c4e91f06 (MVP-2 slice 7; R-92, R-101;
docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md, section (f)).

Additive: tables skills, skill_versions (manifest stored as the canonical JSON it was digested from),
skill_version_approvals, skill_review_flags, agent_role_profiles, agent_role_profile_skills,
agent_role_profile_approvals and agent_profile_attachments (with a partial unique index: one active attachment per
agent), and functions and triggers that refuse DELETE everywhere, UPDATE of approvals, flags and profile skills, and
any UPDATE of a skill version, role profile or attachment other than its permitted steps (names on the guard's
allowlist, R-63; statements equal qms_os.models.SKILLS_IMMUTABLE_PG).

Revision ID: e5b19c3a7d42
Revises: d2a7c4e91f06
Create Date: 2026-12-09 22:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'e5b19c3a7d42'
down_revision: Union[str, Sequence[str], None] = 'd2a7c4e91f06'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GOVERNED = "status IN ('proposed', 'reviewed', 'approved', 'retired')"
CLASSES = "('public', 'internal', 'confidential')"


def upgrade() -> None:
    op.create_table('skills',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('skill_key', sa.String(length=64), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('skill_key', name='uq_skills_skill_key')
    )
    op.create_table('skill_versions',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('skill_id', sa.Integer(), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('manifest_json', sa.Text(), nullable=False),
    sa.Column('process_owner_id', sa.Integer(), nullable=False),
    sa.Column('source_document_id', sa.Integer(), nullable=False),
    sa.Column('source_revision_id', sa.Integer(), nullable=False),
    sa.Column('allowed_data_class', sa.String(length=16), nullable=False),
    sa.Column('review_due', sa.Date(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('reviewed_by_id', sa.Integer(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('retired_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('superseded_by_version_id', sa.Integer(), nullable=True),
    sa.CheckConstraint(GOVERNED, name='ck_skill_versions_status'),
    sa.CheckConstraint('allowed_data_class IN ' + CLASSES, name='ck_skill_versions_data_class'),
    sa.CheckConstraint('length(digest) = 64', name='ck_skill_versions_digest'),
    sa.CheckConstraint('version_no >= 1', name='ck_skill_versions_version_no'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['process_owner_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['reviewed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['skill_id'], ['skills.id'], ),
    sa.ForeignKeyConstraint(['source_document_id'], ['documents.id'], ),
    sa.ForeignKeyConstraint(['source_revision_id'], ['document_revisions.id'], ),
    sa.ForeignKeyConstraint(['superseded_by_version_id'], ['skill_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('skill_id', 'version_no', name='uq_skill_versions_version')
    )
    op.create_table('skill_version_approvals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('skill_version_id', sa.Integer(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('approver_id', sa.Integer(), nullable=False),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['skill_version_id'], ['skill_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('skill_version_id', name='uq_skill_version_approvals_version')
    )
    op.create_table('skill_review_flags',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('skill_version_id', sa.Integer(), nullable=False),
    sa.Column('source_revision_id', sa.Integer(), nullable=False),
    sa.Column('reason', sa.String(length=32), nullable=False),
    sa.Column('flagged_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("reason IN ('source_superseded', 'source_obsolete')", name='ck_skill_review_flags_reason'),
    sa.ForeignKeyConstraint(['skill_version_id'], ['skill_versions.id'], ),
    sa.ForeignKeyConstraint(['source_revision_id'], ['document_revisions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('skill_version_id', 'source_revision_id', 'reason', name='uq_skill_review_flags_flag')
    )
    op.create_table('agent_role_profiles',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('profile_key', sa.String(length=16), nullable=False),
    sa.Column('version_no', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=16), nullable=False),
    sa.Column('purpose', sa.String(length=1000), nullable=False),
    sa.Column('max_classification', sa.String(length=16), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('created_by_id', sa.Integer(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('reviewed_by_id', sa.Integer(), nullable=True),
    sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('retired_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('superseded_by_profile_id', sa.Integer(), nullable=True),
    sa.CheckConstraint("profile_key IN ('quality', 'project')", name='ck_agent_role_profiles_key'),
    sa.CheckConstraint(GOVERNED, name='ck_agent_role_profiles_status'),
    sa.CheckConstraint('max_classification IN ' + CLASSES, name='ck_agent_role_profiles_max_classification'),
    sa.CheckConstraint('length(digest) = 64', name='ck_agent_role_profiles_digest'),
    sa.CheckConstraint('version_no >= 1', name='ck_agent_role_profiles_version_no'),
    sa.ForeignKeyConstraint(['created_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['reviewed_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['superseded_by_profile_id'], ['agent_role_profiles.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('profile_key', 'version_no', name='uq_agent_role_profiles_version')
    )
    op.create_table('agent_role_profile_skills',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('role_profile_id', sa.Integer(), nullable=False),
    sa.Column('skill_version_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['role_profile_id'], ['agent_role_profiles.id'], ),
    sa.ForeignKeyConstraint(['skill_version_id'], ['skill_versions.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('role_profile_id', 'skill_version_id', name='uq_agent_role_profile_skills')
    )
    op.create_table('agent_role_profile_approvals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('role_profile_id', sa.Integer(), nullable=False),
    sa.Column('digest', sa.String(length=64), nullable=False),
    sa.Column('approver_id', sa.Integer(), nullable=False),
    sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['approver_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['role_profile_id'], ['agent_role_profiles.id'], ),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('role_profile_id', name='uq_agent_role_profile_approvals_profile')
    )
    op.create_table('agent_profile_attachments',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('agent_profile_id', sa.Integer(), nullable=False),
    sa.Column('role_profile_id', sa.Integer(), nullable=False),
    sa.Column('attached_by_id', sa.Integer(), nullable=False),
    sa.Column('attached_at', sa.DateTime(timezone=True), nullable=False),
    sa.Column('detached_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('detached_by_id', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['agent_profile_id'], ['agent_profiles.id'], ),
    sa.ForeignKeyConstraint(['attached_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['detached_by_id'], ['users.id'], ),
    sa.ForeignKeyConstraint(['role_profile_id'], ['agent_role_profiles.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('uq_agent_profile_attachments_active_agent', 'agent_profile_attachments', ['agent_profile_id'],
                    unique=True, postgresql_where=sa.text('detached_at IS NULL'),
                    sqlite_where=sa.text('detached_at IS NULL'))
    op.execute("CREATE FUNCTION skill_rows_immutable() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE "
               "EXCEPTION 'skill registry rows are immutable (R-92)'; END $$")
    op.execute("CREATE FUNCTION skill_version_steps() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF "
               "NEW.skill_id = OLD.skill_id AND NEW.version_no = OLD.version_no AND NEW.manifest_json = "
               "OLD.manifest_json AND NEW.process_owner_id = OLD.process_owner_id AND NEW.source_document_id = "
               "OLD.source_document_id AND NEW.source_revision_id = OLD.source_revision_id AND "
               "NEW.allowed_data_class = OLD.allowed_data_class AND NEW.review_due = OLD.review_due AND "
               "NEW.digest = OLD.digest AND NEW.created_by_id = OLD.created_by_id AND NEW.created_at = "
               "OLD.created_at AND ((OLD.status = 'proposed' AND NEW.status = 'reviewed' AND OLD.reviewed_by_id "
               "IS NULL AND NEW.reviewed_by_id IS NOT NULL AND NEW.reviewed_at IS NOT NULL AND NEW.retired_at IS "
               "NULL AND NEW.superseded_by_version_id IS NULL) OR (OLD.status = 'reviewed' AND NEW.status = "
               "'approved' AND NEW.reviewed_by_id = OLD.reviewed_by_id AND NEW.reviewed_at = OLD.reviewed_at AND "
               "NEW.retired_at IS NULL AND NEW.superseded_by_version_id IS NULL) OR (OLD.status = 'approved' AND "
               "NEW.status = 'retired' AND NEW.reviewed_by_id = OLD.reviewed_by_id AND NEW.reviewed_at = "
               "OLD.reviewed_at AND NEW.retired_at IS NOT NULL AND OLD.superseded_by_version_id IS NULL)) THEN "
               "RETURN NEW; END IF; RAISE EXCEPTION 'a skill version changes only proposed, reviewed, approved, "
               "retired (R-92)'; END $$")
    op.execute("CREATE FUNCTION agent_role_profile_steps() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF "
               "NEW.profile_key = OLD.profile_key AND NEW.version_no = OLD.version_no AND NEW.purpose = "
               "OLD.purpose AND NEW.max_classification = OLD.max_classification AND NEW.digest = OLD.digest AND "
               "NEW.created_by_id = OLD.created_by_id AND NEW.created_at = OLD.created_at AND ((OLD.status = "
               "'proposed' AND NEW.status = 'reviewed' AND OLD.reviewed_by_id IS NULL AND NEW.reviewed_by_id IS "
               "NOT NULL AND NEW.reviewed_at IS NOT NULL AND NEW.retired_at IS NULL AND "
               "NEW.superseded_by_profile_id IS NULL) OR (OLD.status = 'reviewed' AND NEW.status = 'approved' "
               "AND NEW.reviewed_by_id = OLD.reviewed_by_id AND NEW.reviewed_at = OLD.reviewed_at AND "
               "NEW.retired_at IS NULL AND NEW.superseded_by_profile_id IS NULL) OR (OLD.status = 'approved' AND "
               "NEW.status = 'retired' AND NEW.reviewed_by_id = OLD.reviewed_by_id AND NEW.reviewed_at = "
               "OLD.reviewed_at AND NEW.retired_at IS NOT NULL AND OLD.superseded_by_profile_id IS NULL)) THEN "
               "RETURN NEW; END IF; RAISE EXCEPTION 'a role profile changes only proposed, reviewed, approved, "
               "retired (R-92)'; END $$")
    op.execute("CREATE FUNCTION agent_profile_attachment_detach() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN "
               "IF OLD.detached_at IS NULL AND NEW.detached_at IS NOT NULL AND NEW.detached_by_id IS NOT NULL "
               "AND NEW.agent_profile_id = OLD.agent_profile_id AND NEW.role_profile_id = OLD.role_profile_id "
               "AND NEW.attached_by_id = OLD.attached_by_id AND NEW.attached_at = OLD.attached_at THEN RETURN "
               "NEW; END IF; RAISE EXCEPTION 'an attachment changes only by being detached (R-101)'; END $$")
    op.execute('CREATE TRIGGER skills_immutable BEFORE UPDATE OR DELETE ON skills FOR EACH ROW EXECUTE FUNCTION '
               'skill_rows_immutable()')
    op.execute('CREATE TRIGGER skill_version_steps BEFORE UPDATE ON skill_versions FOR EACH ROW EXECUTE FUNCTION '
               'skill_version_steps()')
    op.execute('CREATE TRIGGER skill_versions_no_delete BEFORE DELETE ON skill_versions FOR EACH ROW EXECUTE '
               'FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER skill_version_approvals_immutable BEFORE UPDATE OR DELETE ON '
               'skill_version_approvals FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER skill_review_flags_immutable BEFORE UPDATE OR DELETE ON skill_review_flags FOR '
               'EACH ROW EXECUTE FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER agent_role_profile_steps BEFORE UPDATE ON agent_role_profiles FOR EACH ROW '
               'EXECUTE FUNCTION agent_role_profile_steps()')
    op.execute('CREATE TRIGGER agent_role_profiles_no_delete BEFORE DELETE ON agent_role_profiles FOR EACH ROW '
               'EXECUTE FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER agent_role_profile_skills_immutable BEFORE UPDATE OR DELETE ON '
               'agent_role_profile_skills FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER agent_role_profile_approvals_immutable BEFORE UPDATE OR DELETE ON '
               'agent_role_profile_approvals FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()')
    op.execute('CREATE TRIGGER agent_profile_attachment_detach BEFORE UPDATE ON agent_profile_attachments FOR '
               'EACH ROW EXECUTE FUNCTION agent_profile_attachment_detach()')
    op.execute('CREATE TRIGGER agent_profile_attachments_no_delete BEFORE DELETE ON agent_profile_attachments '
               'FOR EACH ROW EXECUTE FUNCTION skill_rows_immutable()')


def downgrade() -> None:
    # No destructive downgrade: records are never deleted (docs/DECISIONS.md D-14). A reviewed,
    # non-destructive downgrade may replace this only with Admin authorisation.
    raise NotImplementedError("downgrade is not supported; restore from a backup instead")

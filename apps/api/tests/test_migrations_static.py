"""Static checks on the Alembic migrations (no database or Alembic needed, so these run in CI).

Records are never deleted (docs/DECISIONS.md D-14): no migration drops a table or column or deletes rows, and every
downgrade() raises instead of undoing the schema. Upgrades are additive: they only create tables, keys and indexes or
add columns that existing rows can satisfy (nullable or with a server default). The one raw-SQL exception is
``op.execute`` of a literal ``CREATE FUNCTION`` or ``CREATE TRIGGER`` statement whose name is in ``DB_OBJECTS`` (R-52,
R-63: the triggers that make evidence and workflow rows immutable); ``CREATE OR REPLACE``, any other statement, any
other name and any non-literal argument fail here. Function bodies are not inspected: a new name needs a reviewed
change to ``DB_OBJECTS``. The word TRUNCATE is allowed in one statement only, by its full text: the trigger that refuses
it on ``audit_events`` (R-184).
"""
import ast
import re
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[1] / "migrations" / "versions"
DESTRUCTIVE_OPS = {"drop_table", "drop_column"}
ADDITIVE_OPS = {"create_table", "add_column", "create_foreign_key", "create_index", "create_unique_constraint"}
EXECUTE_ALLOWED = re.compile(r"CREATE (FUNCTION|TRIGGER) ([a-z_]+)[ (]")
DB_OBJECTS = {                    # R-63: every function and trigger a migration may create, by name
    "evidence_objects_immutable",                                                       # R-52
    "workflow_rows_immutable", "workflow_version_frozen", "workflow_versions_no_delete",
    "workflow_approvals_immutable",                                                     # R-58
    "workflow_case_migrations_decided", "workflow_case_migrations_no_delete",           # R-61
    "document_rows_immutable", "document_frozen", "document_revision_frozen", "documents_no_delete",
    "document_revisions_no_delete", "document_revision_approvals_immutable", "document_obsoletions_decided",
    "document_obsoletions_no_delete",                                                   # R-85, R-86
    "document_ingestions_immutable", "document_chunks_immutable",                       # R-85, R-88
    "agent_channel_rows_immutable", "agent_channel_events_immutable",                   # R-100
    "skill_rows_immutable", "skill_version_steps", "agent_role_profile_steps", "agent_profile_attachment_detach",
    "skills_immutable", "skill_versions_no_delete", "skill_version_approvals_immutable",
    "skill_review_flags_immutable", "agent_role_profiles_no_delete", "agent_role_profile_skills_immutable",
    "agent_role_profile_approvals_immutable", "agent_profile_attachments_no_delete",     # R-92, R-101
    "voice_rows_immutable", "voice_enrolment_revoke", "voice_events_immutable", "voice_transcripts_immutable",
    "voice_channel_enrolments_no_delete", "voice_channel_enrolment_revoke",                # R-115
    "org_structure_rows_immutable", "org_structure_no_delete", "org_positions_no_delete", "org_positions_closed",
    "org_reporting_lines_no_delete", "org_reporting_lines_close_only", "org_position_holders_no_delete",
    "org_position_holders_close_only", "org_position_deputies_no_delete", "org_position_deputies_close_only",
    "org_position_powers_no_delete", "org_position_powers_close_only", "org_structure_changes_no_delete",
    "org_structure_changes_decided",                                                       # R-158
    "users_it_or_quality", "users_it_or_quality_new", "users_it_or_quality_change",        # R-159
    "audit_events_append_only", "audit_events_no_change", "audit_events_no_truncate",      # R-184
}
# R-94 (a reviewed change to R-50): the only non-additive operations any migration may use, by migration and target.
# Widening evidence_objects.mime and replacing its CHECK constraint by a superset lets the store hold DOCX; no row
# changes. A new entry needs the same review.
REVIEWED_CHANGES = {
    "c4e8a1f05b27_document_chunks_and_docx_evidence.py": {
        ("alter_column", "evidence_objects", "mime"),
        ("drop_constraint", "ck_evidence_objects_mime", "evidence_objects"),
        ("create_check_constraint", "ck_evidence_objects_mime", "evidence_objects"),
    },
    # R-107 A, R-115 (the same review as R-94): the CHECK constraint is replaced by a superset adding audio/ogg
    "a7e3c5d29f14_voice_events_and_transcripts.py": {
        ("drop_constraint", "ck_evidence_objects_mime", "evidence_objects"),
        ("create_check_constraint", "ck_evidence_objects_mime", "evidence_objects"),
    },
    # R-126 A, R-141 (the same review as R-94): the CHECK constraint is replaced by a superset adding message/rfc822
    "9c2e6b4d1a70_mail_originals.py": {
        ("drop_constraint", "ck_evidence_objects_mime", "evidence_objects"),
        ("create_check_constraint", "ck_evidence_objects_mime", "evidence_objects"),
    },
    # R-137 A, R-150 (the same review as R-94): the CHECK constraint is replaced by a superset adding complaint_intake
    "b84d2f6a1c93_complaint_intake_profile_key.py": {
        ("drop_constraint", "ck_agent_role_profiles_key", "agent_role_profiles"),
        ("create_check_constraint", "ck_agent_role_profiles_key", "agent_role_profiles"),
    },
    # R-160 (the same review as R-94): two CHECK constraints are replaced by supersets that add three statuses, and the
    # rest constrain only columns that this migration adds
    "d94e6a2b7f18_connection_approval.py": {
        ("create_check_constraint", "ck_org_structure_time_zone", "org_structure"),
        ("drop_constraint", "ck_connector_versions_status", "connector_versions"),
        ("drop_constraint", "ck_connector_versions_decision", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_status", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_decision", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_approval", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_route", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_given", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_confirmation", "connector_versions"),
        ("create_check_constraint", "ck_connector_versions_activation", "connector_versions"),
    },
}
DESTRUCTIVE_SQL = re.compile(r"\b(drop\s+table|drop\s+schema|delete\s+from|truncate)\b", re.I)
# R-184: the one statement of any migration that may hold the word TRUNCATE, written out here and compared as a whole
TRUNCATE_REFUSED = ("CREATE TRIGGER audit_events_no_truncate BEFORE TRUNCATE ON audit_events "
                    "FOR EACH STATEMENT EXECUTE FUNCTION audit_events_append_only()")


def _migrations():
    files = sorted(VERSIONS.glob("*.py"))
    assert files, "no migrations found"
    return [(f.name, ast.parse(f.read_text(encoding="utf-8"))) for f in files]


def _assigned(tree, name):
    for node in tree.body:
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) else [])
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} not assigned")


def _literal_string(node) -> str | None:
    """A string literal, or an implicit or ``+`` concatenation of string literals; otherwise None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal_string(node.left), _literal_string(node.right)
        return None if left is None or right is None else left + right
    return None


def _allowed(sql: str | None) -> bool:
    m = EXECUTE_ALLOWED.match(sql) if sql is not None else None
    return m is not None and m.group(2) in DB_OBJECTS


def test_execute_rule_accepts_only_literal_create_function_or_trigger_with_a_listed_name():
    def ok(src: str) -> bool:
        return _allowed(_literal_string(ast.parse(src).body[0].value.args[0]))
    assert ok('op.execute("CREATE TRIGGER workflow_version_frozen BEFORE UPDATE ON x FOR EACH ROW EXECUTE F()")')
    assert ok('op.execute("CREATE FUNCTION workflow_rows_immutable() RETURNS trigger " "LANGUAGE plpgsql AS $$ $$")')
    assert not ok('op.execute("CREATE TRIGGER t BEFORE UPDATE ON x FOR EACH ROW EXECUTE FUNCTION f()")')  # unlisted
    assert not ok('op.execute("CREATE FUNCTION workflow_rows_immutable_x() RETURNS trigger AS $$ $$")')
    assert not ok('op.execute("CREATE OR REPLACE FUNCTION f() RETURNS trigger AS $$ $$")')
    assert not ok('op.execute("ALTER TABLE x DROP CONSTRAINT y")')
    assert not ok('op.execute("UPDATE x SET y = 1")')
    assert not ok('op.execute(statement)')
    assert not ok('op.execute(f"CREATE TRIGGER {name}")')


def test_exactly_one_baseline_revision():
    assert len([n for n, tree in _migrations() if _assigned(tree, "down_revision") is None]) == 1


def test_every_downgrade_raises():
    for name, tree in _migrations():
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "downgrade")
        body = [s for s in fn.body if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))]
        assert len(body) == 1 and isinstance(body[0], ast.Raise), f"{name}: downgrade() must only raise"


def _destructive(strings: list[str]) -> list[str]:
    return [s for s in strings if s != TRUNCATE_REFUSED and DESTRUCTIVE_SQL.search(s)]


def test_only_the_whole_statement_that_refuses_truncate_may_hold_the_word():
    assert _destructive([TRUNCATE_REFUSED]) == []
    for s in ("TRUNCATE audit_events", "truncate users cascade", TRUNCATE_REFUSED + "; TRUNCATE audit_events",
              TRUNCATE_REFUSED + " ", TRUNCATE_REFUSED.lower(), TRUNCATE_REFUSED.replace("BEFORE", "AFTER"),
              TRUNCATE_REFUSED.replace("audit_events ", "users ", 1), "a comment on truncate"):
        assert _destructive([s]) == [s]
    holders = [name for name, tree in _migrations() for c in ast.walk(tree)
               if isinstance(c, ast.Constant) and isinstance(c.value, str) and "truncate" in c.value.lower()]
    assert holders == ["7b1f4d9c2e58_audit_trail_fixed.py"]


def test_no_migration_drops_tables_or_columns_or_deletes_rows():
    for name, tree in _migrations():
        calls = {getattr(c.func, "attr", getattr(c.func, "id", "")) for c in ast.walk(tree) if isinstance(c, ast.Call)}
        assert not calls & DESTRUCTIVE_OPS, f"{name}: {sorted(calls & DESTRUCTIVE_OPS)}"
        strings = [c.value for c in ast.walk(tree) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
        assert not _destructive(strings), name


def test_upgrades_are_additive():
    for name, tree in _migrations():
        fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "upgrade")
        ops = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
               and isinstance(c.func.value, ast.Name) and c.func.value.id == "op"]
        reviewed = REVIEWED_CHANGES.get(name, set())
        for c in (c for c in ops if c.func.attr not in ADDITIVE_OPS | {"execute"}):
            key = (c.func.attr, *(_literal_string(a) for a in c.args[:2]))
            assert key in reviewed, f"{name}: {key} is neither additive nor a reviewed change"
            if c.func.attr == "alter_column":
                kw = {k.arg: k.value for k in c.keywords}
                assert set(kw) == {"existing_type", "type_", "existing_nullable"}, f"{name}: alter_column {set(kw)}"
                old, new = (kw[k].keywords[0].value.value for k in ("existing_type", "type_"))
                assert new > old, f"{name}: alter_column may only widen a String"
        used = {c.func.attr for c in ops}
        assert ops and used <= ADDITIVE_OPS | {"execute"} | {k[0] for k in reviewed}, f"{name}: {sorted(used)}"
        for c in (c for c in ops if c.func.attr == "execute"):
            sql = _literal_string(c.args[0]) if len(c.args) == 1 and not c.keywords else None
            assert _allowed(sql), f"{name}: op.execute is allowed only for a literal CREATE FUNCTION or CREATE " \
                "TRIGGER statement whose name is in DB_OBJECTS"
        for c in (c for c in ops if c.func.attr == "add_column"):
            col = c.args[1]
            kw = {k.arg: k.value for k in col.keywords}
            nullable = isinstance(kw.get("nullable"), ast.Constant) and kw["nullable"].value is True
            assert nullable or "server_default" in kw, f"{name}: add_column needs nullable=True or a server_default"


def test_trigger_statements_in_migrations_equal_the_models():
    """The SQLite test databases get their triggers from the models; PostgreSQL gets them from the migrations. Both
    must carry the same PostgreSQL statements, so a test on either dialect tests what a migration creates."""
    from qms_os.models import (
        AGENT_CHANNEL_IMMUTABLE_PG,
        AUDIT_FIXED_PG,
        CASE_MIGRATIONS_IMMUTABLE_PG,
        CHUNKS_IMMUTABLE_PG,
        DOCUMENTS_IMMUTABLE_PG,
        EVIDENCE_IMMUTABLE_PG,
        ORG_STRUCTURE_IMMUTABLE_PG,
        PEOPLE_SEPARATE_PG,
        SKILLS_IMMUTABLE_PG,
        VOICE_IMMUTABLE_PG,
        WORKFLOW_IMMUTABLE_PG,
    )
    expected = {"1145709a6ca6_evidence_store.py": EVIDENCE_IMMUTABLE_PG,
                "0e0fc698155b_workflow_versions.py": WORKFLOW_IMMUTABLE_PG,
                "08e8ac87f38c_workflow_cases.py": CASE_MIGRATIONS_IMMUTABLE_PG,
                "b7d41e9a2c63_controlled_documents.py": DOCUMENTS_IMMUTABLE_PG,
                "c4e8a1f05b27_document_chunks_and_docx_evidence.py": CHUNKS_IMMUTABLE_PG,
                "d2a7c4e91f06_agent_channel_events.py": AGENT_CHANNEL_IMMUTABLE_PG,
                "e5b19c3a7d42_skill_registry_and_role_profiles.py": SKILLS_IMMUTABLE_PG,
                "a7e3c5d29f14_voice_events_and_transcripts.py": VOICE_IMMUTABLE_PG,
                "f1a6c83d5b90_organisation_structure.py": ORG_STRUCTURE_IMMUTABLE_PG,
                "c3d80b5f2e17_account_admin_or_quality_manager.py": PEOPLE_SEPARATE_PG,
                "7b1f4d9c2e58_audit_trail_fixed.py": AUDIT_FIXED_PG}
    found = {}
    for name, tree in _migrations():
        executed = tuple(_literal_string(c.args[0]) for c in ast.walk(tree) if isinstance(c, ast.Call)
                         and isinstance(c.func, ast.Attribute) and c.func.attr == "execute")
        if executed:
            found[name] = executed
    assert found == expected


def test_the_reviewed_mime_change_only_adds_the_docx_type():
    """R-94: the replaced CHECK constraint allows every earlier MIME type plus DOCX, and nothing else."""
    def values(sql: str) -> set[str]:
        return set(re.findall(r"'([^']+)'", sql))
    trees = dict(_migrations())
    def check_sql(tree, op_name):
        for c in ast.walk(tree):
            if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == op_name:
                args = [_literal_string(a) for a in c.args]
                name = _literal_string(c.keywords[0].value) if c.keywords else None
                if op_name == "CheckConstraint" and name == "ck_evidence_objects_mime" and args:
                    return args[0]
                if op_name == "create_check_constraint" and args[0] == "ck_evidence_objects_mime":
                    return args[2]
        raise AssertionError(op_name)
    before = values(check_sql(trees["1145709a6ca6_evidence_store.py"], "CheckConstraint"))
    after = values(check_sql(trees["c4e8a1f05b27_document_chunks_and_docx_evidence.py"], "create_check_constraint"))
    assert after - before == {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
    assert before <= after
    voice = values(check_sql(trees["a7e3c5d29f14_voice_events_and_transcripts.py"], "create_check_constraint"))
    assert voice - after == {"audio/ogg"}                       # R-107 A, R-115: one audio type, nothing else
    assert after <= voice
    mail = values(check_sql(trees["9c2e6b4d1a70_mail_originals.py"], "create_check_constraint"))
    assert mail - voice == {"message/rfc822"}                   # R-126 A, R-141: one mail type, nothing else
    assert voice <= mail


def test_the_reviewed_profile_key_change_only_adds_complaint_intake():
    """R-150: the replaced CHECK constraint allows both earlier profile names plus ``complaint_intake``, nothing
    else, and equals the model's (which makes the SQLite test databases)."""
    from qms_os.models import AgentRoleProfile

    def values(sql: str) -> set[str]:
        return set(re.findall(r"'([^']+)'", sql))
    trees = dict(_migrations())
    before = next(_literal_string(c.args[0])
                  for c in ast.walk(trees["e5b19c3a7d42_skill_registry_and_role_profiles.py"])
                  if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "CheckConstraint" and c.keywords
                  and _literal_string(c.keywords[0].value) == "ck_agent_role_profiles_key")
    after = next(_literal_string(c.args[2])
                 for c in ast.walk(trees["b84d2f6a1c93_complaint_intake_profile_key.py"])
                 if isinstance(c, ast.Call) and getattr(c.func, "attr", "") == "create_check_constraint")
    assert values(after) - values(before) == {"complaint_intake"} and values(before) == {"quality", "project"}
    model = next(str(c.sqltext) for c in AgentRoleProfile.__table__.constraints
                 if c.name == "ck_agent_role_profiles_key")
    assert model == after

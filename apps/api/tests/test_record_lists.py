"""Read-only list routes for the admin web's record screens (MVP-3 slice 7; ADR 0010 (h); R-112 A, R-122).
Synthetic fixtures only (FXD-01 to FXD-07, ``fixture-org.example``); application clock 2026-12-01.

Exit criterion (ADR 0010, *Slices*, row 7), backend part: "New list routes leave out every row the viewer may not
read and a single read of it is 404, for each fixture role". The new routes are ``GET /api/v1/skills/versions`` and
``GET /api/v1/agent-role-profiles``; the document screens use the existing ``GET /api/v1/documents`` and
``GET /api/v1/documents/{id}`` (MVP-2, R-93), which are checked here the same way, revisions included.

For every fixture person (MA; MD; the department heads and the project manager, AUDITEE; the auditors; VIEWER, who
is also an org admin in these tests) the expected rows are written out by hand from the grants (R-93, R-96) and the
profile rule (``MA`` and org admins, R-101), and then checked against the single reads: a listed row equals its
single read; every row left out is a 404 equal to a missing record's. The screens' own checks are in
``apps/admin-web/src/records.test.tsx`` and ``apps/admin-web/e2e/records.spec.ts``.

Also run on PostgreSQL from ``tests/test_postgres.py``."""
from __future__ import annotations

import pytest
from sqlalchemy import select, text
from test_answers import ax  # noqa: F401  (the fixture corpus, ingested; see test_answers.py)
from test_simulator import sim  # noqa: F401  (the app and client over the ingested corpus)
from test_skills import (  # noqa: F401  (sk: the skill registry fixture)
    _approve_new_fxd01_revision,
    _approved_profile,
    approved_skill,
    propose,
    sk,
)

from qms_os.models import SKILL_TABLES
from qms_os.skills import service as SK

SKILLS = "/api/v1/skills/versions"
PROFILES = "/api/v1/agent-role-profiles"
DOCS = "/api/v1/documents"
MISSING = 999_999

# the document ceiling of each fixture person's role (R-93, R-96: VIEWER public, AUDITOR and AUDITEE internal,
# MA and MD confidential); VIEWER is also an org admin here (``sk``), which reads no further documents
CEILING = {"ma": "confidential", "md": "confidential", "qa_head": "internal", "pur_head": "internal",
           "it_head": "internal", "hr_head": "internal", "mkt_head": "internal", "eng_head": "internal",
           "eng_auditor": "internal", "qa_auditor": "internal", "untrained_auditor": "internal",
           "viewer": "public", "eng_pm": "internal"}
DOCS_BY_CEILING = {"public": {"FXD-05"},
                   "internal": {"FXD-01", "FXD-02", "FXD-03", "FXD-04", "FXD-05", "FXD-07"},
                   "confidential": {f"FXD-0{n}" for n in range(1, 8)}}
SKILLS_BY_CEILING = {"public": {"policy"}, "internal": {"review", "pending", "policy"},
                     "confidential": {"review", "pending", "policy", "cost"}}
# MA, VIEWER as an org admin (R-101), and the department heads (R-159)
PROFILE_READERS = {"ma", "viewer", "qa_head", "pur_head", "it_head", "hr_head", "mkt_head", "eng_head"}
# a draft revision is read only by its contributors, the document's authors and its qualified approvers (R-93):
# for FXD-01 rev C (authored by the quality head), MA and the quality head; the other heads are authors only of
# their own department's documents
DRAFT_READERS = {"ma", "qa_head"}


@pytest.fixture
def rl(sk, sim):  # noqa: F811
    """Two skill versions from FXD-01 rev B (one approved, then flagged when rev D supersedes rev B; one proposed),
    one from FXD-05 rev 1 (public) and one from FXD-06 rev 1 (confidential); two role profiles (one approved with
    the first skill version, one proposed with none)."""
    review = approved_skill(sk)
    approved_profile = _approved_profile(sk, [review["id"]])
    r = sk.post("hr_head", PROFILES, {"profile_key": "project", "purpose": "Assist a project manager (fixture).",
                                      "max_classification": "public", "skill_version_ids": []})
    assert r.status_code == 200, r.text
    proposed_profile = r.json()
    pending = propose(sk, skill_key="review-pending", title="Review pending (fixture)")
    policy = propose(sk, skill_key="policy-reminder", title="Policy reminder (fixture)",
                     source_revision_id=sk.rev["FXD-05", "1"], allowed_data_class="public")
    cost = propose(sk, skill_key="cost-baseline-lookup", title="Cost baseline lookup (fixture)",
                   source_revision_id=sk.rev["FXD-06", "1"], process_owner_id=sk.users["eng_head"],
                   allowed_data_class="confidential")
    rev_d = _approve_new_fxd01_revision(sk)                       # flags "review" and "pending"
    sk.skill = {"review": review["id"], "pending": pending["id"], "policy": policy["id"], "cost": cost["id"]}
    sk.profile = {"approved": approved_profile["id"], "proposed": proposed_profile["id"]}
    sk.rev_d = rev_d
    sk.anonymous = sim.raw                                        # the same client, with no identity header
    return sk


def _ids(rows: list[dict]) -> list[int]:
    return [row["id"] for row in rows]


def _not_found(rl, who: str, url: str) -> dict:
    r = rl.get(who, url)
    assert r.status_code == 404, (who, url, r.status_code)
    return r.json()


def _list_leaks(rl, who: str) -> list[str]:
    """What the skill version and role profile lists show ``who`` beyond the single reads, or hide from them."""
    problems = []
    for url, ids in ((SKILLS, rl.skill.values()), (PROFILES, rl.profile.values())):
        listed = rl.get(who, url)
        assert listed.status_code == 200
        rows = {row["id"]: row for row in listed.json()}
        missing = _not_found(rl, who, f"{url}/{MISSING}")
        for i in ids:
            single = rl.get(who, f"{url}/{i}")
            if i in rows and (single.status_code != 200 or single.json() != rows[i]):
                problems.append(f"{who}: {url} lists {i}, its single read is {single.status_code}")
            if i not in rows and (single.status_code != 404 or single.json() != missing):
                problems.append(f"{who}: {url} leaves out {i}, its single read is {single.status_code}")
    return problems


# ---------- the exit criterion: for each fixture role, unreadable rows left out, their single read 404 ----------

@pytest.mark.parametrize("who", sorted(CEILING))
def test_the_skill_version_list_leaves_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404(rl, who):
    expected = sorted(rl.skill[k] for k in SKILLS_BY_CEILING[CEILING[who]])
    listed = rl.get(who, SKILLS)
    assert listed.status_code == 200 and isinstance(listed.json(), list)        # a bare list, no count
    assert _ids(listed.json()) == expected
    missing = _not_found(rl, who, f"{SKILLS}/{MISSING}")
    for key, vid in rl.skill.items():
        single = rl.get(who, f"{SKILLS}/{vid}")
        if vid in expected:
            assert single.status_code == 200 and single.json() == listed.json()[expected.index(vid)], key
        else:
            assert single.status_code == 404 and single.json() == missing, key


@pytest.mark.parametrize("who", sorted(CEILING))
def test_the_role_profile_list_leaves_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404(rl, who):
    expected = sorted(rl.profile.values()) if who in PROFILE_READERS else []
    listed = rl.get(who, PROFILES)
    assert listed.status_code == 200 and isinstance(listed.json(), list)
    assert _ids(listed.json()) == expected                       # anyone else: an empty list, not a refusal
    missing = _not_found(rl, who, f"{PROFILES}/{MISSING}")
    for key, pid in rl.profile.items():
        single = rl.get(who, f"{PROFILES}/{pid}")
        if pid in expected:
            assert single.status_code == 200 and single.json() == listed.json()[expected.index(pid)], key
        else:
            assert single.status_code == 404 and single.json() == missing, key


@pytest.mark.parametrize("who", sorted(CEILING))
def test_the_document_list_and_detail_leave_out_every_row_the_viewer_may_not_read_and_its_single_read_is_404(
        rl, who):
    expected = DOCS_BY_CEILING[CEILING[who]]
    listed = rl.get(who, DOCS)
    assert listed.status_code == 200 and isinstance(listed.json(), list)
    assert {row["doc_ref"] for row in listed.json()} == expected
    missing_doc = _not_found(rl, who, f"{DOCS}/{MISSING}")
    missing_rev = _not_found(rl, who, f"{DOCS}/revisions/{MISSING}")
    for ref, did in rl.doc.items():
        detail = rl.get(who, f"{DOCS}/{did}")
        if ref not in expected:
            assert detail.status_code == 404 and detail.json() == missing_doc, ref
            continue
        assert detail.status_code == 200, ref
        shown = {row["id"] for row in detail.json()["revisions"]}
        for (doc_ref, label), rid in [*rl.rev.items(), (("FXD-01", "D"), rl.rev_d)]:
            if doc_ref != ref:
                continue
            single = rl.get(who, f"{DOCS}/revisions/{rid}")
            readable = label != "C" or who in DRAFT_READERS            # FXD-01 rev C is the only draft
            assert (rid in shown) is readable, (ref, label)
            if readable:
                row = next(r for r in detail.json()["revisions"] if r["id"] == rid)
                assert single.status_code == 200 and single.json() == row, (ref, label)
            else:
                assert single.status_code == 404 and single.json() == missing_rev, (ref, label)


def test_the_lists_carry_status_dates_classification_and_the_full_digest(rl):
    versions = {row["id"]: row for row in rl.get("ma", SKILLS).json()}
    review = versions[rl.skill["review"]]
    assert review["status"] == "approved" and len(review["digest"]) == 64
    assert review["manifest"]["allowed_data_class"] == "internal" and review["manifest"]["review_due"] == "2027-06-01"
    assert review["created_at"] and review["reviewed_at"] and review["approved_at"]
    assert [f["reason"] for f in review["review_flags"]] == ["source_superseded"]
    assert versions[rl.skill["cost"]]["status"] == "proposed"
    assert versions[rl.skill["cost"]]["manifest"]["allowed_data_class"] == "confidential"
    profiles = {row["id"]: row for row in rl.get("ma", PROFILES).json()}
    approved = profiles[rl.profile["approved"]]
    assert approved["status"] == "approved" and approved["max_classification"] == "internal"
    assert approved["skill_version_ids"] == [rl.skill["review"]] and len(approved["digest"]) == 64
    assert approved["created_at"] and approved["approved_at"]
    assert profiles[rl.profile["proposed"]]["status"] == "proposed"
    fxd01 = rl.get("ma", f"{DOCS}/{rl.doc['FXD-01']}").json()
    by_label = {r["revision_label"]: r for r in fxd01["revisions"]}
    assert by_label["B"]["status"] == "superseded" and len(by_label["B"]["digest"]) == 64
    assert by_label["C"]["status"] == "draft" and by_label["C"]["digest"] is None
    assert by_label["B"]["classification"] == "internal" and str(by_label["B"]["effective_date"]) == "2026-03-01"


def test_the_list_routes_need_a_signed_in_human(rl):
    for url in (SKILLS, PROFILES):
        assert rl.call("ma", "GET", url, kind="agent").status_code == 403, url
        assert rl.call("ma", "GET", url, kind="telegram").status_code == 403, url
        assert rl.anonymous.get(url).status_code == 401, url


def test_the_list_routes_write_nothing(rl):
    def snapshot():
        with rl.session() as s:
            return {t: s.execute(text(f"select count(*) from {t}")).scalar()
                    for t in (*SKILL_TABLES, "audit_events", "document_revisions", "documents")}
    before = snapshot()
    for who in CEILING:
        for url in (SKILLS, PROFILES):
            assert rl.get(who, url).status_code == 200
    assert snapshot() == before


def test_the_lists_are_exactly_the_rows_the_single_reads_allow_for_every_fixture_person(rl):
    assert [p for who in CEILING for p in _list_leaks(rl, who)] == []


# ---------- mutations of the list reads are caught ----------

def test_mutation_listing_every_skill_version_is_caught(rl, monkeypatch):
    from sqlalchemy.orm import Session

    from qms_os.models import SkillVersion

    def every_version(s: Session, user):
        return list(s.scalars(select(SkillVersion).order_by(SkillVersion.id)))
    monkeypatch.setattr(SK, "readable_versions", every_version)
    leaks = _list_leaks(rl, "viewer")
    assert any("lists" in p and SKILLS in p for p in leaks), leaks


def test_mutation_listing_every_role_profile_is_caught(rl, monkeypatch):
    from qms_os.models import AgentRoleProfile

    monkeypatch.setattr(SK, "readable_profiles",
                        lambda s, user: list(s.scalars(select(AgentRoleProfile).order_by(AgentRoleProfile.id))))
    leaks = _list_leaks(rl, "qa_auditor")
    assert any("lists" in p and PROFILES in p for p in leaks), leaks


def test_mutation_hiding_a_readable_row_is_caught(rl, monkeypatch):
    original = SK.readable_versions
    monkeypatch.setattr(SK, "readable_versions", lambda s, user: original(s, user)[1:])
    leaks = _list_leaks(rl, "ma")
    assert any("leaves out" in p for p in leaks), leaks

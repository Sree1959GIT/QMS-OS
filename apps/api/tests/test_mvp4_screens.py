"""The admin web's MVP-4 screens against the API (MVP-4 slices 12, 13b and 14a and the clean-up slice; ADR 0011 (m);
R-138 A, R-152, R-158, R-160, R-163, R-169). Synthetic only.

The screens for message drafts, complaints, CAPAs and mailbox scopes call existing routes and decide nothing. What
they may send, and when a complaint or CAPA action is offered, is data in ``apps/admin-web/src/mvp4Screens.json``; the
component tests (``drafts.test.tsx``, ``workItems.test.tsx``, ``mailboxScopes.test.tsx``, ``scopeProposals.test.tsx``,
``complaintReply.test.tsx``, ``structure.test.tsx``) and the browser tests check that no screen sends anything else.
Here that file is checked against the API itself:

- every request on the list is a route of the application, and every write but the owner's withdrawal (R-142) and the
  owner's sync (R-143, R-169) needs a fresh step-up from a signed-in person;
- what the screens leave out is not on the list: registering a complaint by hand, writing a draft that answers no
  complaint or revising one, reading a scope's messages (R-152), and accepting or discarding a mail proposal on its own
  (R-163). Slice 11's two actions are on it since the clean-up slice, and the owner's sync since R-169;
- the states an action is offered from and the fields it takes are the API's own tables (``complaints/states.py``,
  ``complaints/service.py``), for both kinds, so the screens cannot drift from them;
- each refusal code the screens show as refused is one the API makes public, and every code the complaint, CAPA and
  draft services give is among them.
"""
from __future__ import annotations

import json
import re

from test_test_bootstrap import _walk

from qms_os.api.deps import account_admin, org_admin, step_up_user
from qms_os.api.journey_routes import FromMailProposalIn, ReplyDraftIn
from qms_os.complaints import service as CS
from qms_os.complaints import states as ST
from qms_os.main import admin_web_dist
from qms_os.services.common import AuditedRefusal

SRC = admin_web_dist().parent / "src"
SCREENS = json.loads((SRC / "mvp4Screens.json").read_text(encoding="utf-8"))
LISTED = [r.replace("{name}", "{id}") for r in SCREENS["routes"]]
PATHS = {"complaint": "/api/v1/complaints", "capa": "/api/v1/capas"}
NEW_SOURCES = ("Drafts.tsx", "WorkItems.tsx", "MailboxScopes.tsx", "digestForm.tsx", "Structure.tsx",
               "StructureChanges.tsx", "StructureLimits.tsx", "Connections.tsx", "ScopeProposals.tsx",
               "ComplaintReply.tsx")
LEFT_OUT = ("POST /api/v1/complaints", "POST /api/v1/message-drafts",
            "POST /api/v1/message-drafts/{id}/revise", "GET /api/v1/mailbox-scopes/{id}/messages",
            "GET /api/v1/mailbox-scopes/{id}/messages/{id}",
            "POST /api/v1/mailbox-scopes/{id}/proposals/{id}/accept",
            "POST /api/v1/mailbox-scopes/{id}/proposals/{id}/discard")
MAIL_JOURNEY = {"POST /api/v1/complaints/from-mail-proposal", "POST /api/v1/complaints/{id}/reply-drafts"}   # R-151


def _routes(api) -> dict[str, object]:
    app = api.as_("ma").c.app
    return {f"{m} " + re.sub(r"\{[^}]+\}", "{id}", r.path): r for r in _walk(app.routes) for m in r.methods}


def _depends_on(dependant, wanted) -> bool:
    return any(d.call in wanted or _depends_on(d, wanted) for d in dependant.dependencies)


def test_every_request_the_screens_may_send_is_an_existing_route(api):
    routes = _routes(api)
    assert len(LISTED) == len(set(LISTED)) == 67
    assert [r for r in LISTED if r not in routes] == []
    writes = [r for r in LISTED if not r.startswith("GET ")]
    without_step_up = [r for r in writes
                       if not _depends_on(routes[r].dependant, (step_up_user, org_admin, account_admin))]
    assert without_step_up == ["POST /api/v1/mailbox-scopes/{id}/opt-out", "POST /api/v1/mailbox-scopes/{id}/sync"]


def test_what_the_screens_leave_out_exists_in_the_api_but_not_on_them(api):
    routes = _routes(api)
    for r in LEFT_OUT:
        assert r in routes and r not in LISTED, r


def test_the_mail_journey_forms_send_the_api_s_fields_and_nothing_of_the_quote():
    """R-163: the two forms name exactly the fields of their routes (attachments are left out), and the complaint form
    is given ids only, so no quote or value of a proposal can reach it."""
    proposals = (SRC / "ScopeProposals.tsx").read_text(encoding="utf-8")
    reply = (SRC / "ComplaintReply.tsx").read_text(encoding="utf-8")
    assert "{ scope_id: scopeId, proposal_id: proposalId, summary, detail }" in proposals
    assert "{ recipients: typedLines(recipients), subject, body, in_reply_to: chosen?.sha256 }" in reply
    assert set(FromMailProposalIn.model_fields) == {"scope_id", "proposal_id", "summary", "detail"}
    assert set(ReplyDraftIn.model_fields) == {"recipients", "subject", "body", "in_reply_to", "attachments"}
    given = re.search(r"<ComplaintForm ([^>]*?)busy=", proposals)
    assert given and given.group(1).split() == ["key={open.id}", "scopeId={scopeId}", "proposalId={open.id}"]


def test_the_screens_source_names_no_other_path():
    listed = {r.split(" ", 1)[1] for r in LISTED}
    for name in NEW_SOURCES:
        code = "\n".join(line for line in (SRC / name).read_text(encoding="utf-8").splitlines()
                         if not line.startswith("//"))
        named = {re.sub(r"(/admin/connectors)/(?:mail|model)$", r"\1/{id}", p)
                 for p in re.findall(r"/api/v1/[a-z0-9/-]+", code)}
        assert named <= listed, name
        assert not re.search(r"\bfetch\(|\bpatch[<(]|XMLHttpRequest|WebSocket", code), name


def test_each_action_is_offered_from_the_api_s_states_with_the_api_s_fields():
    actions = SCREENS["actions"]
    assert set(actions) == set(ST.ACTIONS)
    for name, spec in actions.items():
        assert len(spec["from"]) == len(set(spec["from"])), name
        assert set(spec["from"]) == set(ST.ACTIONS[name][0]), name
        assert spec["fields"] == CS.FIELDS[name], name
    for kind, allowed in (("complaint", ST.COMPLAINT_ACTIONS), ("capa", ST.CAPA_ACTIONS)):
        on_screen = {r for r in LISTED if r.startswith(f"POST {PATHS[kind]}/")} - MAIL_JOURNEY
        assert on_screen == {f"POST {PATHS[kind]}/{{id}}/{a.replace('_', '-')}" for a in allowed}


def test_the_refusals_shown_with_their_code_are_the_api_s_public_ones():
    found = re.search(r"export const REFUSALS = \[([^\]]+)\]", (SRC / "api.ts").read_text(encoding="utf-8"))
    assert found
    shown = re.findall(r'"([a-z_]+)"', found.group(1))
    assert len(shown) == len(set(shown)) and set(shown) <= AuditedRefusal.PUBLIC_REFUSAL_REASONS
    api_src = admin_web_dist().parents[1] / "api" / "qms_os"
    given: set[str] = set()
    for module in ("complaints/service.py", "drafts/service.py"):
        text = (api_src / module).read_text(encoding="utf-8")
        given |= {c for c in AuditedRefusal.PUBLIC_REFUSAL_REASONS if re.search(rf'"{c}"\)', text)}
    assert {"self", "not_qualified", "delegation", "digest_mismatch", "stale_version", "wrong_state", "not_verified",
            "capa_open"} == given
    structure = (api_src / "structure" / "service.py").read_text(encoding="utf-8")          # slice 13b (R-158)
    given |= set(re.findall(r'Conflict\("(\w+)"', structure))
    for module in ("connectors/service.py", "connectors/authority.py"):                       # slice 14a (R-160)
        text = (api_src / module).read_text(encoding="utf-8")
        given |= {c for c in AuditedRefusal.PUBLIC_REFUSAL_REASONS if f'"{c}"' in text}
    assert {"own_line", "not_your_turn", "lapsed", "void", "paused"} <= given and given <= set(shown)

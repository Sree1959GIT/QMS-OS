# ADR 0012 — Organisation structure, approval of technical connections, and Gmail as the first live mail adapter

- Status: **Accepted** (Admin, 2026-12-24, via pull request #93), with R-154 to R-157 in `docs/DECISIONS.md`. Proposed
  by Claude Code on 2026-12-23, at the Admin's direction. The Admin answered OC-1 to OC-7 below with option A of each
  and made two additions, to OC-5 and OC-7 (2026-12-24). Slices 13b, 13c, 14a and 14b are built and merged
  (14b: pull request #97, `fc00768`; R-161, Accepted, Admin, 2026-12-25). Each slice starts only on the Admin's word.
- **In force until then (Admin, 2026-12-24):** R-130 and R-153 stay in force in the code until slice 14a replaces them,
  that is until its pull request is merged. **That was on 2026-12-25** (pull request #96, `941ad13`).
- Related: `docs/DECISIONS.md` R-3, R-25, R-30, R-31, R-39 to R-42, R-56, R-57, R-101, R-127, R-128, R-130, R-131,
  R-142, R-143, R-153; `docs/adr/0003-auth-dev-identity.md`; `docs/adr/0011-mvp4-mail-memory-capa-and-drafts.md`
  (e) and (f); `docs/SPECIFICATION.md` section 3 (line 51: staff directory with title and absence/delegates; line 53:
  separate platform Admin, org Admin and QMS manager, time-limited delegation, dual control) and line 91 (mail).
- How to read it: the four rules are the Admin's (2026-12-23). A point marked *detail* was added by Claude Code to
  make a rule testable. Job titles are generic examples; no real organisation or person is described.

## What the system does today (read from the code at `f515694`)

### Departments, positions, managers and roles

| Subject | What is stored | Where |
|---|---|---|
| Department | code, name, one optional head, active, classification. No parent department. A new head overwrites the old one; only the audit event keeps the change | `apps/api/qms_os/models.py:35-45`; `apps/api/qms_os/services/org.py:129-145` |
| Person | name, e-mail, one QMS role, one optional department, trained auditor, platform role, active, classification. **No position, job title or manager** | `apps/api/qms_os/models.py:48-63` |
| QMS roles | five fixed codes: `MA` (quality representative), `AUDITOR`, `AUDITEE` (department head or process owner), `MD` (top management), `VIEWER` | `apps/api/qms_os/rules/findings.py:39-44` |
| Project manager | one person per project, only from the synthetic fixture (D-16) | `apps/api/qms_os/models.py:120-135` |
| Delegation | from, to, start and end. No route writes it (only the test bootstrap does). It decides no read; its only effect is that a person with a row is refused as an approver | `apps/api/qms_os/models.py:616-623`; `apps/api/qms_os/api/test_bootstrap_routes.py:69-73`; `apps/api/qms_os/documents/service.py:100-102` |
| Organisation | one per installation, no tenant table | `apps/api/qms_os/memory/service.py:76` |

So there is no position, no reporting line, no dated holder, no deputy and no escalation over time. The word
"escalate" in the code is a change of status of an audit finding by `MA` (`apps/api/qms_os/rules/findings.py:78-80`).

### What the Admin role can do, and whether it mixes IT and quality

There are two admin permissions, not one. Both are granted only by the operator CLI (R-39), and one person cannot hold
both (R-40; `apps/api/qms_os/auth/permissions.py:53-55`, `apps/api/qms_os/auth/service.py:599-601`).

| Permission | Can do | Mixes IT and quality? |
|---|---|---|
| `account_admin` (the IT admin) | Invite, reset, disable, enable and unlock accounts (`apps/api/qms_os/api/auth_routes.py:196-238`); the model provider allow-list, its data-class ceilings and the cloud switch (`apps/api/qms_os/api/provider_routes.py:36-72`); connector versions (`apps/api/qms_os/api/connector_routes.py:37-56`) | **No** quality right comes with it (`apps/api/qms_os/models.py:56`) |
| `org_admin` (the organisation admin) | Departments and heads, people and their QMS roles, grants, project members, agents, role profiles on agents, mailbox scopes, guideline classification (`apps/api/qms_os/api/org_routes.py:97-288`) | **Yes, in part.** It is also an author of controlled documents (`apps/api/qms_os/documents/service.py:81`) and of workflow templates (`apps/api/qms_os/workflow/service.py:85`) and may propose skills and role profiles (`apps/api/qms_os/skills/service.py:325`). It approves none of them |

Three further points:

- **One org admin alone decides who the approvers are.** That person sets anyone else's QMS role, `MA` and `MD`
  included (`apps/api/qms_os/services/org.py:193-217`), and any department's head
  (`apps/api/qms_os/services/org.py:129-145`), without a second person. Only their own person record is protected
  (`apps/api/qms_os/services/org.py:100-102`); they may name themselves as a department's head.
- **Nothing stops one person being both `account_admin` and `MA` or `MD`**: neither the CLI grant
  (`apps/api/qms_os/auth/service.py:593-604`) nor the person update checks it. Such a person could propose a connector
  as a Quality Manager.
- The data-class ceiling of a model provider is a decision about information, not only about IT. It is left as it is
  here (R-25).

### How connector approval works

- One connector (`mail`), one synthetic provider, mode `test`, `.example` names only
  (`apps/api/qms_os/connectors/service.py:47-61`, checked at 66-92).
- One `account_admin` proposes a version (158-178). A **different** `account_admin` approves its exact digest
  (188-215; `self` at 192-194). Any one `account_admin` revokes it (218-228). Every route needs a fresh step-up
  (`apps/api/qms_os/api/deps.py:138-142`).
- The database also refuses the same person as proposer and approver, and a second approved version of a connector
  (`apps/api/qms_os/models.py:2130`, `apps/api/qms_os/models.py:2138-2139`).
- There is no reporting line, time limit, escalation, refusal by the approver, or screen. An approval outlives its
  approver's role; a proposal can be approved after its proposer lost theirs (R-153, *Limits*).
- **Nothing reads an approval**: `is_approved` has no caller (`apps/api/qms_os/connectors/service.py:134-138`), and the
  mail registry takes only a `simulated` provider (`apps/api/qms_os/mail/provider.py:252-264`).

## (1) Organisation structure (R-154)

Its own slice, before slice 14; called **slice 13b** here.

- **Positions.** A position has a title, an optional department and at most one position above it. Exactly one active
  position, the topmost, has none. Titles, positions, lines, powers and limits are the organisation's own data; no
  title is known to the code.
- **No loops.** Every change of a reporting line is checked by walking up from the new position above, with the whole
  structure locked, so two changes at once cannot make a loop together. *Detail:* a line takes effect when it is
  approved and cannot be dated ahead, so there is only one current tree to check; earlier lines are kept.
- **Holders.** One person holds a position from a date, optionally to a date. Earlier holdings stay as history and are
  never edited away or deleted (D-14). *Detail:* at most one holder at a time; a second person is a deputy. One person
  may hold several positions.
- **Deputies.** A named deputy acts for a position between two dates, only with the position's own powers.
- **Powers.** For each position: which kinds of subject it may *propose* and which it may *approve*. The only kind at
  first is `technical_connection`. *Detail:* a position gives **no read access and no quality power**. Who approves
  documents, workflows, skills, complaints and CAPAs stays as decided (R-56, R-57, R-86, R-101, R-135).
- **Time limits.** Each approving step has a time limit, set for the organisation and optionally for one position.
  *Detail:* the code holds only the allowed range, never a silent default: until the organisation has saved its
  limits, a proposal is refused (`limits_not_set`).
- **Working days** (Admin, 2026-12-24). Each organisation sets its own working week and its own holidays, and every
  limit in working days is counted with them. *Details:* they are set, approved and audited like the time limits; until
  a working week is saved, a proposal is refused (`limits_not_set`); a proposal keeps the working week and holidays it
  started with, so a later change moves no running limit. Today the code knows only Monday to Friday
  (`apps/api/qms_os/rules/calendar.py:21-22`), and only the synthetic fixture writes holidays
  (`apps/api/qms_os/fixtures.py:74-75`). Whether the audit calendar follows the organisation's working week too is
  settled in slice 13b's own entry.
- **Audit.** Every change, refusals included, writes an audit event with ids and never a name (R-42).

## (2) Who proposes and who approves a technical connection (R-155)

A technical connection is a mailbox, a proxy or a similar connection to another system. Only `mail` exists today; any
later kind follows this rule unless a decision says otherwise. Model providers stay under R-25.

**Cross-reference added 2026-12-30:** R-168 (Accepted, Admin, 2026-12-30) changes this. A local AI model is approved by this same rule, as
the connection `model` beside `mail`; that is the two-person approval R-25 asks for. No cloud model is used inside
QMS-OS.

1. **Proposer:** the IT admin, that is `account_admin` with a fresh step-up **and** the current holder of a position
   that may propose technical connections. A person whose QMS role is `MA` is refused (`quality_role`). *Detail:* a
   deputy may not propose.
2. **Route:** the positions above the proposer's position that may approve technical connections, nearest first. A
   position without that power is passed over. *Detail:* the route (positions and limits) is fixed when the proposal is
   made; who holds each position is looked up when somebody decides. A route with nobody on it is refused at once
   (`no_approver`).
3. **Approver:** the current holder, or a current deputy, of the position whose turn it is, with a fresh step-up, on
   the exact digest. The approver needs **no** admin permission: a managing director does not become an IT admin.
4. **Escalation:** when a step's time limit passes, only the next position up may decide. *Detail:* the next step starts
   when the last one ran out, not when somebody noticed, so a late check never gives more time.
5. **Never automatic:** silence approves nothing. After the last position's limit the proposal has **lapsed**: final.
6. **Use it or lose it:** an approval must be used, that is the connector activated by an IT admin as a separate act,
   within its own limit. Otherwise it lapses too.
7. **Never the proposer:** the check is on the person, whatever they hold: as holder, as deputy, in a second position,
   or after a promotion (`self`). *Detail:* a person who is below the proposer in the structure is refused as well
   (`reports_to_proposer`), so nobody approves for their own superior by standing in as a deputy.
8. *Detail:* an approver may **reject** with a reason. That is final for that version and does not move up; without
   it, a "no" could only be given by silence, and silence escalates.

Two examples, both synthetic:

| Organisation | Reporting line | Route |
|---|---|---|
| Bigger | IT administrator → chief technology officer → managing director | The technology officer decides first; after the limit, the managing director |
| Smaller | IT administrator → managing director | The managing director only; after the limit, it lapses |

## (3) When somebody loses the right (R-156)

- **The approver loses approval authority:** the connector **pauses** at once: no fetch, no connection. It resumes only
  when the current holder of the approving position approves the same digest. *Details:* losing authority means the
  holding ended, the position lost the power or was closed, or the person or their account was deactivated or disabled;
  regaining it does not resume the connector; the cursor is kept, so a resumed sync catches up (R-128); there is no
  escalation of a paused connector; the holder who resumes it may not be its proposer; a pause before first use blocks
  activation, and the use limit keeps running. If the approving position is vacant or closed, or the proposer
  now holds it, the connector stays paused; the way out is a new version, which gets a new route.
- **The holder may confirm a deputy's approval** (Admin, 2026-12-24) before the deputy's term ends, on the same digest,
  with a fresh step-up and never as the proposer. Then the connector does not pause. *Details:* from the confirmation
  on, the holder counts as the approver, so the connector pauses if the holder later loses authority; a confirmation is
  refused where an approval by that person would be; it gives no extra time to use the approval; it is audited.
- **The proposer loses the right to propose before approval:** the proposal is **void**, for good. Losing it after
  approval changes nothing.
- **How it is noticed** (*detail*): the change that removes the right ends or pauses what depends on it in the same
  transaction, **and** every approval, activation and sync checks again. Dates that simply pass, and a gap in between,
  are found from the dated history, not from today's holder only.

## (4) Gmail first (R-157)

- The first live mail adapter is Gmail, behind the existing `MailProvider` interface
  (`apps/api/qms_os/mail/provider.py:84-98`), which stays the common one. It is built and tested against a **local
  fake** of the documented Gmail API, in mode `test`. Microsoft Graph is a later slice behind the same interface.
- **Outlook 2016 clients are covered when their mail is hosted in Google**, because the adapter reads the mailbox in
  Google, not the program on the desk. It does not see mail that exists only on a computer: local folders and archive
  files, or messages that a POP download removed from Google. Outlook with mail hosted by Microsoft is not covered.
- R-131's limits stay: outside the exit, read-only, first one dedicated test mailbox holding only synthetic messages,
  and only after everything the Admin owes.

What Google's and Microsoft's own pages say (read 2026-12-23; nothing was tested against the real service):

| Fact | Consequence here | Source |
|---|---|---|
| `history.list` returns changes since a `historyId`; one that is too old gives HTTP 404 and needs a full sync. History is typically kept at least a week, sometimes less | This is `CursorExpired` and `full_listing` (R-128); a long pause ends in a full sync | [sync guide](https://developers.google.com/workspace/gmail/api/guides/sync) |
| Push needs a Cloud Pub/Sub topic and a renewal at least every 7 days, and still needs `history.list` as a fallback | *Detail:* polling only; no push, no reachable endpoint | [push guide](https://developers.google.com/workspace/gmail/api/guides/push) |
| `gmail.readonly` is a *restricted* scope | Only this scope is asked for | [scopes](https://developers.google.com/workspace/gmail/api/auth/scopes) |
| IMAP access uses the scope `https://mail.google.com/` | *Detail:* no IMAP for Gmail: that scope is wider than read-only | [restricted scopes](https://support.google.com/cloud/answer/13464325) |
| An app for internal use need not be submitted for review; an app installed for a whole domain still needs verification | *Detail:* an internal app, consent for the one mailbox, no domain-wide access (it would also bypass the owner's opt-in, R-127). Whether the exception also covers the security assessment is not stated | [verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification) |
| A message can have several labels | Labels are not folders; see *Slice 14*, *to settle* | [labels](https://developers.google.com/workspace/gmail/api/guides/labels) |
| Google Workspace Sync for Outlook lists Outlook 2016 as supported | Such mail is in Google | [requirements](https://knowledge.workspace.google.com/admin/sync/system-requirements) |
| POP may delete or archive Google's copy, as the administrator set it | The limit stated above | [POP](https://support.google.com/mail/answer/7104828) |
| Office 2016's extended support ended in October 2025 | A risk for the organisation; the adapter does not depend on it | [lifecycle](https://learn.microsoft.com/en-us/lifecycle/products/microsoft-office-2016) |

## Exactly what changes in R-130 and R-153

Both entries stay as worded. They get one cross-reference each, no other edit. The project has no written rule on this;
the precedent is R-64, whose row names the decisions that superseded it in part. **R-130 and R-153 stay in force in the
code until slice 14a replaces them** (Admin, 2026-12-24): until then, two different account admins propose and approve,
and nothing reads an approval.

| R-130, option A | After R-155 and R-156 |
|---|---|
| Proposed by one account admin | Kept, and narrowed: also the holder of a position that may propose; never a person with role `MA` |
| Approved by a **different account admin** | **Replaced:** the current holder or deputy of the position whose turn it is, who needs no admin permission |
| Each with a fresh step-up | Kept |
| Bound to the digest of the exact configuration; any change needs a new approval | Kept |
| Synthetic accounts, mode `test`; activates nothing by itself | Kept: activation is a separate act |
| A live model provider is a separate decision | Kept (R-25); since 2026-12-30 R-168 (Accepted, Admin, 2026-12-30) says how a local model is approved, and `live` adapters stay refused |
| Real use needs two real account admins | **Replaced for connectors:** one IT admin and at least one other person in a position above. ADR 0003 still needs two account admins for resets and invitations |

| R-153 | After R-155 and R-156 |
|---|---|
| 1 Egress hosts; 2 the secret's reference | Kept. Slice 14 must name the exact Google hosts, so the `.example` detail then holds for mode `test` only |
| 3 What may be named: `mail`, `sim-mail`, mode `test` | Widened by slice 14 to provider `gmail`, first in mode `test`; mode `live` only with the Admin's separate authorisation (R-131) |
| 4 Any one account admin revokes; final | Kept, and the current holder of the approving position may revoke too (*detail*) |
| 4 **No time limit** | **Replaced:** a limit per step, a limit to use the approval, and lapsing (R-155) |
| 4 What slice 14 must decide: the time limit; an approver who loses the role | **Answered** by R-155 and R-156 |
| 5 A change is a new version; one approved version; only the latest may be approved | Kept |
| 6 Four routes, each for an account admin, the read included; no screen | **Replaced:** the approver reads and decides without an admin permission, and needs a screen |
| Refusals `self`, `digest_mismatch`, `wrong_state`, `stale_version` | Kept; new: `quality_role`, `no_approver`, `limits_not_set`, `not_your_turn`, `reports_to_proposer`, `lapsed`, `void`, `paused` |
| Limit: a proposal stays approvable if its proposer has lost the role | **Replaced:** it is void (R-156) |
| Limit: a proposal cannot be withdrawn | Kept: it is followed by a later version, or it lapses |
| Limit: two people are told apart by account only | Kept |
| It activates nothing: no module reads an approval | Kept until slice 14, whose activation and sync read it |

R-131 is not changed; R-157 answers its first owed item (which mail backend).

## Choices, answered: option A of each (Admin, 2026-12-24)

The options stay as they were offered, so that the reasons can be read later.

**OC-1. A proposer with nobody above.**
- **A.** The topmost position can approve but not propose; nor can the person holding it, in any other position. If
  the managing director is also the IT admin, somebody else must be given the IT admin's position first.
- **B.** The topmost position may propose, and a named person outside the line approves.
- **C.** The topmost position may propose with a second person of lower rank approving.

**Recommendation: A.** B needs a new kind of approver; C lets somebody approve for their own superior.

**OC-2. Who may change the structure, and how to stop someone choosing their own approver.**
- **A.** An org admin proposes a change; the holder of the topmost position, a different person, approves its exact
  digest with a fresh step-up. Nobody proposes or approves a change that names themselves, or that touches a position
  they hold or stand in for, or any position above it. The IT admin cannot take part at all: `account_admin` and
  `org_admin` are never one person (R-40). Open proposals keep the route they started with. Ending a holding or
  removing a power may be done by one org admin at once, because it only takes power away, but not in their own line.
  The first structure, and any change to the topmost position itself, is made by the operator on the host, as R-39.
  *Known limit:* whoever has that access to the host can already grant any admin permission; the change is audited,
  but not prevented.
- **B.** One org admin alone, audited.
- **C.** Two org admins.

**Recommendation: A.** B is today's weakness for roles and heads; C needs a second org admin, and neither may be
senior enough to decide who approves.

**OC-3. Whether to split IT and quality powers in the Admin role.**
- **A.** Yes. `account_admin` stays technical; `org_admin` stops being an author of documents, workflow templates,
  skills and role profiles; and one person cannot hold `account_admin` together with QMS role `MA`. This changes the
  author rules of R-57 (used for documents too) and R-101, so it is a small slice of its own. The one part R-155
  needs, that a person with role `MA` cannot propose a connection, comes with slice 14 either way.
- **B.** Only refuse the combination of `account_admin` and `MA`.
- **C.** Leave both as they are.

**Recommendation: A**, after slice 13b and not inside it. With OC-1 and OC-2 at A, the smallest organisation needs
three people: an IT admin, an org admin (who may also be the quality representative) and the managing director.

**To decide in that slice (Admin, 2026-12-24):** today one org admin alone can make someone else Quality Manager (`MA`)
or top management (`MD`) (`apps/api/qms_os/services/org.py:181-217`). Whether that needs a second person, and who, is
decided there.

**Also to decide in that slice, called slice 13c (Admin, 2026-12-24):** one org admin alone can deactivate a person above
them (`apps/api/qms_os/services/org.py:220-235`). That person's position then counts as vacant, so an approval would skip
that person (OC-4 A). Whether that needs a second person, and who, is decided there. *Detail:* a person whose sign-in
account is active cannot be deactivated until an account admin has disabled that account; a person without an active
account can.

**OC-4. Vacant positions.**
- **A.** Passed over at once, with an audit event, when there is neither a holder nor a current deputy, or when the
  only one is refused (`self`, `reports_to_proposer`). If nobody is left above, the proposal lapses.
- **B.** The step's time limit still runs, then it moves up.
- **C.** The proposal waits until the position is filled.

**Recommendation: A.** The decision goes to somebody more senior, never less. B only loses time; C can block for ever.

**OC-5. Default time limits** (suggested values to confirm on the settings screen; nothing applies until saved).
- **A.** 3 working days for each step (by the organisation's holiday calendar), and 7 calendar days to use an
  approval. Allowed range 1 to 30 days each. An activated connector's approval has no end date; it ends by revocation,
  a new version or a pause.
- **B.** 1 day and 3 days.
- **C.** As A, and an active connector needs a new approval every 12 months.

**Recommendation: A.** Working days keep a proposal from passing by over a weekend. C can be added later without
changing A.

**Addition (Admin, 2026-12-24):** each organisation sets its own working week and holidays, and working-day limits use
them. See *(1) Organisation structure*, *Working days*.

**OC-6. Connectors approved under the old rule.**
- **A.** Not carried over. When slice 14 is installed, a version without a route is never usable, whatever its status;
  its row stays as history, and the configuration is proposed again.
- **B.** They stay valid until they are changed.
- **C.** The current holder of the approving position confirms each one.

**Recommendation: A.** Only synthetic `test` versions can exist, and nothing reads them, so it costs nothing.

**OC-7. When a deputy's term ends** (found while writing (3)). A deputy approved; the term then ends as planned.
- **A.** The connector pauses, as for any approver who loses authority, until the holder approves it.
- **B.** The connector keeps running; only an early end of the term pauses it.

**Recommendation: A.** It is what the rule says, and the returning holder sees what was approved. The price is a pause
after each such absence unless the holder acts.

**Addition (Admin, 2026-12-24):** the position's holder may confirm the deputy's approval before the deputy's term ends;
then the connector does not pause. See *(3) When somebody loses the right*.

## Changes for the organisation slice (13b)

Mode `test`, synthetic data only, not an MVP-4 exit item. It changes no connector rule.

| Area | Change |
|---|---|
| Data | New tables, additive (R-14, R-63): `org_positions` (title, department, active, own time limit; one topmost by a partial unique index), `org_reporting_lines` (position, position above, from, ended; not itself, by a CHECK; one current line by a partial unique index), `org_position_holders` and `org_position_deputies` (person, from, to), `org_position_powers` (position, propose or approve, kind, from, ended), `org_structure` (one row: version number, the two limits and the working week, empty until set) and `org_structure_changes` (the exact change, digest, proposer, decision). No row is deleted; triggers refuse edits to closed history (as R-52). `delegations` stays as it is. The existing `holidays` table holds the organisation's holidays |
| API | `GET /api/v1/org/structure` and its history (org admin; the topmost holder; a holder sees their own line); propose, approve and reject a change; end a holding or a power at once; the limits, the working week and the holidays. Every write needs a fresh step-up. A new access level: the current holder of a position. The CLI: first structure, first holder, changes to the topmost position |
| Rules | One module answers three questions, with no other effect: who is above; who holds or stands in on a date; may this person propose or approve this kind. Deactivating a person ends nothing silently: their positions count as vacant and are listed |
| Screens | The structure as an indented list; one position with its holder, deputies, powers and history; a change form; review of a change with its full digest (as R-123); the limits, the working week and the holidays |
| Tests | Loops of one, two and many positions refused; two changes at once that would make a loop (PostgreSQL); one topmost; overlapping holders refused; dates at their first and last moment; working weeks other than Monday to Friday, and holidays, counted; no working week saved is refused; history unchanged; each part of OC-2's rule; every event present and without a name; no title in the code (scan); a position gives no read and no quality approval; screens; hand mutations of each refusal |
| Reviews | `access-segregation` also lists vacant positions, people who hold several, and combinations that must never happen |

## Changes for the slice that splits IT and quality powers (13c)

**Decided by the Admin on 2026-12-24** (OC-3 A; R-159). This answers both points OC-3 left to this slice: (c) and (g) for
who makes someone Quality Manager or top management, (j) for deactivating a person.

- **(a)** Org admin permission alone no longer makes anyone an author or proposer of documents, workflows, skills or
  role profiles; a quality role or being a department head still does, as today.
- **(b)** Nobody is both IT admin (`account_admin`) and Quality Manager (`MA`), whichever is given first, the
  first-admin route included, with a database backstop.
- **(c)** Giving someone the Quality Manager or top management (`MD`) role is proposed by an org admin and approved by
  the holder of the topmost position, as a new kind of structure change under the rules of R-158; the direct route is
  closed.
- **(d)** The Quality Manager's position reports directly to the topmost position, checked when the role is given, when
  that position moves and when it gets a holder.
- **(e)** Naming a department head needs the same approval as (c).
- **(f)** One person may be both org admin and Quality Manager.
- **(g)** The first Quality Manager and top management, and a topmost holder's own role, are set by the audited operator
  command.
- **(h)** One org admin may take these roles away alone; a reactivation that would bring one back needs the approval in
  (c).
- **(i)** When the operator adds a new topmost position, the Quality Manager's position moves directly under it in the
  same step.
- **(j)** Deactivating a person stays as it is: an active account must first be disabled by an account admin.

Existing roles and heads stay valid. Connector approval, and who approves documents, workflows, skills, complaints and
CAPAs, do not change.

**Two questions found before building, answered by the Admin on 2026-12-24 (option A of each):**

1. **Who writes a role profile.** Point (a) conflicted with R-150, which is Accepted: "an org admin who is not `MA` has to
   write the profile, since an author cannot approve it". With one Quality Manager nobody could then have had a role
   profile approved. **A:** a department head may write and read role profiles; a Quality Manager still approves, and
   never their own; org admin permission alone no longer writes them. Not taken: **B**, org admins as the one exception
   to (a); **C**, two people with role `MA`.
2. **The topmost holder as head of a department.** Nobody approves a change that names themselves, so nobody could have
   named the topmost holder head of a department. **A:** the operator command may name the topmost holder, and nobody
   else, head of a department; audited, refusals included. Not taken: **B**, that they cannot be named any more.

**Four readings, accepted by the Admin on 2026-12-24 as details:**

- **Getting the Quality Manager role (d).** Once a structure exists, the person must already hold a position directly
  under the topmost one, and every position they hold must be directly under it. So the topmost holder cannot be
  Quality Manager.
- **Reactivation (h)** includes a department that still has a head, because that brings the head's powers back.
- **Before a structure exists** nobody can be named department head. The operator can still set the first Quality
  Manager and top management.
- **Existing data that breaks (b) or (d):** the migration changes nobody. The `access-segregation` review lists each
  case, and the database refuses only new ones.

**As built (2026-12-24).** What was chosen while building is in R-159, each point marked *detail*.

| Area | Change |
|---|---|
| Data | Migration `c3d80b5f2e17`: one function and two triggers on `users` that refuse a row becoming both account admin and Quality Manager. No table, no column, no row changed |
| API | No new route. `POST /api/v1/org/structure/changes` takes four more kinds: `give_role`, `name_head`, `reactivate_person`, `reactivate_department`. The people and departments routes refuse them (`needs_approval`, `no_structure`) |
| Operator | `python -m qms_os.structure set-role EMAIL --role MA` (or `MD`) and `set-head EMAIL --department CODE`; `new-top` moves the Quality Manager's position |
| Authors | Workflows, documents, skills and role profiles no longer look at the org admin permission. A department head writes and reads role profiles |
| Screens | *Structure changes* (four more kinds; each change says whom or what it is about), *People* (does not offer the two roles) and *Departments* (only takes a head away); all three say why nothing can be approved while there is no structure |
| Reviews | `access-segregation` lists a person who is both, and a Quality Manager whose position is not directly under the topmost one or who has none; `review-org` proposes a head as a change |

## Changes for slice 14

In three pull requests: **14a** approval of connections, **14b** Gmail against the local fake, **14c** the live test
mailbox, which starts only after everything the Admin owes and a separate authorisation.

| Area | Change |
|---|---|
| Data (14a) | `connector_versions` gets the proposer's position, the approving position, whether a deputy acted, which holder confirmed it and when, the use limit and the time of activation; new statuses `rejected`, `lapsed` and `void` (the CHECKs are replaced, as in migration `b84d2f6a1c93`). New tables: `connector_approval_steps` (the fixed route with its working week and holidays, each step's start, limit and outcome) and `connector_pauses` (why, since when, resumed by whom) |
| Data (14b) | None expected beyond provider `gmail`; mail originals, cursors and batches exist (R-126, R-143) |
| API (14a) | Propose names the proposer's position; approve, reject and resume are for the position whose turn it is; confirming a deputy's approval is for that position's holder; the approver reads the version they must decide; activate, for an IT admin; a list of what waits for me. Losing `account_admin`, a disabled account and a deactivated person void or pause in the same transaction. An operator command records steps that ran out; the rules never depend on it having run |
| API (14b, 14c) | The Gmail adapter behind `MailProvider`; `MailProviderRegistry` takes it in mode `test` only against the fake, and in mode `live` only with an activated, unpaused approval of the same digest, checked before every sync |
| Screens (14a) | For the IT admin: connectors, versions, the route and whose turn it is, activate, revoke. For an approver: what waits for me, the exact configuration, the full digest, approve or reject, resume; for a holder, the deputies' approvals to confirm and when each term ends |
| Tests (14a) | Each row of the two tables above; both example organisations; every way to be the proposer in disguise (deputy, second position, promotion, a deputy from below); each limit just before and just after; a late check gives no extra time; a changed working week or holiday moves no running limit; a deputy's approval confirmed before the term ends does not pause, one confirmed too late, by the proposer or on another digest is refused; no path approves without a person; every way to lose authority, including lost and regained between two checks; approval, escalation and loss of authority at the same moment (PostgreSQL); old versions unusable |
| Tests (14b) | M1 to M3 against the fake; an expired `historyId` gives a full sync; rate limits, outages and wrong answers; read-only calls only; no network but the fake's local address; no secret in a log, response or audit event; a paused connector fetches nothing and catches up afterwards |

**To settle in slice 14's own R-entry:** how Gmail labels meet the folders of a mailbox scope (R-142), since one message
can carry several; whether a label change is a new revision (R-128); how the `.example` limits of R-142 and R-153 open
for exactly one authorised test mailbox; where the token is stored.

**To decide in slice 14a (Admin, 2026-12-24):** whether days, working days and holidays should follow a time zone set by
the organisation instead of UTC. Slice 13b counts UTC days (R-158, point 5), and a UTC day starts at 05:30 in India.
**Decided (Admin, 2026-12-24):** yes, one time zone per organisation, saved and approved with the time limits, with no
default; a running proposal keeps its own. The Admin decided four more points for slice 14a the same day: a holder
whose sign-in account is disabled, never activated or missing is passed over at once, and a short lockout does not
count; the Quality Manager neither proposes nor approves; a newer proposal for the same connector ends the one still
waiting; approvers get a list of what waits for them, and e-mail reminders come later.

**Slice 14a as built (2026-12-24).** What was chosen while building is in R-160 (Accepted, Admin, 2026-12-25, via
pull request #96). The Admin decided its three open choices as built: an account admin who may propose puts an approved
connection into use; the connection in use ends at once when a newer version is approved; the approval stays when its
approver later comes to stand under the proposer, but that person can neither confirm nor approve it again.

| Area | Change |
|---|---|
| Data | Migration `d94e6a2b7f18`: `org_structure.time_zone`; twelve columns on `connector_versions`; the tables `connector_approval_steps` and `connector_pauses`. The working week, the holidays and the zone are kept once per proposal (`calendar_json`), not on each step |
| Rules | `apps/api/qms_os/connectors/authority.py`: who may decide, the walk up the line, lapse, void and pause, worked out from the dated history; `changing_rights` around every change of a right |
| API | `GET /api/v1/admin/connectors/{connector}` and `POST …/versions`, `…/activate`, `…/revoke` for the IT admin; `GET /api/v1/connections` and `POST …/approve`, `…/reject`, `…/confirm`, `…/resume`, `…/revoke` for the approver, who needs no admin permission. The old approval route for account admins is gone |
| Operator | `python -m qms_os.connectors record` writes down steps that ran out |
| Screens | *Connectors* and *Waiting for me*; the time zone on *Time limits and holidays* |

**Slice 14b as built (2026-12-24).** What was chosen while building is in R-161 (Accepted, Admin, 2026-12-25, via
pull request #97). The Admin decided its open choice as built: a scope must cover every place of a message with several
labels. No migration and no new route.

| Area | Change |
|---|---|
| Adapter | `apps/api/qms_os/mail/gmail.py`: `GmailProvider` behind `MailProvider`, mode `test`, `GET` only, to `127.0.0.1` only, no credential. The fake is a test file, `apps/api/tests/gmail_fake.py` |
| Approval | `apps/api/qms_os/connectors/gate.py`: whether this provider may be used for this mailbox now; `services/mail_sync.py` asks before the provider is contacted, before every page and at the commit |
| Labels | A scope must cover every place a message is in; a label change is not a new revision |
| Proposal and screen | Provider `gmail` with the scope `gmail.readonly`; *Connectors* lets the IT admin choose the provider |

The first two points of *To settle* above are answered there; the `.example` limits and the token stay for slice 14c.

**Still owed by the Admin for 14c (R-131):** the app registration in the organisation's Google Workspace; the dedicated
test mailbox with synthetic messages; where the token is kept, outside the repository and every log; Google's terms
read; the exact hosts; authorisation of the exact mailbox and scope; one real IT admin and a different real person in a
position above. Claude Code never handles the credential's value.

## Consequences

- Slice 14 waits for slice 13b. The MVP-4 exit does not: neither is an exit item (R-125, R-131).
- The approver is chosen by the organisation's structure, not by who has an admin permission. The structure becomes as
  sensitive as the approval itself, which is why OC-2 matters most.
- More can go wrong safely: a vacancy, a holiday or a resignation can stop mail from being fetched. That is intended;
  nothing is lost, because a resumed sync catches up.
- Not covered: quality approvals by position, several organisations in one installation, matrix or dotted reporting
  lines, and one human with two accounts (R-57's limit).

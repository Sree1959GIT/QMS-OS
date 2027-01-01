# QMS OS — Run the demo locally

A guided walk through QMS OS on your own computer, in a demo filled with invented records. **Invented data only**: every
person, department and project comes from `apps/api/qms_os/fixtures.py` (addresses under the reserved domain
`fixture-org.example`), and every document, complaint and message from `apps/api/qms_demo/full.py` (R-183). Never put
real people, real evidence or a real organisation into a demo database.

Set-up (sections 1 to 4) comes first, most of it for five accounts. The guided walk (section 5) then takes about 20 minutes.
Section 6 is a second walk, for workflows. What was checked is in section 8.

## 1. What you need

- The project in `D:\QMS-OS`, with its virtual environment (`scripts\setup-venv.bat`; Python 3.12). If yours is elsewhere,
  change that part of every line.
- Node 24.13.1 and pnpm 10.34.6 for the UI build.
- An authenticator app that accepts a TOTP set-up key or `otpauth://` link (SHA-1, 6 digits, 30 seconds).

**Use the Command Prompt (cmd), not PowerShell:** press the Windows key, type `cmd`, press Enter. Copy the lines below one
at a time, in order, and keep the same window open. In a new window, first copy the line `set DEMO=demo1` and the block
"The settings" again.

The demo folder. It lies **outside any Git work tree** (the key command refuses a path inside one) and will hold the
database, the key and the folder `originals`, which stays empty for now:

```
set DEMO=demo1
mkdir D:\QMS-OS-TEMP\%DEMO%
mkdir D:\QMS-OS-TEMP\%DEMO%\originals
```

If `mkdir` says that the folder already exists, take another name in the first line, for example `demo2`.

The settings. They live in this window only; never write them to a tracked file. The last two lines clear the settings of the
live mailbox:

```
set QMS_MODE=demo
set QMS_DATABASE_URL=sqlite:///D:/QMS-OS-TEMP/%DEMO%/demo.db
set QMS_AUTH_KEY_FILE=D:\QMS-OS-TEMP\%DEMO%\demo.key
set QMS_EVIDENCE_DIR=D:\QMS-OS-TEMP\%DEMO%\originals
set QMS_LIVE_MAILBOX_FILE=
set QMS_LIVE_MAIL_PROVIDER=
```

## 2. Fill the database and make the key

The second line drops and makes again the demo database, with the invented records:

```
cd /d D:\QMS-OS\apps\api
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.seed --full
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth generate-key --out D:\QMS-OS-TEMP\%DEMO%\demo.key
```

`--full` refuses, before it changes anything, unless `QMS_MODE` is `demo`, the database is SQLite, `QMS_EVIDENCE_DIR` names
an existing empty folder outside every Git work tree, and neither `QMS_LIVE_MAILBOX_FILE` nor `QMS_LIVE_MAIL_PROVIDER` is
set. It never empties a folder, and `generate-key` refuses an existing key file: to start again, use a new demo folder
(end of section 5). It creates no account, permission, mailbox scope or
connection. It makes:

| Screen | Invented records |
|---|---|
| Structure | 8 positions, one of them vacant, with time limits; the Head of Engineering is deputy of the Managing Director for 90 days |
| Documents | `DEMO-01` approved; `DEMO-02` waiting for approval |
| Complaints | 1 `detected` (new), 2 `human_review` (waiting for approval), 3 `executed` (done, to be checked), 4 `closed`, 5 `proposed` |
| CAPAs (corrective and preventive actions) | 1, raised from complaint 5, `proposed` |
| Message drafts of the Head of Sales | 1 waiting for its author; 2 discarded |

Without `--full` the seed makes only the people, departments and projects, as before, and runs in `demo` or `test` mode;
`--demo` adds an audit programme. The two options cannot be combined.

## 3. Accounts (`demo-account`, R-81)

Demo accounts are made on the host with a demo-only command, in the same window. The last two lines ask you to type the
address again to confirm:

```
cd /d D:\QMS-OS\apps\api
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth demo-account ma@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth demo-account md@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth demo-account mkt_head@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth demo-account qa_head@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth demo-account it_head@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth grant-org-admin ma@fixture-org.example
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth grant-account-admin it_head@fixture-org.example
```

| Job title in the demo | Signs in as | Person id | Extra permission |
|---|---|---|---|
| Quality Manager, and organisation admin | `ma@fixture-org.example` | 1 | organisation admin |
| Managing Director | `md@fixture-org.example` | 2 | none |
| Head of Quality Inspection, a trained auditor | `qa_head@fixture-org.example` | 3 | none |
| IT Administrator | `it_head@fixture-org.example` | 5 | account admin |
| Head of Sales | `mkt_head@fixture-org.example` | 7 | none |

The screens show people mostly by their id. The IT Administrator can be neither organisation admin nor Quality Manager
(R-40, R-159).

`demo-account` asks for a password twice (never from arguments or the environment), prints a set-up link and key for your
authenticator app, asks for the current code, and prints ten recovery codes once. It refuses to run unless
`QMS_MODE=demo` and the database is SQLite, and refuses an address outside `fixture-org.example`, a person not in the
database or inactive, and anyone who already has an account. It grants no role or permission. Each account writes the audit
event `auth.demo_account.created`, with no password, code or secret. The command bypasses the two-admin invitation
(ADR 0003), which is why it exists for invented people in demo mode only. One operator now holds all five accounts and the
system cannot tell (R-57).

**Each code works once.** After setting up an account, and between two sign-ins of the same person, wait for the next code.
Otherwise the sign-in is refused ("Error 401: the sign-in details were not accepted").

## 4. Build and start the UI and API on one origin

Build the UI (it goes to `apps\admin-web\dist`):

```
cd /d D:\QMS-OS\apps\admin-web
pnpm install --frozen-lockfile
pnpm run build
```

Start the server, in the same window. It keeps running there; to stop it, press Ctrl+C:

```
cd /d D:\QMS-OS\apps\api
D:\QMS-OS\.venv\Scripts\python.exe -m uvicorn qms_os.main:create_app --factory --host 127.0.0.1 --port 8010
```

Open `http://127.0.0.1:8010/`. The API serves the built UI on the same origin (R-66); there is no other server. Keep it on
`127.0.0.1`. When your last code is older than 5 minutes, an action asks for a new one.

## 5. The guided walk (about 20 minutes)

Use one browser profile or private window per person, so that nobody has to sign in twice. Without that, sign out and in
again at steps 8, 13, 14, 16, 17 and 18.

**The Quality Manager** signs in (`ma`).

1. *Structure* menu, **Structure**. The Managing Director is at the top, with a deputy. The Warehouse Supervisor is vacant.
2. *Records*, **Documents**, **Open** `DEMO-02`. Revision 1 is "draft (submitted)". Press **Approve this digest**: it is now
   approved, and takes effect on 2027-02-01. The Head of Engineering wrote it, so they could not approve it.
3. *Complaints and messages*, **Complaints**. Five complaints in five states. **Open** complaint 1. Under "Triage complaint 1"
   enter owner `7` (Head of Sales) and press **Confirm this digest**: the status is `triaged`.
4. **Open** complaint 2. Under "Approve complaint 2" press **Confirm this digest**: the status is `approved`.
5. **Open** complaint 3. Under "Verify independently complaint 3" write a note and press **Confirm this digest**. It is
   refused: "Refused by the server (self, 403)". The Quality Manager approved this action, so somebody else must check it.
6. **CAPAs**: one, raised from complaint 5. **Message drafts**: "No message draft of yours." Nobody sees another person's
   drafts, not even the Quality Manager.
7. As organisation admin: *Organisation*, **Mailbox scopes**. Owner "Fixture Sales Head", covers "the whole mailbox",
   **Grant mailbox scope**. The state is `awaiting_owner`: nothing can be read yet.

**The Head of Sales** signs in (`mkt_head`).

8. **Message drafts**. Draft 2 is discarded. **Open** draft 1, read it, and press **Approve this digest**. The outbox shows
   "pending". Nothing leaves the computer: the sender is simulated.
9. **My mailbox scopes**, **Opt in**. The state is `active`.
10. **Open proposals**, then **Sync now**. "Sync finished. Stored: 9; …" These are invented mails; no mailbox is connected.
    The table shows what fixed rules found in them, each with a short quote.
11. In the row of kind `complaint` press **Write a complaint**, write a summary and a detail in your own words, and press
    **Register complaint**. It becomes complaint 6.
12. **Complaints**, **Open** complaint 6. Under "Draft a reply to complaint 6" choose the mail, enter
    `buyer.a@customer-a.example`, a subject and a body, and press **Save as message draft**. It waits under
    **Message drafts** as draft 3.

**The Head of Quality Inspection** signs in (`qa_head`).

13. **Complaints**. Only complaint 3 is listed: it waits for an independent check, and this person is a trained auditor.
    **Open** it, write a note under "Verify independently complaint 3" and press **Confirm this digest**.

**The IT Administrator** signs in (`it_head`).

14. *Technical connections*, **Connectors**, kind "Mailbox". Provider `sim-mail`, mailbox `intake@fixture-org.example`, host
    `mail.fixture-org.example`, name of the secret `test-mail-secret`. Press **Propose**.
15. Version 1 is "waiting for approval", with its route and time limit. There is no button to approve it.

**The Managing Director** signs in (`md`).

16. *Technical connections*, **Waiting for me**. Read the configuration and press **Approve**.

**The IT Administrator** again.

17. **Connectors**, **Refresh**, **Put into use**. The version is "approved and in use". It is a test connection: nothing
    outside this computer is reached.

**The Quality Manager** again.

18. **Complaints**, **Refresh**, **Open** complaint 3. Under "Close complaint 3" press **Confirm this digest**: the status is
    `closed`. Four people took part: one registered it, one acted, one approved and closed, one checked.
19. Complaint 6 from the mail is in the list and waits for triage.

**To repeat the walk**, stop the server (Ctrl+C) and use a **new demo folder**: the seed refuses a filled folder `originals`, and
`generate-key` refuses an existing key file. Do sections 1 to 4 again with another name in the first line, for example
`set DEMO=demo2`. The UI needs no second build. The accounts are new: delete the old entries in your authenticator app.
When you are done, delete the demo folders.

## 6. The workflow walk

It needs only the accounts of the Quality Manager (`ma`) and the Head of Quality Inspection (`qa_head`).

As `ma` (org admin and author):

- *Organisation* menu (shown with the org-admin hint): **Departments** and **People** (create, change, deactivate,
  reactivate; your own record is refused). Because there is a structure, a
  new Quality Manager, top management or head of a department is proposed here and approved by the Managing Director under
  *Structure changes* (R-159). **Role grants**, **Projects**, **Access preview** (per person and per
  agent), **Agents** (enrol, view, revoke; zero by default), **Workflow grants** (with each guideline's
  classification). A change asks for a step-up when the last one is older than 5 minutes.
- *Workflow* menu: **Guidelines**: create a guideline owned by Quality (fixture) and a template in it.
  **Proposals**: enter a request such as "Plan an internal audit of the Purchasing department within 30 days.",
  answer the questions, create a draft in the template; the validator lists errors with their codes and
  **Submit for approval** is refused (422) while an error remains. In the graph JSON, give the `approve_report` step a
  role, evidence and due days, save, and submit: the version becomes `proposed` with its digest.
- **Approval inbox**: open the version; **Approve this digest** is refused for you (you wrote it: no self-approval).

Sign out, sign in as `qa_head`: **Approval inbox**, open the same version (digest, diff against the baseline,
validator result) and approve the shown digest with an effective date (step-up when asked). The version becomes
`baselined`; it can no longer be edited.

## 7. What the demo can and cannot show

Can show: everything in sections 5 and 6, among it the refusal of approving or checking one's own work.

Cannot show:

- **Real mail or sending.** The mails come from a simulated provider, and no message leaves.
- **Registering a complaint without a mail, and writing a message draft that answers no complaint:** no screen yet (P1-5).
  The seed therefore made those records itself.
- **The text of a document.** The screen shows its data and checksum only.
- **Skill versions and role profiles:** the screens are there and empty.
- **The audit module** (programme, findings, corrective actions, risks) and **management review:** no screen.
- **Account administration:** no screen. The invitation route is in Appendix A.
- **Deputies at work, and time limits running out:** both are saved, but the walk does not wait for days.
- **Agents** are records only; starting a case has no screen. **PostgreSQL:** the seed supports SQLite only.
- The audit trail shows the records of `--full` as made by these people through the channel `cli`. One command made them.
- Anything real: real people, real evidence, live connections or models.

## 8. What was checked (2027-01-01)

Checked by Claude Code on Windows 11, by program and not by a person, with one synthetic database in a folder outside the
repository that was removed afterwards:

- The commands of sections 2 and 3, each once, on a fresh folder. `--full` was refused with a live mail setting present, and
  refused again on the filled folder.
- The server of section 4 on port 8010. The test-only bootstrap does not exist there.
- **The browser walks:** `apps/admin-web/e2e-demo/walkthrough.spec.ts` in Chromium, both tests passed: every step of section 5
  with five accounts, and section 6. No content security policy violation, and nothing in browser storage. The workflow
  walk ran first, in the same database.
- `apps/api/tests/test_demo_full.py`: each refusal with database and folder unchanged, the seed without `--full`, who sees
  which records, and that nobody approved their own proposal. This runs in CI; the browser walks do not.

- Later the same day, with the commands written out in full: every line of sections 1 to 4 and of Appendix A was typed once, by
  program, into a Command Prompt window. Each ended without an error, and the server answered. Only the lines for the browser
  walks below were not run again.

Not checked: the time a person needs (20 minutes is an estimate), other browsers, and PostgreSQL.

To run the browser walks (for developers): build the UI, start a fresh demo with the five accounts, set `QMS_DEMO_ACCOUNTS`
for that run only (its form is at the top of the test; never write it to a file), then:

```
cd /d D:\QMS-OS\apps\admin-web
pnpm exec playwright test --config playwright.demo.config.ts
```

## Appendix A. Accounts through invitations (the earlier route)

This route uses only the real invitation rules (ADR 0003) and no demo-only command, but it is long, and the
steps between the CLI commands are HTTP calls because MVP-1 has no account administration screen. It needs a
first account admin.

### A.1 The first account (account admin)

```
cd /d D:\QMS-OS\apps\api
D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth bootstrap-admin --email viewer@fixture-org.example --name "Fixture Viewer"
```

It runs only while no active account admin exists. It asks for a password twice (never from arguments), prints a
set-up link and key to add to your authenticator app, asks for the current code, and prints ten recovery codes once.
The fixture viewer becomes the **account admin** (QMS role `VIEWER`: no QMS rights). An account admin cannot also be
an org admin (R-40), so the org screens need a second person.

### A.2 Invitations

Here a demo user gets an account the way a real user would: an invitation for an existing person record, a one-time link plus a verification code, and
the person sets their own password and enrols TOTP. **There is no account administration screen in MVP-1**, so the
invitation and set-up steps are HTTP calls to existing `/api/v1` routes, made with any HTTP client that keeps the
session cookie it is given (Secure, HttpOnly, path `/api/v1`) and sends it back to `http://127.0.0.1`, and sends the
CSRF token in `X-QMS-CSRF` on every POST. If your client does not send the cookie back over plain http, send it
yourself in a `Cookie` header (A.3).

This route needs three people besides the account admin:

| Person (fixture) | Why |
|---|---|
| `md@fixture-org.example` (Top Management) | the **second account admin**, needed because after the first invitation every invitation needs two account admins |
| `ma@fixture-org.example` (quality representative, `MA`) | **org admin** and workflow author: the organisation screens, guidelines, proposals |
| `qa_head@fixture-org.example` (head of Quality (fixture)) | a different **qualified approver** for guidelines owned by Quality (fixture) (R-56) |

Steps (each HTTP call below was checked on 2026-10-22 by a scratch script; see A.3):

1. Sign in as the account admin: `POST /api/v1/auth/login` with `{"email", "password", "code"}`; keep the cookie and
   the `csrf_token` from the response. Then `POST /api/v1/auth/step-up` with `{"code"}` (a code from a **later**
   30-second step than the one used to sign in; each step is accepted once). `GET /api/v1/admin/accounts` lists
   `user_id` for each person.
2. Invite `md`: `POST /api/v1/admin/accounts/{user_id}/invite`. While exactly one account-admin record exists this is
   the **single-admin bootstrap invitation**: both parts (`verification_code` and `link_token`) go to this one admin,
   `split_knowledge` is `false`, and it is flagged (`auth.invite.single_admin`; ADR 0003). Acceptable for synthetic
   demo people only.
3. Set up `md` (no sign-in): `POST /api/v1/auth/setup` with `{"token", "verification_code", "password"}` returns
   the person's authenticator `secret` and `otpauth_uri` (add it to the authenticator app), then
   `POST /api/v1/auth/setup/confirm` with `{"token", "code"}` returns ten recovery codes.
4. Make `md` the second account admin on the host: `D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth grant-account-admin md@fixture-org.example`
   (type the address again to confirm).
5. Invite `ma` and `qa_head` with two admins: the account admin requests (`POST .../invite`; the response holds the
   `verification_code` only), `md` signs in, steps up and approves
   (`POST /api/v1/admin/account-actions/{id}/approve`; the response holds the `link_token` only,
   `split_knowledge` `true`). Set each person up as in step 3 with that link token and verification code.
6. Make `ma` the org admin on the host: `D:\QMS-OS\.venv\Scripts\python.exe -m qms_os.auth grant-org-admin ma@fixture-org.example`.

Keep the passwords, keys and recovery codes only for the life of the demo; they protect synthetic accounts in a
throw-away database. Note that **one operator now holds four accounts**: the system cannot tell (R-57), which is one
reason this is a demo of synthetic people only.

### A.3 What was checked on this route

Checked on 2026-10-22 by a scratch script (`D:\QMS-OS-TEMP\scratch\s11\demo_probe.py`, not in the repository; it
printed status codes only, never a password, secret, token, code or recovery code), against a database seeded by
`python -m qms_os.seed` and a server started with the `uvicorn` command of section 4 in `demo` mode:

- the seed, `generate-key`, `grant-account-admin` and `grant-org-admin` ran as the real commands (exit 0; the
  confirmation typed on standard input);
- `bootstrap-admin` was run through its own function (`qms_os.auth.cli.run_bootstrap`) with the password and code
  supplied by the script, because the command reads the password with `getpass`, expected (not verified) to need a terminal; **the
  command itself has not been run in a real terminal**;
- `/api/v1/health` 200; `/` (the built UI) 200; the test-only bootstrap path 405 (absent; the UI's static mount
  answers POST with 405); every sign-in, step-up, invitation, approval, set-up and confirmation 200;
  `split_knowledge` `false` for the first invitation and `true` for the two-admin ones;
- `ma`'s session hints `org_admin` and `workflow_author` true, `account_admin` false; `qa_head`'s `workflow_author`
  true; `GET /api/v1/org/departments` and `GET /api/v1/workflow/proposals` as `ma` 200;
  `GET /api/v1/workflow/versions?status=proposed` as `qa_head` 200.
- The script's HTTP client did not send the Secure cookie back over plain http in this run (observed 2026-10-22,
  not checked against that client's documentation; not an upstream claim this guide relies on), so the script sent
  the cookie in a `Cookie` header. Chromium does send it to `127.0.0.1` (C-156).
- In one earlier run one `setup/confirm` answered 422 once; it was not seen in the next two runs and its cause was
  not found.

## Appendix B. What was checked on 2026-10-22

Kept as it was written. Its section numbers are those of this guide at that date; the demo then had no invented records, and
the test now has the changes named in section 8.

**Browser walk-through in `demo` mode** (local only, not in CI): `apps/admin-web/e2e-demo/walkthrough.spec.ts` with
its own config `apps/admin-web/playwright.demo.config.ts` (Chromium 153, Playwright 1.63.0; it reuses `e2e/totp.ts`,
`e2e/csp.ts` and the Guidelines helper in `e2e/workflow.ts`). CI's `pnpm run e2e` uses the default config, whose
test folder is `e2e`, so it does not run this test. A scratch orchestrator outside the repository
(`D:\QMS-OS-TEMP\scratch\s11\demo_walkthrough.py`; it prints exit codes and the commands' own non-secret lines, never
a password, secret, code or recovery code) did, in a new folder outside the work tree:

1. `python -m qms_os.seed` and `python -m qms_os.auth generate-key`: exit 0;
2. `demo-account ma@fixture-org.example` with `QMS_MODE=test`: exit 1, "Refused: demo accounts exist only in demo
   mode (QMS_MODE is test)";
3. `demo-account` for `ma` and `qa_head` in demo mode: exit 0 each, "Demo account created for ... (no role or
   permission granted)"; `demo-account` for `ma` again: exit 1, "Refused: ma@fixture-org.example already has an
   account";
4. `grant-org-admin ma@fixture-org.example`: exit 0;
5. waited for the next 30-second TOTP step; started the server with the `uvicorn` command of section 4 (port 8792);
   `/api/v1/health` 200; the test-only bootstrap path 405 (absent: the UI's static mount answers POST with 405);
6. `pnpm exec playwright test --config playwright.demo.config.ts`, with the two accounts in the environment;
7. removed the folder (database and key).

The test signs in as `ma` (the *Organisation* menu shows), creates a department, a guideline of Quality (fixture)
and a template on the Guidelines screen, makes a proposal, answers its questions and drafts a version; the validator
shows `open_question` and **Submit for approval** gets "Error 422: the workflow is incomplete: ..."; the graph is
fixed and the submission accepted (status `proposed`, a 64-hex digest); `ma`'s own approval gets "Error 403: Not
available."; `ma` signs out; `qa_head` signs in in a separate browser context (no *Organisation* menu), opens the
version in the approval inbox, sees the same digest and "The validator reports no errors.", approves, and the screen
shows "Version 1 baselined" with that digest. No web storage is written and no CSP violation is reported on either
page. Printed by the last of three passing runs:

```
demo walk-through: department demo4662, version 1 baselined, digest 36d33ec20fb1a4f7708d30968163cb803a4e754e37828571d45d7913b2c02c77
  ✓  1 [chromium] › e2e-demo\walkthrough.spec.ts:41:1 › demo walk-through: department, guideline, template, proposal, draft, validator refusal, fix, submit, baseline by a second approver (14.4s)

  1 passed (18.8s)
```

Before the wait in step 5 was added, five of eight runs failed and three passed. Four failures stopped at a sign-in
(line 24 of the test); the one page snapshot read showed `ma`'s first sign-in refused with "Error 401: the sign-in
details were not accepted", which is what happens when a sign-in falls in the TOTP step the set-up used (each step
is accepted once, section 3). The fifth failure's detail was lost (the orchestrator could not print it). With the
wait, three of three runs passed. The digest is the same in every run, as
expected: the same fixture, graph and ids give the same canonical JSON (R-59).

**Not checked:**

- The command in a real terminal: the orchestrator answered its prompts through pipes. On the expectation (not
  verified) that `getpass` on Windows reads the console rather than a pipe, the child process replaced `sys.stdin`
  with a wrapper of the same pipe so that `getpass` would take its fallback of reading standard input; the runs show
  the password was accepted that way. Everything else was the real entry point (`main`, its
  guard, its key and database loading). The stubbed-input tests are `apps/api/tests/test_demo_account_cli.py`.
- Whether a step-up dialog appeared during the walk-through: the test confirms one if it does; with the 5-minute
  window after a fresh sign-in none is expected. The dialog itself is covered by the `test`-mode browser tests.
- People, Role grants, Projects, Access preview, Agents and Workflow grants in `demo` mode (of the organisation
  screens only Departments is in the walk-through; all are covered by the `test`-mode browser tests); browsers other
  than Chromium; another machine.

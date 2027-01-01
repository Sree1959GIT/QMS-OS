# QMS OS — Session handoff

**Purpose:** the current state, read at the start of every session. Check each claim against the live Git checkout.
Do not put secrets or private organizational data here.

**Older results:** everything this file held until 2027-01-01 (results per slice, test counts, hand mutations, the chain of
merges) is now in [history/HANDOFF-until-2027-01.md][h], under the same headings. Where a test, an exit record
(`docs/MVP1-EXIT.md` to `docs/MVP4-EXIT.md`) or another document names `docs/HANDOFF.md` for such a result, look there.

**Rule:** a finished slice gets at most three lines here. Its details go into its pull request and its R entry in
`docs/DECISIONS.md`. This file stays under 300 lines.

## Snapshot to verify

- Repository: this repository (`QMS-OS`); confirm the remote with `git remote -v`.
- Specification: `docs/SPECIFICATION.md`, v3.0 dated 29 September 2026. Verify title and version locally.
- Baseline recorded here: `main` at `422197a` (pull request #112, merged 2027-01-01 10:45:36 UTC: the demo filled with invented
  data, and a guided walk; R-183). Its CI run 53118515870 passed all ten checks; `main` run 53127492303 is `success`.
- Work in progress: branch `feat/audit-trail-fixed`: slice P1-1, the audit trail fixed in the database (Admin, 2027-01-01;
  R-184 Proposed). Built and tested; not merged.
- Stage: MVP-0 to MVP-4 declared met (R-29, R-82, R-103, R-124, R-162), each with accepted gaps named in its exit record.
  Slices 14a, 14b and 14c are built. Slice 15 (WeKnora) is deferred and slice 16 (Hindsight) is not started; neither is claimed.
- **No slice starts before the Admin says so.**
- Mode: synthetic only. No live connectors, staff accounts or model credentials are configured in this repository,
  and none has been verified; do not claim they are configured.
- Re-verify branch, HEAD and working tree with Git at session start; this file may be stale.

## Verified state

What exists on `main` today. Modes: `simulated` (an invented stand-in answers), `test` (real code, invented data), `live`.
**Nothing is `live`.** For the results of an area, search its R number in the [history][v].
- **Sign-in:** Local accounts with password and authenticator code, sessions, lockout, recovery codes, resets by two people,
  and a fresh second sign-in for decisions. Mode `test`. R-3, R-39 to R-41, R-81; ADR 0003. [History][v]
- **Organisation:** Departments, people, roles, grants and agents; the structure of positions with holders and deputies;
  quality and IT powers held by different people. Mode `test`. R-30, R-31, R-47 to R-49, R-154, R-158, R-159; ADR 0012. [History][v]
- Audit programme, findings and corrective actions, risk register and an append-only audit trail, which the database refuses to change
  (R-184 Proposed). Mode `test`. R-9; `docs/MVP1-EXIT.md`. [History][v]
- **Documents:** Controlled documents with revisions, approval and obsoletion; originals in an interim evidence store
  for synthetic files only. Mode `test`. R-34, R-50 to R-54, R-83 to R-97. [History][v]
- Search limited to what the asker may read, and answers that quote their source or say that no authorised source exists.
  No model is used. Mode `test`. R-89, R-91, R-99. [History][v]
- **Workflow:** Guidelines with a completeness check, baseline approval bound to the exact version, and cases.
  Mode `test`. R-32, R-33, R-56 to R-64, R-74 to R-80; ADR 0006, ADR 0008. [History][v]
- **Agents:** Skill versions, role profiles and a small role pack, as records only; no agent can sign in or run. Mode `test`.
  R-48, R-49, R-101, R-150. [History][v]
- A chat simulator, and a rules router that no channel uses yet. Modes `simulated` and `test`. R-100, R-145. [History][v]
- AI runs on local models only, and a local model needs the approval of two people. No real model is connected; the providers
  are `simulated`. R-17 to R-26, R-168; ADR 0005. [History][v]
- **Voice:** A transcript confirmed by its speaker, a written answer, a short spoken summary, "read it" and "explain"; pending
  work survives a stop of the server. Speech is `simulated`. R-115 to R-120; ADR 0010. [History][v]
- A Telegram adapter that talks only to a fake on this computer. Mode `test`. R-121. [History][v]
- **Mail:** Mailbox scopes that need a grant and the owner's consent, a mail parser with fixed limits, sync that stores nothing
  twice, and proposals by fixed rules. Modes `test` and `simulated`. R-141 to R-144, R-164 to R-167. [History][v]
- "Sync now" for the owner, and the lists of messages and proposals in pages of 20. Modes `simulated` and `test`.
  R-163, R-169, R-172. [History][v]
- Gmail adapter, its live setting with limits, sign-in, key and guide for one test mailbox: built and tested against a local fake
  only, **never tried at Google**. Mode `test`. R-161, R-170, R-171; `docs/LIVE-MAILBOX-TEST.md`. [History][v]
- **Complaints:** Complaints and CAPAs from a mail proposal to closure; owner, approver and verifier are three people.
  Mode `test`. R-146, R-151. [History][v]
- Message drafts, approval of the exact text, and an outbox whose sender is `simulated`; nothing starts a delivery.
  R-147. [History][v]
- **Memory:** A memory bank per person and role (a new role starts an empty one), and a shared bank written only after a human
  review. Not used by any answer. Mode `test`. R-148. [History][v]
- **Vault:** Export of derived notes into one folder per agent; an edited note comes back as a proposal only. Mode `test`.
  R-149. [History][v]
- **Connections:** A technical connection works only after a proposal and an approval by the position above; approvals have
  time limits and can lapse. Mode `test`. R-153, R-155 to R-157, R-160. [History][v]
- **Screens:** Admin web app: sign-in, organisation, structure, workflow, approvals, records, complaints, messages, mailbox
  scopes and connections. The server decides every refusal. Mode `test`. R-65 to R-73, R-122, R-123, R-152, R-163; ADR 0007. [History][v]
- Read-only super admin skills under `.claude/skills/`. R-38, R-46. [History][v]

### Latest full test counts

- CI run 53008375000 on `14a6d3e` (the same files as `b673236`), all ten checks passed: SQLite on Python 3.12 and on 3.11
  3,105 passed, 39 skipped each; PostgreSQL 1,398 passed (`postgres-tests`) and 3,147 passed, 1 skipped (`postgres-suite`);
  24 browser tests. Locally: 310 component tests.
- `pnpm audit`: 8 low or moderate advisories, all in development tools; CI fails from `high` on.

### What CI needs

- `.github/workflows/ci.yml` runs on pull requests to `main`, pushes to `main` and by hand. It uses no secrets; actions are
  pinned to commits and Python packages by `apps/api/constraints-ci.txt`.
- Ten jobs: `test`, `test-py311`, `lint`, `types`, `frontend`, `e2e`, `secret-scan`, `postgres-tests`, `postgres-suite` and
  `postgres`. The last one passes only if both parts before it passed.
- Eight are required on `main`, which must also be up to date; the two PostgreSQL parts are not required by name (R-13, R-71).
  Pull requests and a linear history are required; deleting `main` and force-pushes are blocked.
  Who may bypass these rules cannot be seen through the public API.
- Time limits: `postgres-tests` 30 minutes, `postgres-suite` 45 minutes (Admin, 2026-12-30). **If the times keep climbing, split
  the suite again; do not raise a limit again.**
- If `e2e` crashes, download the artifact `e2e-server-log` of the failed run before running it again (R-98).
- **First Linux install of the R-3 dependencies: verified (by step results).** CI runs on `ubuntu-24.04` with
  Python 3.12.10 passed step "Install" (`pip install -e ".[dev]" -c constraints-ci.txt`, pinned argon2-cffi,
  argon2-cffi-bindings, cffi and cryptography) and step "Test", whose modules import argon2 and cryptography
  (2026-10-06; the install log was not read: the logs API returns `403` without a token).

### What this PC needs

- **Windows Smart App Control:** on 2026-10-06 it blocked SQLAlchemy's unsigned `_row_cy` extension (Code
  Integrity events 3033/3077), so the tests could not load; later that day its state read `0` (off). Unsigned
  compiled dependencies can be blocked again if it is re-enabled.
- **Python stays on 3.12 (Admin, 2026-12-31).** CI tests 3.11 and 3.12 only. On 3.13 three tests in `tests/test_mail.py` fail,
  none of them a known safety gap (`docs/SLICE-14C-DECISIONS.md`).
- **Local runtime:** PostgreSQL 17 runs through `compose.yaml` (R-2), image pinned by digest to the CI reference
  `postgres:17.11@sha256:d74eeac9…` (R-21); `select version()` returned PostgreSQL 17.11 (Debian 17.11-1.pgdg13+2)
  on 2026-10-05 and 2026-10-10; on 2026-12-07 `scripts\start-db.bat` brought the container `qmsos-postgres` to
  healthy on `127.0.0.1:5432`. The Python venv and caches live in the project folder (`docs/LOCAL-RUNTIME.md`).
- Temporary files go to D: (`QMS_TEMP_ROOT=D:\QMS-OS-TEMP`). Browser tests also need `PLAYWRIGHT_BROWSERS_PATH` under it,
  `QMS_E2E_PYTHON` set to the project's Python, and `pnpm run build` first.
- `scripts\run-pg-tests.bat` reads the address of the test database from `.private` itself; Claude Code never reads that file.
- Do not run several copies of the Gmail tests at the same time: Windows runs out of connections (error 10055).
- The test for symbolic links in a vault is skipped on this PC; CI runs it.
- The licence check covers only the packages installed for the platform it runs on, and reads their own statement of the
  licence, not the licence text (R-73).

## Not verified

**Mail and live services**
- **Everything at Google** (slice 14c; R-170, R-171): the sign-in, the form of Google's answers, the certificate on a real
  connection, Thunderbird's upload, and the second Windows login "QMS Test".
- All live integrations (mail, Telegram, model providers and Ollama, Hermes, WeKnora, Hindsight).
- Telegram: no live bot, token, terms review or connection beyond this computer; the fake follows the published method names, not
  a recorded exchange. Nothing starts the adapter outside the tests, and a voice message sent through it is
  confirmed and answered by command line only (R-121).
- The slowest known mail takes about 23 seconds to read; a slower one cannot be ruled out (R-167, R-172).

**Security and data**
- **The triggers do not bind the owner of the database.** They refuse changes to the audit trail (also TRUNCATE) and to evidence,
  document and workflow rows (not TRUNCATE). The owner can switch off or drop a trigger, or drop a table, and the application
  signs in as that owner today (R-52, R-58, R-61, R-184). A SQLite file made before R-184 has no audit triggers: make it anew.
- Evidence store (R-50 to R-54): denied reads are not audited; real content is not recognised; grants have no route for the
  organisation admin; the Windows way of publishing a file is tested locally only; the store folder has no backup.
- Encryption (TLS) to a database on another computer is not configured. A restore of PostgreSQL from a backup was never tried.
- One person with two accounts is not recognised as the same approver (R-57, R-158, R-160).
- Sign-in: not built are approval bound to the exact content beyond the digests checked today, OIDC and a lookup of leaked
  passwords (ADR 0003). The account commands were tested with stubbed input, not in a real terminal.
- The migration guard accepts listed functions and triggers but does not read their bodies (R-52, R-63).
- `classification` of departments, people and projects has no check in the database, and that of projects has no route.
- Super admin skills: that only a person can start them is not established (`knowledge-integrity` was loaded by the Skill tool);
  `disallowed-tools` is not the boundary, and what `allowed-tools` pre-approves was not shown.

**Workflow, agents, language**
- Workflow: calendar, absence and working days are not checked (R-60); the proposal form knows three templates (R-62); who may
  approve is a candidate until R-4.
- No agent can sign in or call the API; an agent has no runtime, tool, mailbox or credential (R-48, R-49).
- No route ingests or indexes a document revision, and search knows no word forms (R-99).
- The fixed rules for numbers, clarification, routing and mail read English only (R-91, R-116, R-144, R-145).

**Screens and tests**
- Browser tests run in Chromium on SQLite only; no other browser, and not against PostgreSQL. The demo was walked through
  locally on 2026-10-22 and, filled by `seed --full`, on 2027-01-01 (`docs/DEMO.md`, section 8); no person has timed the walk. In a browser, approving an obsoletion or a skill version is not tested (R-123).
- There is no screen to administer accounts.
- `e2e/approvals.spec.ts` failed once locally on 2026-12-11 (the digest did not appear within 5 seconds) and was never
  explained. If it comes back, set `QMS_E2E_SERVER_LOG` and read that log first. [History][v]
- `proposals.spec.ts`, run alone, once failed at sign-in in 1 of 15 runs. The cause fixed in pull request #59 fits it; this was
  not proven. [History][v]
- Python 3.11 is tested on SQLite only. CI gives no list of results per test and its logs were not checked for the number of
  commits scanned for secrets. Most hand mutations were run on SQLite only.
- The recovery tests stop the API process, not the computer or PostgreSQL (R-111 B, R-119).
- `qms_os.seed` supports SQLite only, and the API server as a process ran only against the PostgreSQL test database.
- The image digest check has known limits, listed in `scripts/check_image_digests.py`. CI does not lint `scripts/`.

**Models, containers, upstream claims**
- Model providers: Ollama's rule for cloud names, any real endpoint, whether an `org_private` endpoint is private, keys, spending
  limits and speech providers. The gateway is a control inside the application only. A local Ollama daemon contacts `ollama.com` by
  default unless cloud features are disabled (`docs/UPSTREAMS.md`, source read 2026-10-10).
- The benchmark was tested only against a fake server; no cell has been run (`docs/BENCHMARK-PLAN.md`, section 7). Whether a
  model fits the 12 GB graphics card is still to be measured. The 48 GB peak-DRAM threshold stays
  proposed, with the caveat that
  container memory is capped by the Docker allocation (45.82 GB); each run records container and host peak memory.
- Docker Compose: no service other than PostgreSQL has been run. `scripts\reset-db.bat` may also delete the volume with the
  benchmark models (not tested). The Admin's local `.env` may still
  hold `POSTGRES_TAG=17`; Compose ignores it (not read or edited).
- Whether the pinned PostgreSQL digest (`d74eeac9…`) is a multi-arch index or an amd64-only manifest; only amd64
  hosts have used it.
- Claims about other products (`docs/UPSTREAMS.md`, *Claims register*): Ollama beyond the source read at `0d0720e5`, audio in
  `gemma4:12b`, Hermes, Hindsight, WeKnora, Digital-Secretary, Telegram's terms, and the licences of the WeKnora images beyond the
  five read on 2026-12-10.

## Open decisions

**For the live mailbox test**
- **Who owns the mailbox** is open; the name does not go into the repository. The other roles are decided (points 3 and 8 of
  `docs/SLICE-14C-DECISIONS.md`).
- Still owed by the Admin: the app registration and consent, the synthetic test mailbox, the provider's terms, and the
  authorisation of the exact mailbox (R-131); for real use also two real account admins (R-130).

**Before a real local model**
- The main model (Qwen 4 is intended; the comparison waits until Founder-OS testing has stopped) and when a real adapter may be
  registered (R-168).
- R-27 (Ollama's cloud features off) is still a proposal. Widening a provider's rights needs two admins (R-25).
- Only the provider `ollama-local` is allowed, and it must report the model's digest. If the model runs in another program, such as
  Strata, check first that this program can report one (R-168).
- Benchmark thresholds: open items 1, 4 and 12 of `docs/BENCHMARK-PLAN.md`; for speech also item 5 and a named model (R-105, R-106).

**Before WeKnora, Hindsight or Laya**
- WeKnora (R-16 option B, R-113, R-139; ADR 0010 (i)): `v0.9.3` was read on 2027-01-01 (`docs/UPSTREAMS.md`). Its default set still
  holds the AGPL-3.0 parts ParadeDB and EbookLib; its documentation shows ways without them, not tried. The Admin judges the
  licence and approves the exact image downloads. Also open: its sandbox setting and skill installation (C-100), and the
  exit criteria of the trial.
- Hindsight (R-132): `v1.4.1` was read on 2027-01-01. It can run without a language model, but needs image downloads and a small
  embedding model, and no model is loaded before the Admin's word. Laya: only if wanted (R-134 option B).
- The R-16 note prefers the server form of Ollama for a shared deployment; it is not decided.

**Before real people, documents, mails or complaints**
- Named owners for candidate values and approver roles (R-4), and who may close complaints and CAPAs (R-135, R-146).
- The folder for originals with one backup copy on another device (R-182; P1-2, P1-23), and approved data classes (R-24).
- At least two account admins (ADR 0003); no shared or non-local deployment before then. What else a shared deployment needs is in
  the last sections of `docs/MVP1-EXIT.md`.
- Memory: look again at the exclusion rules (they match words and patterns only) and at `MA` as reviewer of shared lessons (R-148).
  The same rules protect the vault (R-149).
- `vault_notes.content` keeps the last full text of a note after the agent may no longer read it. Retention is not decided (D-14).
- `MA` can close a complaint while its reply is still an unapproved draft, and nothing on the complaint shows it (R-151).
- A real role pack needs real procedures and named process owners (R-150).

**To decide later**
- Whether CAPAs and the audit module's `corrective_actions` are joined (R-146), and whether the router is connected to a channel
  (R-145).
- A database login for the application that does not own the tables, and the TRUNCATE trigger for the other protected tables
  (R-184, choices 1 and 2); approval bound to the exact content, a lookup of leaked passwords, and which build of psycopg
  production uses (`docs/UPSTREAMS.md`).
- A live sender for messages (R-136), live Telegram (R-121), an agent runtime (R-137), Microsoft Graph as second mail provider
  (R-157). Each is a later decision.
- The manual restart drill of the computer, if wanted (R-111 B).

**Organisation**
- D-07, D-08, D-13 and D-14 are unresolved. D-12, D-15 and D-16 have a rule (R-178 to R-180) that is not built. Until P1-18
  (R-177) one organisation admin alone can mark a trained auditor, who may then verify complaints
  (`apps/api/qms_os/complaints/service.py:125`). Candidate values D-01, D-02 and D-04 to D-06 need named owners (R-4).
- The organisation policy needs an ID, a version and a date from its owner, then the approval of Top Management (R-9).
- No external decision-routing or classification integration is approved.

**Housekeeping**
- Branch clean-up (proposal, nothing deleted; only on the Admin's word): the list is in the [history][o], *Open decisions*.
- Known mismatches, left as they are: `apps/api/qms_os/knowledge/__init__.py` names two documents that do not exist;
  `docs/SPECIFICATION.md` writes `docs/decisions.md`; its folder layout is partly adopted; the code defaults to SQLite although
  PostgreSQL is the authority; no formatter is enforced; the stage-prompt document in `CLAUDE.md` is held by the Admin;
  `docs/MVP1-EXIT.md` has a dated sentence about its branch.

## Next tasks

No dates or delivery commitments have been made. Each task waits for the Admin's word.

1. **The live mailbox test is the Admin's**, by `docs/LIVE-MAILBOX-TEST.md`. It begins with one message, then 50, then 200.
2. After that test, and before a mailbox with many or real mails: a pace in the Gmail adapter below Google's limit, and a first
   sync that can go on where it stopped (today a mailbox of more than 5,000 messages cannot finish its first sync, R-161).
3. After that test: a small slice for the filter "still to be decided" in the list of proposals (R-172, choice 1).
4. **No model is loaded, downloaded or called before the Admin says that the testing of Founder-OS has stopped.**
   Then the comparison of models, and the slice that connects a local one (R-168).
5. Slice 15 (WeKnora) and slice 16 (Hindsight), each after its conditions under *Open decisions*.
   **Production-1** (ADR 0013 and R-173 to R-182, Accepted): P1-1, the audit trail fixed in the database, is built (R-184).
   P1-2, the backup tried by a restore, would be the next.
6. Screens still missing: registering a complaint without a mail proposal; writing or revising a message draft (R-152; needs
   an R entry of its own); reading a mail; plain accept and discard of a proposal (R-163); paging and search in the lists of records,
   complaints, drafts and scopes (R-122, R-152).
7. The demo (`seed --full`, R-183) has no skill records, role profiles or audit programme; those screens stay empty.
8. Not built for structure and connections: withdrawing a proposal, and reminders by e-mail (R-158, R-160).

## Binding design decisions

- Claude Code is the *interactive, human-operated* Superadmin and developer; normal Admin UI controls organization,
  people, departments, agents, provider policies and workflows. Claude Code is not an unattended Claude subscription
  API.
- Any development-reference repository designated by the Admin (`VREF-00`) is a **read-only development reference
  only** for now. The QMS OS MVP must not clone, bulk-copy, index, synchronize or depend on it at runtime/CI. Record
  its identity, inspected branch and SHA only in the local, git-ignored citation register and cite `VREF-nn` IDs
  here; never copy organisation identity or content into QMS OS; access only through an authorized GitHub read path
  if available. QMS OS builds its *own* governed knowledge infrastructure later.
- Local Windows/Docker/WSL2 first; GitHub code and synthetic CI; optional Vercel synthetic-data Admin UI previews
  only. Hermes agents receive scoped skills/memory and Admin-configured providers; Hindsight, WeKnora and vaults
  never approve controlled QMS state.
- Local material outside the repository: a candidate policy file (never loaded automatically; no ID, version,
  effective date or approval, so operational mode reports `policy_missing`); the `VREF` citation register; local
  backups. None is committed.
- Publication: the public history was rewritten under Admin authorisation (R-11); commits no longer on any branch
  may stay retrievable from GitHub by direct link for a while. Scans of the tracked tree match known terms and
  secret patterns only.
- Local temp and caches: `scripts\env.bat` keeps `.cache\` and `.tmp\` in the repository by default, with the
  `QMS_TEMP_ROOT` override (Admin, 2026-10-06; `docs/LOCAL-RUNTIME.md`); a C: or relative root stops the scripts.
  The in-repo `QMS-OS-TEMP/` folder is git-ignored.
- Session hygiene: never silently overwrite failing tests, conflate fixtures with live integration, or push or open
  a pull request without the Admin authorising the exact target and change.

[h]: history/HANDOFF-until-2027-01.md
[v]: history/HANDOFF-until-2027-01.md#verified-state
[o]: history/HANDOFF-until-2027-01.md#open-decisions

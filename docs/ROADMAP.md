# QMS OS — Roadmap

## Purpose and rules

- Stages mirror section 12 of `docs/SPECIFICATION.md` (MVP-0 to Production-2), which defines their scope and exit
  criteria. Where this file and the specification differ, the specification prevails.
- This file contains **no dates and no delivery commitments**. The order proposed for MVP-0 is a proposal and may
  change.
- Every status below is backed by evidence recorded in `docs/HANDOFF.md`. "Not started" means no work exists on
  `main`; it is not a plan or an estimate.
- Anything not listed here is not approved. Open decisions are tracked in `docs/DECISIONS.md`.

## Current baseline

A synthetic-data backend prototype on `main` at `7107b35` (pull request #64, merged 2026-12-11: MVP-3 slice 6, the Telegram adapter in mode `test` against a local fake Bot API on 127.0.0.1, no token; R-121 Accepted with it; its CI run 48809158135, all eight jobs `pass`; `main` run 48813672456 in progress when read); then `8fbaa57` (pull request #63, merged 2026-12-11: MVP-3 slice 5, reboot recovery with the API server as a separate process on PostgreSQL, the recogniser's outage and the voice status route, and every request's commit before its response; R-119 and R-120 Accepted with it; its CI run 48774578126, all eight jobs `pass`; `main` run 48776236882 `success`); then `93507a0` (pull request #62, merged 2026-12-11: MVP-3 slice 4, read-it and explain as explicit voice commands on the stored answer, `simulated` synthesis; R-118 Accepted with it; its CI run 48751731569, all eight jobs `pass` on attempt 1; `main` run 48754618678 `success`); then `12dc6c7` (pull request #61, merged 2026-12-11: MVP-3 slice 3, voice answers through the guarded chat path and the `simulated` synthesiser; R-117 Accepted with it; its CI run 48718583939, all eight jobs `pass`; `main` run 48720185919 `success`); then `cf1f4ba` (pull request #60, merged 2026-12-11: MVP-3 slice 2, transcript confirmation, correction and provenance; R-116 Accepted with it; its CI run 48698394140, all eight jobs `pass`; `main` run 48699284620 `success`); then `84b44ac` (pull request #59, merged 2026-12-10: MVP-3 slice 1, the voice event contract, voice originals and the `simulated` recogniser, and the browser-test TOTP step-boundary fix; R-115 Accepted with it; its CI run 48582009174, all eight jobs `pass`; `main` run 48589489417 `success`); then `469f7d9` (pull request #58, merged 2026-12-10, documentation only:
MVP-2 declared met, R-103, and the MVP-3 decision pack, ADR 0010 with R-104 to R-114, all Accepted by the Admin with
it; CI run 48538699184 on its head `1d6c2db`, all eight jobs `success` on attempt 2 after a browser-test sign-in flake
on attempt 1, see `docs/HANDOFF.md`); then `a4352e4` (pull request #57, MVP-2 slice 9: the exit evidence
`docs/MVP2-EXIT.md`, R-102, Accepted with it; CI run 48464977316 on its head `455d3b1`, all eight jobs `success`); then `c38e0eb` (pull request #56, documentation only: R-101
Accepted and R-16 option C Accepted, slice 8 deferred; then `80b52f8`, pull request #55, MVP-2 slice 7: the skill registry and role
profiles as governed records, R-101; then `1d09734`, pull request #54, MVP-2 slice 6: the agent-channel contract, chat
simulator and consistency check, R-100; then `4254e29`, pull request #53, MVP-2 slices 4 (rest) and 5: cited answers,
the golden set G1 to G17 and the tuning, R-99; then `d7bba03`, pull request #52, the browser-test server crash fix, R-98;
then `104a25b`, pull request #51, MVP-2 slice 3: ingestion, chunk locators, DOCX evidence and grant-filtered retrieval;
then `c7e8fd7`, pull request #50, MVP-2 slices 1 and 2: controlled
documents; then `d9ab795`, pull request #49, the MVP-2 decision pack, docs only; `264c8c1`, pull request #48, R-82), with the admin web UI (on top of `bfd5c24`, pull request #46, the 2026-12-07 docs re-baseline; `19f58b6`, pull request #47, eslint and
typescript-eslint raised for the `pnpm audit` advisories; and `5e92f12`, pull request #45, MVP-1 slice 11): `705
passed, 2 skipped` on SQLite
(`scripts\run-tests.bat`), `737 passed` on PostgreSQL (`scripts\run-pg-tests.bat full`), 95 component tests and 11
browser tests, local runs on 2026-12-07 at `5e92f12` (Windows, Python 3.12.7, Node 24.13.1, Playwright 1.63.0 with
Chromium); CI on GitHub Actions with eight jobs (`test`, `test-py311`, `lint`, `types`, `postgres`, `secret-scan`,
`frontend`, `e2e`), all eight required on a protected `main` branch (R-13; `frontend` and `e2e` since 2026-10-22,
R-71). CI (read with `gh` on 2026-12-07; job conclusions only): all eight passed on `main` at `19f58b6` (run #98) and
on pull request #46's head (run #99, the same tree as `bfd5c24`); the `main` run of `bfd5c24` (#100) failed job `e2e`
only at first (the test server process ended with a segmentation fault), and its re-run (attempt 2) passed all eight. MVP-0: declared met (R-29). MVP-1:
**declared met (R-82)**, by the Admin on 2026-12-07, on the evidence in `docs/MVP1-EXIT.md`. MVP-2: slices 1 to 7 and
9 merged, slice 8 deferred (R-16 option C); exit evidence in `docs/MVP2-EXIT.md`; **declared met (R-103,
Admin, 2026-12-10; Accepted via pull request #58)**, with slice 8 an open item, not claimed. A local demo guide is
in `docs/DEMO.md`. See *Verified state* and *Not verified* in `docs/HANDOFF.md`.

## MVP-0

Status: **Declared met (R-29)**, by the Admin on 2026-10-13, on the narrow reading of the exit (R-28); evidence and
accepted gaps in *MVP-0 exit evidence* below.

Specification scope: upstream inspection with a licence and version matrix, Git scaffold, container configuration,
synthetic fixtures, a model-provider contract and a local-model benchmark plan. Exit: one safe fixture startup and
no unverified feature claim.

| Item | Status | Evidence or blocker |
|---|---|---|
| Git scaffold, CI and protected `main` | Done | R-12, R-13 |
| Synthetic fixtures | Done | `tests/test_fixture_hygiene.py` |
| Fixture startup as a running server process | Done | `tests/test_startup_smoke.py` (Windows locally; Linux in CI) |
| Upstream, licence and version matrix | Done for the exit (R-28): every feature claim is verified with source and date or labelled "not verified" (`docs/UPSTREAMS.md`, *Claims register*); 9 flagged claims, kept as labelled by the Admin on 2026-10-13 (2 of them, C-129 and C-130, found in the slice 6 review) | `docs/UPSTREAMS.md` on `main` covers the PostgreSQL driver and migrations (R-14), the authentication packages and the vendored password list (R-3), and the CI tools and images (pull request #15); pull request #21 (merged as `fe6eb05`) added the base application stack (25 of 25 licences verified at the tag's commit since 2026-10-09; pluggy then), Ollama `v0.40.0` and `gemma4:12b` (exists, 256K, Apache-2.0 weights; telemetry, per-request `num_ctx` and the Ollama build's audio input not verified then; per-request `num_ctx` and the audio input paths were verified from the source on 2026-10-10, register C-75 and C-92; outbound calls beyond the tag's own code remain not verified), one row per named service (WeKnora, Hermes, Hindsight, edge-tts licences verified; feature claims mostly not verified) and a list of candidates |
| Container or local runtime configuration | Descoped for the MVP-0 exit (R-28); PostgreSQL service done | PostgreSQL service only (R-2; `compose.yaml`); its image pinned by digest, the same reference as CI (R-21; pull request #25, merged as `e4ebfd3`); other services after upstream checks |
| Model-provider contract (interface and a simulated provider only) | Done | pull request #23, merged as `53f6f23`; `main` CI run 37939344103 green (as reported by the Admin): contract, simulated providers, gateway, allow-list, cloud switch, egress log and admin routes; ADR 0005, R-24, R-25 |
| Local-model benchmark plan | Done for the exit (R-28): plan written (`docs/BENCHMARK-PLAN.md`); thresholds proposed (the Admin's open decisions); measurements are not an exit item | slice 4 below |
| Documentation reconciled with the repository | Done | pull request #2 |
| MVP-0 exit ("one safe fixture startup and no unverified feature claim") | Declared met (R-29) | *MVP-0 exit evidence* below; R-28 |

### Proposed MVP-0 order (a proposal, not a commitment)

1. Fixture-startup smoke test: done (`tests/test_startup_smoke.py`).
2. Authentication (R-3, decided 2026-10-06): merged to `main` as `23329f3` (pull request #10, squash). Payload-bound approval and OIDC are later slices.
   - `account_admin` is granted and revoked only with the operator CLI (`grant-account-admin` / `revoke-account-admin`). If no active account admin remains, `grant-account-admin` for a person with an active account is the recovery path (`bootstrap-admin` if nobody has an active account).
   - **Before any shared deployment:** operator audit events record the OS user name and host or a required `--reason`, and disabling the last active account admin is refused (same lock order: all account admins' person rows in id order, then the credential).
   - **Blocker before any real person is onboarded:** the one-time link code slice — done, merged as `eb3c583` (pull request #18). A link needs the link token (approving admin) and a verification code (initiating admin, told to the person in person); invitations need two admins except the flagged single-admin bootstrap invitation (`docs/adr/0003-auth-dev-identity.md`, *One-time links need two parts*). The remaining condition: no account for a real person, and no shared or non-local deployment, until at least two account admins exist.
3. Repository restructure: done (`backend/` moved to `apps/api/`, R-1, pull request #5).
4. PostgreSQL support and migrations (R-14): done (pull request #8); the PostgreSQL suite also runs in CI (job `postgres`, pull request #15).
5. Container or local runtime configuration: PostgreSQL service done (R-2), its image pinned by digest (pull request #25, merged as `e4ebfd3`); other services after their upstream checks.
6. Upstream, licence and version matrix: done for the exit (R-28; `docs/UPSTREAMS.md`, *Claims register*).
7. Model-provider contract with a simulated provider: done (pull request #23, `53f6f23`).
8. Local-model benchmark plan: done for the exit (R-28; `docs/BENCHMARK-PLAN.md`; measurements are not an exit item).
9. CI hardening: lint and format, type checks, secret scan, Python 3.11, PostgreSQL integration job. Secret scan
   (gitleaks) and PostgreSQL job: done, merged as `0f66d47` (pull request #15), both passed in CI on the pull
   request (run 37565023452) and on `main` (run 37566508358); at that time not yet required status checks (only
   `test` was; all six are required since 2026-10-07, R-13). Lint (ruff), type checks (mypy on `qms_os` with a per-module
   baseline) and a Python 3.11 test job (`test-py311`): done, merged as `5b3e181` (pull request #20, CI run
   37648488409, as reported by the Admin); Python 3.11.17 is verified for the SQLite suite only. All six jobs are
   required status checks, with the up-to-date rule on (R-13, Admin, 2026-10-07). No formatter is enforced (Admin
   decision, 2026-10-07).

### Remaining before the MVP-0 exit (as of `7107b35`)

The exit is read as written in the specification (R-28): one safe fixture startup and no unverified feature claim.
No slices remain for the exit: MVP-0 is declared met (R-29). Slice 6 (the review) is done (pull request #35,
merged as `e1b5276`; evidence in *MVP-0 exit evidence* below).
Slices 2, 3, 4, 5 and 6 are done for the exit (slice 2: the labelling pass; 9 flagged claims, kept as labelled by
the Admin on 2026-10-13; slice 4: the plan; measurements are not an exit item, R-28); slice 1 is descoped for the exit
(R-28); slices 1b, 3a, 3b and 4b are not exit items (1b, 3a and 4b are done). Statuses: in progress = some work is
on `main`; not started = none is.

| # | Slice | Status | Depends on |
|---|---|---|---|
| 1 | Container or local runtime configuration (item 5): services beyond PostgreSQL | Descoped for the MVP-0 exit (R-28): services beyond PostgreSQL are configured in the stage that needs them, each after its upstream check; the object store stays tied to MVP-1 (R-15 open). PostgreSQL pin done (pull request #25, merged as `e4ebfd3`; pull request run 38028183377 and `main` run 38033037362, as reported by the Admin): `compose.yaml` uses the same pinned reference as CI, `postgres:17.11@sha256:d74eeac9…`, with no `POSTGRES_TAG` variable (Admin, 2026-10-10); the digest-check baseline is empty. Other services still pending | 3a (done; slice 1 empties its baseline, R-21); 2 — other services wait for their upstream checks (stated above); the object-store product (R-15, Admin decision); scope proposal R-16 |
| 1b | Dedicated benchmark container (`docs/BENCHMARK-PLAN.md`, pre-run checklist): Ollama `v0.40.0` pinned by digest (R-21), outside other stacks, published on `127.0.0.1` only, `OLLAMA_NO_CLOUD=1`, the GPU visible inside the container. Service `ollama-bench` in `compose.yaml`, profile `benchmark`, host port `11435`; a test checks the digest pin, the loopback port, `OLLAMA_NO_CLOUD` and the profile. Built before any benchmark run; not an MVP-0 exit item by itself | Done (merged as `9e57e8b`, pull request #31); container checks and a smoke test run by the Admin 2026-10-12 | 1 (container configuration); R-21; the plan's open item 9 (R-27 a proposal) |
| 2 | Upstream, licence and version matrix (item 6) | Done for the exit (R-28); 9 flagged claims, kept as labelled by the Admin on 2026-10-13 (every feature claim in the documents is verified, with source and date, or labelled "not verified"; `docs/UPSTREAMS.md`, *Claims register*). Earlier work (`docs/UPSTREAMS.md`, merged in pull request #21: Tier A 25 of 25 since 2026-10-09, Tier B mostly verified from primary sources, WeKnora's third-party notices read; Ollama `v0.40.0` network contact, per-request `num_ctx` and audio input read from the source at the tag commit on 2026-10-10; not all rows) | — (R-28: Tier C feature claims are labelled "not verified", not researched; the Ollama items left open, outbound calls in dependencies and at runtime and running audio on `gemma4:12b`, are slice 4 measurements, not exit items) |
| 3 | Model-provider contract with a simulated provider (item 7): a `data_egress` class per provider (`local`, `org_private`, `third_party_cloud`); an admin-controlled allow-list; Ollama `:cloud` tags rejected unless an admin enables them; every call logs provider, model and egress class, with no prompt or response content (R-17 to R-20) | Done (pull request #23, merged as `53f6f23`; `main` CI run 37939344103 green, as reported by the Admin; ADR 0005) | — |
| 3a | CI image-digest check, baseline style: fails on any new image reference without `@sha256:`; current violations listed in a baseline file, to be fixed in slice 1 (R-21). Runs before slice 1. Not an MVP-0 exit item by itself | Done (pull request #24, merged as `a7b90da`; pull request run 38024123786 and `main` run 38024289981, as reported by the Admin): `scripts/check_image_digests.py` as a step in the `lint` job, baseline `scripts/image-digest-baseline.txt` (one entry, `compose.yaml`, removed by slice 1) | — |
| 3b | WeKnora spike (R-22): separate branch, 3 to 5 working days, exit criteria written before it starts; real documents stay on the Admin's machine, untracked, and only aggregate results go into the repository (R-23). Not an MVP-0 exit item; R-15 and R-16 stay open until it ends | Not started | 2 (WeKnora entry in `docs/UPSTREAMS.md`) |
| 4 | Local-model benchmark plan (item 8), including audio work. Runtime-neutral (R-26): it covers the specification's Ollama benchmark plan scope (`docs/SPECIFICATION.md` §7 and §12, lines 103 and 158), with Ollama and `gemma4:12b` as the first case; other runtimes and models are added as provider entries. In MVP-0 only the plan, with pass criteria for word error rate, latency and memory on English with different accents (including Indian and American), with shop-floor noise and QMS vocabulary; measurements later. Recordings stay on the Admin's machine, untracked (R-23). Plan: `docs/BENCHMARK-PLAN.md` | Done for the exit (R-28): plan written and merged; thresholds are the Admin's open decisions (items 1, 4, 12); measurements are not an exit item | 3 and 2 — **inferred, not stated in the specification**: the plan measures models through the provider contract, and the local models need licence entries for code and weights. Ollama `v0.40.0`, the `gemma4:12b` manifest digests, its Apache-2.0 weights licence and 256K published context are recorded in `docs/UPSTREAMS.md` (Tier B, pull request #21); fit on the 12 GB VRAM host is a measurement for this slice |
| 4b | Benchmark harness and `test`-mode adapter (`docs/BENCHMARK-PLAN.md`, section 7): B4 and B5 at 4K and 8K context through the provider gateway; loopback endpoints only; model digest checked against the endpoint (R-21); raw records untracked (R-23). Not an MVP-0 exit item by itself | Done (merged as `d7f1127`, pull request #33); no live run recorded | 1b; 4 (the plan); ADR 0005; R-25 (registry refuses `live`, unchanged) |
| 5 | CI hardening, the rest (item 9): lint and format, type checks, Python 3.11; whether `postgres` and `secret-scan` become required checks | Done (pull requests #15 and #20; all six jobs required, R-13). Python 3.11.17 verified for the SQLite suite only | — |
| 6 | "No unverified feature claim" review of the documentation (the exit criterion) | Done (pull request #35, merged as `e1b5276`): evidence in *MVP-0 exit evidence* below; MVP-0 declared met by the Admin (R-29) | 2 (done for the exit; slice 1 descoped and slices 3 to 5 done for the exit, R-28; not 1b, 3a, 3b or 4b) |

Not MVP-0 exit items, but recorded blockers for later steps: **before the first live model adapter**, two-admin
approval of widening provider changes (adding a cloud entry, turning the cloud switch on, raising a ceiling) — until
then the provider registry refuses any `live` adapter (R-25), and a live adapter must also require `model_digest`
(R-21) and classify Ollama by endpoint host, not only by model name (ADR 0005); before the first live Ollama adapter, cloud features off (`OLLAMA_NO_CLOUD=1` or `disable_ollama_cloud`; R-27, proposal); before any shared deployment, operator identity (OS user name and host, or `--reason`) in operator audit events and refusing to disable the last active account admin (not started); before any real person is onboarded, at least two account admins (an operational condition); payload-bound approval (later slice, not started).

## MVP-0 exit evidence

The exit criteria are quoted from `docs/SPECIFICATION.md`, section 12, line 158: "Exit: one safe fixture startup and
no unverified feature claim." The exit is read as written (R-28). This section gives the evidence; the Admin
declared the exit met on 2026-10-13, accepting the gaps listed below (R-29). CI evidence for `fa5c5f2` comes from the
Admin's screenshots of the run page on 2026-10-13; Claude Code did not read it from GitHub, and the job logs were not
read.

| Criterion (line 158) | Evidence | Gaps |
|---|---|---|
| "one safe fixture startup" | `apps/api/tests/test_startup_smoke.py` (`test_server_process_starts_in_demo_mode_and_reports_health`): seeds a temporary SQLite database with the synthetic fixture (`python -m qms_os.seed`), starts the real server as a separate process (`python -m uvicorn qms_os.main:create_app --factory`) in `demo` mode on `127.0.0.1` with the organisation policy file removed from its environment, and checks `/api/health` without a proxy. Locally on 2026-10-13 at `fa5c5f2` (Windows, Python 3.12.7): it passed alone and in `scripts\run-tests.bat` (`324 passed, 1 skipped`; the skip is the PostgreSQL module, which needs a test-database URL). CI on `main` at `fa5c5f239f2d390e672d819e125996117b2f5c28`: run 38412392880 (shown as #72), conclusion Success, total 1m 17s; jobs `test` (41s), `test-py311` (48s), `lint` (15s), `types` (32s), `postgres` (1m 13s), `secret-scan` (7s), all passed (Admin's screenshots, 2026-10-13). The SQLite suite, which includes this test, runs in jobs `test` and `test-py311` | The CI evidence is a screenshot, not read from GitHub by Claude Code (accepted by the Admin, 2026-10-13); the job logs, and so the per-test results in CI, were not read. "Safe" is shown by the test's design (synthetic fixture, `demo` mode, loopback only, no policy file, no secrets), not by a separate review. The startup is on SQLite only; the API server process has not been run against PostgreSQL (`docs/HANDOFF.md`, *Not verified*) |
| "no unverified feature claim" | R-28 (`docs/DECISIONS.md`): a claim counts as handled when it is verified, with its source and date, or labelled "not verified". `docs/UPSTREAMS.md`, *Claims register*: 130 claims, 67 verified with source and date, 54 not verified (labelled in place where a stage needs them) and 9 flagged, kept as labelled by the Admin on 2026-10-13 (not verified, no stage needs them; C-129 and C-130 were found by the completeness search of the slice 6 review, whose method is in the register's header) | The completeness search is a keyword search reviewed by hand: a claim worded without any of its names or claim words would not be found. 54 claims stay not verified by design (R-28); several are needed by later stages (MVP-1 and later, slice 4 runs) |

**Post-merge check** (after the slice 6 review merged; from the Admin's screenshot of the run page, not read from
GitHub by Claude Code; job logs not read): CI run 38434451817 on `main` at `e1b5276d1c114b50fba51e05f937d535a4707d01`,
conclusion Success, total 1m 37s; jobs `test` (50s), `test-py311` (55s), `lint` (13s), `types` (35s), `postgres`
(1m 33s), `secret-scan` (5s), all passed.

## Later stages (specification scope; MVP-3 and later not started)

| Stage | Specification scope (summary) | Specification exit criteria | Known dependencies |
|---|---|---|---|
| MVP-1 (all slices on `main`; exit evidence in `docs/MVP1-EXIT.md`, not declared met) | Authentication (API, pull requests #10 and #18; sign-in UI in #42) and organisation Admin UI (departments, people, role and grant preview, selective agent enablement); PostgreSQL and object store; auditable, versioned workflow and template engine with human approvals; admin workflow proposal form using local model or rules | No self-approval; a proposed audit workflow fails completeness until the missing control is fixed | R-2, R-3; R-15 (with R-34); R-30 to R-64 (*MVP-1 plan* below) |
| MVP-2 (slices 1 to 7 and 9 on `main`, slice 8 deferred under R-16; exit evidence in `docs/MVP2-EXIT.md`; declared met, R-103, Accepted via pull request #58) | Evidence ingestion with citations for mixed document fixtures; QMS evidence; initial skills and agent profiles; messaging text simulator | Exact cited answer; approved-revision filter; cross-role denial | approved data classes; slice 8 (R-16 option B) |
| MVP-3 (approved: ADR 0010, R-104 to R-114, Accepted via pull request #58; slice 1 merged via pull request #59; slice 2 merged via pull request #60; slice 3 merged via pull request #61; slice 4 merged via pull request #62; slice 5 merged via pull request #63; slice 6 merged via pull request #64; slice 7 in progress on a branch) | Voice messaging; local speech recognition and synthesis; full written answer plus a separately composed brief spoken explanation; human correction and provenance | Spoken and typed numerical consistency; read-it mode; reboot recovery | provider approvals |
| MVP-4 | Read-only fixture mail, then one authorised live provider; isolated agent-memory banks and knowledge sync; corrective-action and customer-complaint flow end to end; limited role pack | Duplicate mail or update replay is safe; cross-bank memory access denied; external messages stay drafts until human review | provider approvals; scope statement below |
| Production-1 | Full model registry with privacy and cost controls; approved role skill packs; organisation-wide RACI and ISO edition mapping; audit and management review; calendar and delegation; workflow simulation; security reviews and DLP policy | not stated separately; see the release blockers in specification section 12 | R-9 approved policy; D-07, D-08, D-12, D-13, D-15, D-16 |
| Production-2 | Independent penetration, privacy and backup-restore drill; monitoring and alerting; retention and legal hold; RPO and RTO; performance benchmark; durable upgrades and migrations; staged rollout; optional components only after an explicit go/no-go and a separate threat model | not stated separately; see the release blockers in specification section 12 | D-14 |

## MVP-1 plan (bundled pull requests, R-37)

Scope and exit as in `docs/SPECIFICATION.md` line 160: "Auth and org Admin UI (departments, humans, role/grant
preview, selective agents), Postgres+object store, auditable versioned workflow/template engine with human approvals
and admin workflow proposal form using local model or rules. Exit: no self-approval; proposed audit workflow fails
completeness until missing control fixed." Decisions for MVP-1: R-30 to R-64 (`docs/DECISIONS.md`); the bundle
plan is R-37 as amended by R-55. One commit per
slice in a bundle; each slice's tests pass at its own commit. No dates. Status: pull request 1 (slice 1) merged as
`ded0fe8` (pull request #37); pull request 2 (the `/api/v1` move, slices 2 and 3, the first three skills) merged as
`6aa5246` (pull request #38); pull request 3 (slices 4 and 5, the `knowledge-integrity` skill) merged as `caabb11`
(pull request #39); pull request 4 (slices 6 to 9, the `inspect-workflow-completeness` skill; R-55) merged as
`6c74d60` (pull request #40); pull request 5 (slice 10a: ADR 0007, the session CSRF token and headers, the
`apps/admin-web` scaffold and the `frontend` CI job; R-65 to R-73) merged as `efaeec1` (pull request #41); pull
request 6 (slice 10b: sign-in, step-up, sign-out, the test-only bootstrap and the `e2e` CI job) merged as `8b0c0ef`
(pull request #42); pull request 7 (slices 10c and 10d, the draft ADR 0008) merged as `42859be` (pull request #43);
pull request 8 (grant-governed workflow reads, ADR 0008 accepted, slice steps 10e and 10f and the review changes:
governed change routes, guideline classification, the Guidelines screen) merged as `f4a10a7` (pull request #44);
slice 11 (exit evidence: `docs/MVP1-EXIT.md` and `docs/DEMO.md`, then the Admin's review decisions of 2026-10-22:
the demo-only account command (R-81), the claims register scanning both documents, R-71 recorded, and a local
demo-mode browser walk-through in `apps/admin-web/e2e-demo`, not in CI) merged as `5e92f12` (pull request #45).
Status: **declared met (R-82)**, by the Admin on 2026-12-07, with the accepted limits and the decisions still owed
before MVP-2 listed in R-82.

| Pull request | Slice | Goal | Exit criterion (testable) |
|---|---|---|---|
| 1 (foundation) | 1 | The API server process against PostgreSQL, plus baseline housekeeping | The real server starts as a process against a migrated PostgreSQL test database in `demo` mode on `127.0.0.1` and `/api/health` answers, locally (`scripts\run-pg-tests.bat`) and in CI job `postgres`; skipped when no test-database URL is set |
| 2 | 2 | Org directory administration API: create and update departments and people, deactivate instead of delete (D-14), every change audited; org-admin permission (R-30); API prefix `/api/v1` (R-35) | An org admin creates and changes records; other roles get 403; every change writes an `audit_events` row; nothing is deleted; a new person has zero agents |
| 2 | 3 | Roles, grants and an effective-access preview: role + project + resource classification, mailbox scope and delegation declared but empty (R-31), enforced on the server | The preview matches enforcement for the fixture people; a denied read returns 403 or 404 and leaks nothing |
| 3 | 4 | Selective agent enablement: an agent profile record, zero by default, explicit enrolment with scope (no agent runtime) | No agent exists without explicit enrolment by an org admin; enrolment is audited; the preview shows the agent's scope |
| 3 | 5 | Original-evidence store: adapter interface and an interim local content-addressed store for synthetic fixtures only (R-34) | Store, read back and verify the SHA-256; no overwrite or delete; access goes through grants |
| 4 | 6 | Workflow guideline and versioned template, with baseline approval bound to the version's digest (R-32) | Self-approval is refused (author = approver is refused and audited); a baselined version cannot be edited, only superseded; a changed version needs a new approval |
| 4 | 7 | Completeness validator (the checks in `docs/SPECIFICATION.md` line 57; those in MVP-1 are R-60) | A proposed audit workflow with a missing control fails completeness and passes once the control is added (the exit criterion) |
| 4 | 8 | Case instances pinned to a template version; migration explicit and owner-approved | A running case keeps its version when the template changes; migration needs owner approval and keeps the trace |
| 4 | 9 | Admin workflow proposal form, rules only (R-33) | Fixture requests produce structured proposals and questions for missing criteria; nothing is baselined without slice 6's approval |
| 5 and 6 | 10 | Admin web UI (after the frontend ADR, R-36): departments, people, role and grant preview, agent enablement, proposal form, validator results, baseline approval | Each screen performs its flow against the synthetic fixture; end-to-end tests pass |
| last | 11 | MVP-1 exit evidence and review (documentation) | An evidence row for each exit criterion; the Admin decides. Evidence: `docs/MVP1-EXIT.md` (merged as `5e92f12`, pull request #45); MVP-1 declared met by the Admin (R-82) |

Slice notes (decisions recorded with their slice, not as R-rows):

- Slice 2 (D4): a person cannot be deactivated while their login account is active (an account admin disables it
  first); a department cannot be deactivated while it has active people or any project; reactivation is allowed
  and audited. An org admin cannot change their own person record (self-change would grant oneself access).
- Slice 2 (D14): no fixture person holds the org admin permission; tests and demos grant it with the operator CLI
  (R-39), as for the first account admin.
- Slice 3 (D7): resource classification uses R-24's candidate values `public < internal < confidential`
  (`providers.contract.DataClass`); departments, people and projects default to `internal`. Projects have no
  classification route yet (set in the database only); the three added classification columns rely on service-layer
  validation (CHECK constraints only on the new grant tables).
- Slice 3 (D8): org admins add and revoke role grants and project memberships through `/api/v1/org/`, audited. The
  synthetic fixtures give every QMS role `internal` read on departments, people and projects (the visibility the
  fixture people had before grants). An org admin cannot change the grants of their own QMS role or add themselves
  to a project (no self-widening of access).
- Slice 3 (D11): the effective-access preview covers people in pull request 2; agents join it in pull request 3
  with slice 4 (`/api/v1/org/access-preview/agents/{agent_id}`; R-48).
- Slice 4 (R-48, R-49): agents are rows of `agent_profiles`, enrolled and revoked by an org admin under
  `/api/v1/org/agents`; zero by default, at most one active agent per person, a required classification ceiling,
  and reads capped at what the person reads. Refusals (oneself, an inactive person, a second agent) are audited.
  Revocation is final. No runtime, tool, Telegram, mailbox or credential; agent principals get 403 on every org
  route. `review-org` and `access-segregation` report agents.
- Slice 5 (R-50 to R-54): the interim evidence store (`qms_os/evidence`, integration mode `test`) keeps synthetic
  fixtures under their SHA-256 in the folder named by `QMS_EVIDENCE_DIR` (outside Git, with a marker file); objects
  are stored only by `python -m qms_os.evidence put ... --synthetic`, read through `/api/v1/evidence/{sha256}`
  under `evidence_grants`, re-hashed before every read, and never overwritten or deleted (database triggers refuse
  UPDATE and DELETE; TRUNCATE or DROP by a database owner is not prevented). The `knowledge-integrity` skill checks
  the store. The product for real evidence is still to be chosen (R-15, R-34).
- Slices 6 to 9 (R-55 to R-64; `docs/adr/0006-workflow-engine.md`): guideline, template and versions with the graph
  as canonical JSON; submission sets the digest; a qualified owner (`MA` or the guideline's department head) who
  did not contribute approves the exact digest with a step-up; baselined versions are frozen (service and
  database triggers) and only superseded. The completeness validator (R-60) gates submission and approval. Cases pin
  a baselined version; migration needs a different qualified owner and keeps the trace (R-61). The rules-only
  proposal form turns a request into a graph with questions and can only make a draft (R-62). Workflow reads are
  not grant-governed in MVP-1 (R-64). `tests/test_mvp1_exit.py` demonstrates both exit criteria across the slices.
- Skills (D13): the claims-register generator is `apps/api/qms_superadmin/claims_register.py`; the
  `housekeeping-check` skill runs its read-only check. Replacing the register in `docs/UPSTREAMS.md` is a
  development step in a reviewed pull request (`python -m qms_superadmin claims-register --print`), never a skill.
  Skill scripts: `scripts\run-superadmin.bat` with `housekeeping`, `review-org`, `access-segregation`,
  `knowledge-integrity` or `inspect-workflow-completeness` (R-46).

### Slice 10 steps (scope decided by the Admin, 2026-10-21)

Slice 10 (the admin web UI; `docs/adr/0007-admin-web-frontend.md`, R-65 to R-73) is built in steps, one commit or a
few per step, each with its tests passing at its own commit. The server decides every action (R-68); each screen
only calls existing `/api/v1` routes unless a step says otherwise.

| Step | Scope | Exit criterion (testable) |
|---|---|---|
| 10a (done) | ADR 0007; session CSRF token derived from the session and returned by `GET /api/v1/auth/session`, UI hints, browser security headers (10a-1); `apps/admin-web` scaffold, `frontend` CI job, licence and bundle checks (10a-2) | Merged as `efaeec1` (pull request #41); CI run #87 green on `main` |
| 10b (done) | Sign-in: email, password and TOTP code (`POST /api/v1/auth/login`; R-3, R-67). Session restore on page load with `GET /api/v1/auth/session` (the CSRF token kept in memory only, never in web storage). Step-up dialog: a 401 `step_up_required` opens a TOTP dialog (`POST /api/v1/auth/step-up`) and the original request is retried once; nothing is cached (no code, no "remember"). Sign-out (`POST /api/v1/auth/logout`), which forgets the in-memory token. Generic error display (R-72): status and the server's `detail` only; 403 and 404 shown alike. A browser end-to-end test of sign-in, session restore, step-up and sign-out, signing in through a **test-only bootstrap** route that creates a synthetic account with a known authenticator secret; the route is registered only in `test` mode; tests show it is absent (404) in `demo` and `operational` mode, and a mutation demonstration removes the mode guard and shows those tests fail. The browser end-to-end CI job (R-71) | The browser test signs in, reloads and stays signed in, passes a step-up and retries once, signs out; no web storage is written; the bootstrap is absent outside `test` mode and the mutation is caught; component tests cover the retry-once and no-cache rules; all existing suites pass. Merged as `8b0c0ef` (pull request #42); CI run #89 green on `main` |
| 10c (done) | Departments and people screens: list, create, update, deactivate and reactivate (`/api/v1/org/departments`, `/api/v1/org/people`; slice 2 rules D4, D14), with the step-up on every `/api/v1/org/` route (R-41). Direct-API refusal tests for every action the screens offer, without the UI (R-68): a signed-in non-org-admin gets 403; no fresh step-up gets 401 `step_up_required`; a missing or wrong `X-QMS-CSRF` is refused; an org admin changing their own person record is refused; deactivation that slice 2 forbids is refused; a hidden record gives 404 (R-44) | Each screen performs its flow against the synthetic fixture in the browser test; each refusal is proven by a direct API test; all existing suites pass. Tests: `apps/admin-web/src/org.test.tsx`, `apps/admin-web/e2e/org.spec.ts`, `apps/api/tests/test_org_ui_refusals.py`. Merged as `42859be` (pull request #43); CI run #91 green on `main` |
| 10d (done) | Role grants (list, add, revoke), project membership (add, remove) on a new org-level project list `GET /api/v1/org/projects` (org admin with a fresh step-up, R-41), the effective-access preview for a person and for an agent, agent profiles (list, enrol, view, revoke); slice 3 and 4 rules (R-31, R-48, R-49, D11). The agent preview loads the agent's and its person's previews together and shows, per kind, that the agent reads nothing its person cannot | Each screen group performs its main path and one refusal in the browser test; every action's refusals (no permission, stale step-up, no session, CSRF, own role or self) are proven by direct API tests; the new route is in the org route set and its guard mutation is caught; all existing suites pass. Tests: `apps/admin-web/src/access.test.tsx`, `apps/admin-web/e2e/access.spec.ts`, `apps/api/tests/test_org_ui_refusals.py`. Merged as `42859be` (pull request #43); CI run #91 green on `main` |
| Workflow reads (done) | ADR 0008 accepted (R-74 to R-78): `workflow_grants` and a guideline `classification`, default deny with 404 on every workflow read route, author, contributor and approver exceptions, the two governed list routes, fixture grants, the `workflow` kind in the access preview; the workflow grants screen | Every read route refuses a caller without a grant (404) and the list routes leave records out; the exceptions do not extend; agents refused; the exit test passes with the fixture grants and its case read is 404 without them; mutations caught. Tests: `apps/api/tests/test_workflow_reads.py`, the migration test in `apps/api/tests/test_postgres.py`, `apps/api/tests/test_org_ui_refusals.py` (workflow grants), `apps/admin-web/src/workflowGrants.test.tsx`, `apps/admin-web/e2e/workflowGrants.spec.ts`. Merged as `f4a10a7` (pull request #44); CI run #93 green on `main` |
| 10e (done) | Proposal form and validator results: request, questions, answers, draft, validator errors with their codes; submit refused while errors remain | Browser test of the whole flow on the production build, same origin. Tests: `apps/admin-web/src/proposals.test.tsx`, `apps/admin-web/e2e/proposals.spec.ts`. Merged as `f4a10a7` (pull request #44); CI run #93 green on `main` |
| 10f (done) | Approval inbox (proposed versions through the governed list), version view with the full digest, the diff against the current baseline and the validator result; approve with the shown digest and an effective date, with step-up; reject | Browser test: self-approval refused; a different qualified approver baselines the shown digest; an edit after baselining refused; a version changed meanwhile gives 409 (R-59). Tests: `apps/admin-web/src/approvals.test.tsx`, `apps/admin-web/e2e/approvals.spec.ts`, `apps/api/tests/test_test_bootstrap.py`. Merged as `f4a10a7` (pull request #44); CI run #93 green on `main` |
| Review changes (done, commit F) | The Admin's review of ADR 0008 (2026-10-21): every workflow change route reads its target first (R-79); own versions readable while draft or proposed (R-76 widened); an org route and control to set a guideline's classification (R-80); a Guidelines screen to create guidelines and templates; a browser test that waits out the step-up window before approving | Every change route is 404 for a caller who cannot read its target, exactly as for a missing record, with nothing changed; no change response holds an unreadable record; mutations on the edit and approve routes caught; classification refusals for each case, a raised classification denies reads (404) and shows on the preview, no digest changes; one step-up dialog and one retry with the digest shown. Tests: `apps/api/tests/test_workflow_changes.py`, `apps/api/tests/test_org_ui_refusals.py` (classification), `apps/admin-web/src/guidelines.test.tsx`, `apps/admin-web/src/workflowGrants.test.tsx`, `apps/admin-web/e2e/approvalsStepUp.spec.ts`, `apps/admin-web/e2e/workflowGrants.spec.ts`. Merged as `f4a10a7` (pull request #44); CI run #93 green on `main` |

### Super admin skills and documentation (approved (Admin, 2026-10-14))

Super admin operations are Claude Code project skills under `.claude/skills/`, run by a human with the Admin's own
login; they read and propose, they never approve or publish (R-38; `docs/SPECIFICATION.md` line 152), and approvals
stay in the application. Each skill ships in the pull request whose feature it operates, with its documentation.
The three of pull request 2 exist (`housekeeping-check`, `review-org`, `access-segregation`), and pull request 3
adds `knowledge-integrity` and extends `access-segregation` with agents; pull request 4 adds
`inspect-workflow-completeness`. A skill's
`allowed-tools` is not relied on as a restriction (public documentation describes it as pre-approval only; the
installed Claude Code schema wording is ambiguous); each skill sets `disallowed-tools` (Write, Edit, NotebookEdit),
and the boundary is the read-only scripts (R-46), the `SKILL.md` rules and the Claude Code
permission settings (R-38 note). Activities are taken from `docs/SPECIFICATION.md` journeys 1 and 2 (lines 176 and
177) and the decision rows named; skill names follow the specification's list (line 152) where one fits.

| Activity (source) | Skill | Ships in | Documentation |
|---|---|---|---|
| Report what needs doing (stale baselines and "as of" text, register line references, docs to update) and name the skill to use; deterministic read-only script (R-38) | `housekeeping-check` | pull request 2 | `docs/superadmin/housekeeping-check.md` |
| Review departments and people after the Admin adds them; confirm no agent is assigned by default (journey 1; R-30) | `review-org` | pull request 2 | `docs/superadmin/review-org.md` |
| Review effective grants: what each person and agent can and cannot read; a non-assigned user has no agent access (journey 1; R-31; `docs/SPECIFICATION.md` line 53) | `access-segregation` | pull request 2, extended in pull request 3 (agent enrolment) | `docs/superadmin/access-segregation.md` |
| Check that the interim evidence store holds synthetic fixtures only and that stored originals match their hashes (R-34) | `knowledge-integrity` | pull request 3 | `docs/superadmin/knowledge-integrity.md` |
| Inspect a proposed audit workflow for missing criteria, an eligible independent auditor and completeness before baselining; check that a baselined version's digest matches its approval (journey 2; R-32) | `inspect-workflow-completeness` | pull request 4 (with the proposal form, R-55) | `docs/superadmin/inspect-workflow-completeness.md` |
| Review a finding's proposed change to a future workflow, which is never auto-published (journey 2) | `inspect-workflow-completeness` | pull request 4 (with case pinning, R-55) | same file |

Not in MVP-1 (no MVP-1 slice operates them), listed as suggestions only: a read-only review of account administration
(R-3: operator CLI, two-admin invitations and resets); `model-provider-review` for provider entries and the cloud
switch (R-25, R-26; the MVP-1 proposal form is rules-only, R-33); journey 1's Telegram ID and mail and vault grants
(MVP-2 and later; mailbox scope is empty in MVP-1, R-31); `security-review` of CI checks and image pins (R-13, R-21).

## MVP-2 plan (proposal; ADR 0009, R-83 to R-95)

Status: **approved** (ADR 0009 and R-83 to R-95 accepted by the Admin on 2026-12-08, pull request #49). Slices 1
and 2 are merged (pull request #50); slice 3, with the retrieval parts of slice 4, is merged (pull request #51). The
rest of slice 4 and slice 5 (the extractive cited-answer service, which the Admin asked for in the slice 4 task on
2026-12-09) are merged (pull request #53, `4254e29`; R-99 accepted with it). Slice 6 is merged (pull request #54,
`1d09734`; R-100 accepted with it). Slice 7 is merged (pull request #55, `80b52f8`; R-101 accepted with it, Admin,
2026-12-10). Slice 8 (the WeKnora spike) is deferred: the Admin chose R-16 option C on 2026-12-10 (slice 9 next; slice 8 later as
option B, WeKnora's default services without the UI, re-pinned to the release current then; images in
`docs/UPSTREAMS.md`, *WeKnora spike images*; R-16 option C Accepted, Admin, 2026-12-10, via pull request #56, merged
as `c38e0eb`); slice 9's evidence is merged (`docs/MVP2-EXIT.md`, pull request #57, `a4352e4`, CI run 48464977316 all eight jobs green; R-102 Accepted with it, Admin, 2026-12-10). The Admin declared the exit met in R-103 (2026-12-10; Accepted via pull request #58, merged as `469f7d9`), with slice 8 listed as an open item and not claimed. Scope and exit as in `docs/SPECIFICATION.md` line 162: "WeKnora
ingestion + citations for mixed document fixtures, QMS evidence, initial skills/quality+project Hermes profiles and
Telegram text simulator. Exit: exact cited answer, approved revision filter, cross-role denial." The design is
`docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md` (Proposed). Every slice uses synthetic fixtures
(`fixture-org.example`) only, in mode `test` or `simulated`. Each slice's tests pass at its own commit, and migrations
are additive only (R-14, R-63). No dates. The bundling of slices into pull requests is decided when the plan is
approved, as R-37 did for MVP-1. "Golden questions" are G1 to G17 in ADR 0009, section (h).

| Slice | Goal (ADR section; decisions) | Exit criterion (testable) |
|---|---|---|
| 1 | Documents, revisions and document grants: tables, classification, fixture corpus FXD-01 to FXD-07, grant-governed reads with 404 for denied single reads ((b), (g); R-85, R-93) | Fixture documents and revisions load; each fixture role reads exactly the documents at or below its ceiling; a denied single read is 404 and list reads leave it out; triggers refuse UPDATE and DELETE on approvals and on approved revisions' content columns. **Done** on `feat/mvp2-documents` with slice 2 (migration `b7d41e9a2c63`; `apps/api/tests/test_documents.py`; the DOCX originals of FXD-02 and FXD-06 are referenced by SHA-256 only until slice 3 adds DOCX to the evidence store) |
| 2 | Digest-bound revision approval, supersession and obsoletion ((b); R-86) | The author's approval is refused (403, audited `self`); a changed revision is refused (`digest_mismatch`); a qualified non-contributor with step-up approves the exact digest; approving rev B marks rev A `superseded`; an obsoletion proposed by the process owner is refused when the proposer approves it (`self`) and takes effect only on a different qualified person's digest-bound approval. **Done** on `feat/mvp2-documents`: `apps/api/tests/test_documents.py` (self-approval, stale and changed digest, atomic supersession, obsoletion by a different approver) and the migration up/refused-down test in `apps/api/tests/test_postgres.py` |
| 3 | Ingestion and chunk locators from the evidence store ((c); R-88, R-94) | Ingesting the same original twice gives identical chunks; every chunk's text equals the revision text at its span and its SHA-256 matches; no chunk crosses a heading; plain text, Markdown and DOCX (text only; FXD-02 and FXD-06) accepted, other MIME types refused; a DOCX tracked deletion never appears in the revision text; a DOCX with a `<!DOCTYPE` or a macro-enabled package is refused before parsing. **Done** on `feat/mvp2-retrieval` (migration `c4e8a1f05b27`; `qms_os/retrieval/`; `apps/api/tests/test_retrieval.py`): DOCX in the evidence store with the R-94 refusals (DOCTYPE or ENTITY, macros, password, size), FXD-02 and FXD-06 originals stored; plain text, Markdown and DOCX parsers; chunks at the provisional 1,200 characters with locators; MD document read (R-96). The revision text's SHA-256 is on a new `document_ingestions` row, not on `document_revisions` (approved revisions are frozen, R-85) |
| 4 | `RetrievalAdapter`, the `pg-fts` and `reference` adapters, the approved revision filter and historical search ((a), (b); R-83, R-87) | Golden questions G2, G3, G6, G7, G8 and G14 retrieve only the expected revisions on both adapters; a property test over random clock dates never finds two in-effect revisions of one document; an adapter double returning a disallowed chunk is dropped and audited `retrieval.adapter_violation`; the provisional threshold and 1,200-character chunk size are tuned against the golden questions and the tuned values recorded in R-88 and R-89. **Partly done** on `feat/mvp2-retrieval` (brought forward by the Admin): the `RetrievalAdapter` interface, `pg-fts` (mode `test`, PostgreSQL) and `reference` (in-process, SQLite suite) adapters, `allowed_revision_ids` computed before ranking, the approved revision filter, explicit and labelled historical search, the random-date property test, and the drop and `retrieval.adapter_violation` audit of a disallowed hit. **Rest done** (pull request #53, merged as `4254e29`): every golden question G1 to G17 in question form on both adapters (`apps/api/tests/test_answers.py`; the answer service sends the question's content terms joined by `or`, which `websearch_to_tsquery` and now the `reference` adapter read as alternatives), and the tuning: threshold 2 terms and 1/3 of the content terms (the provisional 50 % fails G3 and G17), chunk size kept at 1,200 (every size from 120 up passes; the longest fixture chunk is 131 characters), with both grids asserted by tests and recorded in R-99 (Accepted by the Admin, 2026-12-09, via pull request #53) |
| 5 | Extractive cited-answer service and the no-authorised-source reply ((d); R-89) | G1, G4, G5, G9, G10, G16 and G17 give a byte-equal written citation and a matching quote, span and hash; G11, G12, G13 and G15 give the exact no-authorised-source reply, byte-equal to each other; no model provider is called. **Done** (pull request #53, merged as `4254e29`; brought forward into the slice 4 task by the Admin, 2026-12-09): `qms_os/answers/` (`extractive/1`, integration mode `test`), every citation re-checked before it is returned (not a draft, in effect or historical as asked, within the asker's ceiling, chunk span and SHA-256 unchanged, and the original's text at the span when the evidence store is configured; failures audited `answer.citation_blocked`), the byte-identical no-authorised-source reply (also for G6 and G14, and over HTTP), `POST /api/v1/answers` (signed-in humans, `current_user`), mutations of the re-check, the effective-date check and the draft exclusion caught; no model provider is called. Not done: the spoken-summary consistency check and `held` (slice 6, R-91) |
| 6 | `InboundAgentEvent` and `DualPayloadAgentResponse` contract, the chat simulator (mode `simulated`), the spoken-summary consistency check ((e); R-90, R-91) | All golden questions answered through `/api/v1/simulator/chat` and the CLI; a repeated event id returns the same response with no new audit event; a spoken summary with a number absent from the written response is `held`; an unknown or inactive principal is `refused` with no text. **Done** (pull request #54, merged as `1d09734`; `apps/api/tests/test_simulator.py`, also run on PostgreSQL from `test_postgres.py`): `qms_os/channels/` (the `InboundAgentEvent` / `DualPayloadAgentResponse` contract; the simulator, mode `simulated`; the consistency check), `POST /api/v1/simulator/chat` (the signed-in person, or the agent enrolled for them) and `python -m qms_os.channels chat` (the operator names the person); G1 to G17 through both, equal to the answer service's reply; a repeat replays the stored response byte for byte with no audit event, and a reused id from another principal or request is refused; a summary with a number absent from the written text is `held` (nothing released, audited `channel.response.held`); unknown, inactive, another person's or revoked principals are `refused` with no text (HTTP 403; not signed in 401). New table `agent_channel_events` (migration `d2a7c4e91f06`, additive, immutable rows). The choices ADR 0009 leaves open are R-100 (Accepted by the Admin, 2026-12-09, via pull request #54) |
| 7 | Hermes quality and project profiles and the skill registry as governed records ((f); R-92) | A skill version with every manifest field is proposed, reviewed and approved by its process owner (author refused); superseding its source revision flags it for review without changing it; a mutation test shows no access decision reads the skill or profile tables; a profile only narrows an agent's ceiling. **Done** (pull request #55, merged as `80b52f8`; `apps/api/tests/test_skills.py`, also run on PostgreSQL from `test_postgres.py`): `qms_os/skills/` (manifests and digests, the propose / review / approve lifecycle, review flags, role profiles, attachment), `/api/v1/skills/versions`, `/api/v1/agent-role-profiles` and `/api/v1/org/agents/{id}/role-profile`; migration `e5b19c3a7d42` (eight additive tables, triggers). Superseding or obsoleting a source revision adds a flag row and leaves the version unchanged; statement capture over every access decision finds no read of the eight tables and catches two mutants; attaching a profile wider than the agent is refused (`widens`) and `agent_access` is unchanged. The choices ADR 0009 leaves open are R-101 (Accepted by the Admin, 2026-12-10, via pull request #55), including the reading that a profile's narrower ceiling is a declared bound, not enforced by the read path |
| 8 | WeKnora spike behind `RetrievalAdapter` (evaluation only; (a); R-84). **Deferred** after slice 9 (R-16 option C, Admin, 2026-12-10); later as option B, re-pinned | The pre-run conditions in R-84 are met and recorded (digests, licences, sandbox and skill installation disabled, no egress); the golden set runs with parity to `pg-fts`, no disallowed chunk and reproducible spans, or the spike's failure is recorded. Not an MVP-2 exit item |
| 9 | MVP-2 exit evidence and review (documentation; (h); R-95) | `docs/MVP2-EXIT.md` has an evidence row per exit criterion with test names, the PostgreSQL run of the golden set, CI runs and what is not verified; the Admin decides. **Done** (pull request #57, merged as `a4352e4`, 2026-12-10; R-102 Accepted with it; CI run 48464977316 all eight jobs `success`; the one extra CI skip identified afterwards as the Windows-only `test_rename_publish_never_replaces_on_windows`): `docs/MVP2-EXIT.md` with a row per exit criterion and scope item, the `pg-fts` golden set G1 to G17 passed on PostgreSQL, CI of the merged MVP-2 pull requests and of this branch; "WeKnora ingestion", the formats R-94 defers and WeKnora's parity marked deferred under R-16, not claimed; choices in R-102 (Accepted); the claims register scans the new file. MVP-2 not declared met: proposed in R-103, the Admin decides |

Decisions before slice 1: ADR 0009 and R-83 to R-95 were accepted by the Admin on 2026-12-08 (pull request #49). Its
five open questions were answered by the Admin on 2026-12-08 (formats, statuses, provisional threshold and chunk size,
obsoletion, no department scope) and are written into the ADR and the rows. Still owed for later, unchanged: R-15 before any real document; R-16 for the
spike's services (option C Accepted 2026-12-10 via pull request #56: spike deferred, option B later); R-25, R-27 and the benchmark thresholds before any live model; R-4 named owners.

## MVP-3 plan (ADR 0010, R-104 to R-114; Accepted 2026-12-10 via pull request #58)

Status: **approved** (ADR 0010 and R-103 to R-114 Accepted by the Admin on 2026-12-10, via pull request #58, merged
as `469f7d9`). `docs/adr/0010-mvp3-voice-answers-and-review-screens.md`
(Accepted) gives the goal, scope, slices with exit criteria and voice golden cases V1 to
V11; the decisions are R-104 to R-114. The Admin chose the recommended option for each on 2026-12-10 (R-103 declare met now; R-104 B; R-105 B; R-106 B; R-107 A; R-108 A; R-109 A; R-110 A; R-111 A; R-112 A then B; R-113 A; R-114 A before slice 6);
they and the ADR were Accepted when pull request #58 merged. Scope and exit as in
`docs/SPECIFICATION.md` line 164 and the MVP-3 row in *Later stages* above. The ADR marks each item's source: this
file's MVP-3 row, the specification's section 8, `docs/MVP2-EXIT.md` (*Needed for later stages*), or new. New and not
in the specification's MVP-3 scope: the admin web list and review screens for documents, revisions, skill versions and
role profiles (R-112). Carried from MVP-2: slice 8, the WeKnora spike, under R-16 option B, inside the plan but not an
MVP-3 exit item (R-113). Every proposed slice is `simulated` or `test` on synthetic fixtures; no live Telegram, speech
model or credential. No dates. The slice table, copied from the ADR after the merge (slice 9 there says "ROADMAP
slice 8"; here "MVP-2 slice 8 above"):

| Slice | Goal (ADR section; decisions) | Exit criterion (testable) |
|---|---|---|
| 1 | Voice event contract, voice originals and the `simulated` ASR (R-104 B, R-105 B, R-107 A) | A voice event stores its synthetic original by hash (refused types and sizes refused before storing); the `simulated` ASR returns the fixture transcript as `unverified`; a repeated update id gives one event and one work item; an unenrolled id or a display name alone is `refused` with no text. **Done; merged** as `84b44ac` (pull request #59, 2026-12-10; mode `simulated`, synthetic only): `qms_os/channels/voice.py` and `voice_fixtures.py`, `qms_os/providers/speech.py`, `POST /api/v1/simulator/voice`, CLI `voice`, `voice-enrol`, `voice-revoke`; migration `a7e3c5d29f14` (three additive tables, triggers, the evidence MIME CHECK replaced by a superset adding `audio/ogg`); tests `apps/api/tests/test_voice.py`, also run on PostgreSQL from `test_postgres.py`. Choices ADR 0010 leaves open: R-115 (Accepted, Admin, 2026-12-10, via pull request #59) |
| 2 | Transcript confirmation, correction and provenance (R-108 A) | Nothing is answered from an `unverified` transcript; a correction is a new immutable version linked to the audio hash and the corrector; only the speaker may confirm or correct; ambiguous numbers, dates, names and approval words produce a clarification request; a spoken "approve" changes no approval state (tested against a pending revision approval); every transcript view carries the unverified label until confirmed. **Done; merged** as `cf1f4ba` (pull request #60, 2026-12-11; mode `simulated`, synthetic only): `qms_os/channels/transcripts.py` (view, confirm, correct, `text_for_answer`) and `clarify.py` (rules `clarify/1`); routes `GET /api/v1/simulator/voice/events/{event_id}`, `POST .../confirm`, `POST .../correct`; CLI `voice-show`, `voice-confirm`, `voice-correct`; no migration; tests `apps/api/tests/test_voice_transcripts.py`, also run on PostgreSQL from `test_postgres.py`. Choices ADR 0010 leaves open: R-116 (Accepted, Admin, 2026-12-11, via pull request #60) |
| 3 | Voice answer and the `simulated` TTS, numerical consistency, audio outage (R-106 B, R-110 A) | V1 to V4 give the same written response as the typed question (G1, G5, G10, G11); the text sent to synthesis equals the checked spoken summary byte for byte, with its SHA-256 recorded; mutations removing the byte-equality check and the R-91 check are caught; a failing TTS health gives the written response with a speech-unavailable status. **Done; merged** as `12dc6c7` (pull request #61, 2026-12-11; mode `simulated`, synthetic only): `qms_os/channels/voice_answers.py` (the answer to a decided transcript through `transcripts.text_for_answer` and `simulator.handle`, the speech block, the byte-equality check, the outage), the `simulated` synthesiser `sim-tts` in `qms_os/providers/speech.py`, the optional `speech` block of `DualPayloadAgentResponse`; route `POST /api/v1/simulator/voice/events/{event_id}/answer`; CLI `voice-answer`; no migration; tests `apps/api/tests/test_voice_answers.py`, also run on PostgreSQL from `test_postgres.py`. Choices ADR 0010 leaves open: R-117 (Accepted, Admin, 2026-12-11, via pull request #61) |
| 4 | Read-it and explain (R-109 A) | "Read it" sends exactly the selected written text to synthesis, verbatim, only on the explicit command; free text containing "read it" is answered as a question, not read; "explain" returns the template summary, which passes the consistency check. **Done; merged** as `93507a0` (pull request #62, 2026-12-11; mode `simulated`, synthetic only): `qms_os/channels/read_it.py` (the two explicit commands on the stored answer of a voice event, named by its response id: read it, the whole written response or one quoted passage with its citation, verbatim; explain, the spoken-summary template composed again and checked by R-91; byte equality and the outage as slice 3; audit only), `answers.service.spoken_summary_of` (the one template); routes `POST /api/v1/simulator/voice/events/{event_id}/read-it` and `.../explain`; CLI `voice-read-it`, `voice-explain`; no migration; tests `apps/api/tests/test_voice_read_it.py`, also run on PostgreSQL from `test_postgres.py`. Choices ADR 0010 leaves open: R-118 (Accepted, Admin, 2026-12-11, via pull request #62) |
| 5 | Reboot recovery (R-111 A) | With the API server as a separate process on PostgreSQL, stopping and restarting it at the two points in (g) loses no pending transcript or stored response; a replayed update after the restart gives the stored response and no second work item; a down ASR or TTS adapter shows a degraded state. **Done; merged** as `8fbaa57` (pull request #63, 2026-12-11; mode `simulated`, synthetic only): the restart test `apps/api/tests/test_voice_restart_pg.py` (the real server process on PostgreSQL, stopped abruptly and started again at both points; marker `postgres`), the `simulated` recogniser's health and outage, `QMS_SIMULATED_SPEECH_OUTAGE` for demo and test servers, the 503 `recognition_down`, `GET /api/v1/simulator/voice/status` (`qms_os/channels/voice_status.py`); tests also `apps/api/tests/test_voice_recovery.py`; no migration. The restart test found that a request's commit came after its response; fixed for every route (`deps.DB_SESSION`, R-120; `apps/api/tests/test_commit_before_response.py`). Choices ADR 0010 leaves open: R-119 (Accepted, Admin, 2026-12-11, via pull request #63); R-120 (Accepted, Admin, 2026-12-11, via pull request #63) |
| 6 | Telegram adapter, `test`, against a local fake Bot API (R-104 B; R-114 A first) | The adapter maps synthetic updates to `InboundAgentEvent` and back; enrolled numeric ids only; the display name is ignored; update ids are idempotent; every connection is to `127.0.0.1` (asserted); no token is read. **Done; merged** as `7107b35` (pull request #64, 2026-12-11; mode `test`, synthetic only): the R-114 review first (`docs/UPSTREAMS.md`, *Digital-Secretary review*: A19 at `7cf6701e`, MIT, nothing copied); `qms_os/channels/telegram_test.py` (channel `telegram-test`: long polling of a local fake Bot API over `http.client`, base URL `http://127.0.0.1:<port>` only and every connection's peer checked; no token; direct messages from enrolled numeric ids only; display names never read; a text message to `InboundAgentEvent` through `simulator.handle` and its written response back; a voice message to `voice.receive` and its unverified receipt back; commit before send, acknowledge after send, replay on redelivery); the CLI's `--channel telegram-test` on the voice commands; the fake `tests/telegram_fake.py`; tests `apps/api/tests/test_telegram_adapter.py`, also run on PostgreSQL from `test_postgres.py`; no migration. Choices ADR 0010 leaves open: R-121 (Accepted, Admin, 2026-12-11, via pull request #64) |
| 7 | Admin web: read-only list and detail screens for documents and revisions, skill versions and role profiles (R-112 A) | New list routes leave out every row the viewer may not read and a single read of it is 404, for each fixture role; component and browser tests show the lists, statuses, dates, classification and full digest; no screen calls a route the viewer could not call directly. Not an exit item |
| 8 | Admin web: review and approve actions on those screens (R-112 B) | The actions call the existing routes with a fresh step-up; the screen shows the full digest confirmed; the author's own action is refused by the server (`self`) and shown as refused; browser tests for each refusal code. Not an exit item |
| 9 | WeKnora spike under R-16 option B (R-113 A) | As MVP-2 slice 8 above (R-84). Not an MVP-3 exit item; starts only after the three conditions in ADR 0010 (i) |
| 10 | MVP-3 exit evidence (`docs/MVP3-EXIT.md`) | An evidence row per exit criterion with test names, the PostgreSQL runs, CI runs and what is not verified; the Admin decides |


## Not approved / out of scope

- No external decision-routing or classification integration is approved for implementation.
- Live integrations, real organisation data and production deployment are not approved.

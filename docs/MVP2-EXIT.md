# QMS OS — MVP-2 exit evidence

Slice 9 of the *MVP-2 plan* in `docs/ROADMAP.md` (documentation; ADR 0009 (h); R-95; choices in R-102, Accepted by the Admin on 2026-12-10 via pull request #57).
This file gives the evidence for each MVP-2 exit criterion and scope item, what is deferred and what is not
verified. **It does not declare MVP-2 met; the Admin decides** (as for MVP-0, R-29, and MVP-1, R-82). The declaration is
proposed as R-103 (Proposed, Claude Code, 2026-12-10), with slice 8 listed there as an open item, not claimed. The grouping
of open items below is Claude Code's proposal.

Scope and exit are quoted from `docs/SPECIFICATION.md`, line 162: "WeKnora ingestion + citations for mixed document
fixtures, QMS evidence, initial skills/quality+project Hermes profiles and Telegram text simulator. Exit: exact cited
answer, approved revision filter, cross-role denial."

**Deferred under R-16 (option C, Accepted by the Admin on 2026-12-10 via pull request #56):** slice 8, the WeKnora
spike, has not run. No WeKnora image was pulled, installed or run. So this file does **not** claim the scope item
"WeKnora ingestion", the formats R-94 defers to the spike (scanned PDF, XLSX, diagrams), or WeKnora's parity with
`pg-fts` on the golden set. None of the three exit criteria depends on the spike (R-84: "The MVP-2 exit does not
depend on the spike"); they are shown with QMS OS's own retrieval and answer code.

## How the evidence was gathered (2026-12-10)

- **Baseline:** `main` at `c38e0eb9eb2ea6773b888bbb734bdd599c1ad387` (squash merge of pull request #56, 2026-12-10
  02:34 UTC, documentation only), read with `git pull --ff-only` and `gh pr view 56`. The MVP-2 code is in pull
  requests #50, #51 and #53 to #55 (slices 1 to 7; table in *CI runs used*). This branch, `feat/mvp2-slice9-exit`,
  adds this file, R-102 and one read-only script change (the claims register scans this file, R-102).
- **Mode:** synthetic fixtures only (`fixture-org.example`, FXD-01 to FXD-07); every MVP-2 component is `test`
  (documents, retrieval, answers, skill registry) or `simulated` (the chat simulator). Nothing is `live`. No model
  provider is called (R-89).
- **Local runs** (Windows 11, Python 3.12.7, Node 24.13.1, Playwright 1.63.0 with Chromium;
  `QMS_TEMP_ROOT=D:\QMS-OS-TEMP`, `PLAYWRIGHT_BROWSERS_PATH=D:\QMS-OS-TEMP\ms-playwright`): see *Local results*.
- **CI:** read with the authenticated `gh` CLI (`gh pr checks`, `gh run view --log --job`): job conclusions and the
  summary line of each test job's log (pass and skip counts). The per-test list in CI is not read (R-102).

### CI runs used

Read 2026-12-10 with `gh run view` (job conclusions) and `gh run view --log --job` (the summary line only).

| Pull request (MVP-2) | Merge commit | `main` run (shown as) | Jobs |
|---|---|---|---|
| #50 (slices 1, 2) | `c7e8fd7` | 48042224612 (#107) | all eight `success` (`test`, `test-py311`, `lint`, `types`, `postgres`, `secret-scan`, `frontend`, `e2e`) |
| #51 (slice 3, part of 4) | `104a25b` | 48212178599 (#110) | all eight `success` |
| #53 (slices 4, 5) | `4254e29` | 48263358399 (#114) | all eight `success` |
| #54 (slice 6) | `1d09734` | 48343030566 (#116) | all eight `success` |
| #55 (slice 7) | `80b52f8` | 48451623458 (#118) | all eight `success` |
| #56 (R-16 option C, docs) | `c38e0eb` | 48457552881 (#120) | all eight `success`; log summaries: `test` "917 passed, 37 skipped", `test-py311` "917 passed, 37 skipped", `postgres` "1145 passed, 1 skipped", `e2e` "11 passed (1.5m)" |

Run #120 is on the baseline this branch starts from, so it ran every MVP-2 test named below at job level. Locally the
same tree gives 918 passed and 36 skipped on SQLite and 1146 passed on PostgreSQL; the one test CI skips and the local
run does not is named in *Why CI skips one more test* below. This branch's own CI run is recorded in *CI on this
branch* below.

## Exit criteria

Test files are under `apps/api/tests/`. "Both adapters" means each test runs once with the `reference` adapter and
once with `pg-fts`; the `pg-fts` cases skip on SQLite and run on PostgreSQL, where they are the exit evidence (R-83,
R-95). Every module named here also runs whole on PostgreSQL in `scripts\run-pg-tests.bat full` and CI job
`postgres` (`QMS_TEST_FULL_SUITE_ON_POSTGRES=1`); the ones `tests/test_postgres.py` imports run in the marker run
too.

| Criterion (line 162) | Golden questions (ADR 0009 (h)) | Backend tests | Introduced in | Not verified |
|---|---|---|---|---|
| "exact cited answer" | G1, G4, G5, G9, G10, G16, G17 (G4, G5, G10, G16 and G17 over the DOCX fixtures FXD-02 and FXD-06) | `test_answers.py::test_golden_question` (G1 to G17, both adapters), `test_the_whole_golden_set_passes_with_the_tuned_selection`, `test_exact_citations_quote_the_revision_text_at_the_span_with_a_matching_hash`, `test_the_written_citation_format_is_exact`, `test_g16_never_quotes_the_deleted_15_working_days`, `test_g17_cites_the_table_cell`, `test_a_changed_chunk_hash_blocks_the_citation`, `test_a_shifted_span_blocks_the_citation`, `test_an_original_that_no_longer_matches_the_chunk_blocks_the_citation`, `test_no_model_provider_is_called`, `test_the_answer_endpoint_answers_g1_with_the_exact_citation`; `test_retrieval.py::test_each_locator_sha256_matches_its_chunk_text_at_its_span`, `test_ingesting_the_same_original_twice_gives_identical_chunks`, `test_g16_the_deleted_15_working_days_is_never_indexed_and_g17_the_table_cell_is`; `test_simulator.py::test_golden_question_through_the_simulator_endpoint`, `test_golden_question_through_the_cli`, `test_the_shipped_spoken_templates_pass_for_every_golden_answer` (the spoken summary passes the consistency check, R-91) | Answers #53 (`4254e29`); retrieval #51 (`104a25b`); simulator #54 (`1d09734`) | Seventeen questions over seven short fictional documents; the selection threshold 1/3 sits exactly on G3 (R-99). No stemming in retrieval (`simple`): a question needs one exact word of the passage or its heading. Citations are exact against the stored revision text and, with the evidence store, the original's text; there is no page locator because no paged format is read |
| "approved revision filter" | G2, G3, G6, G7, G8, G14 | `test_answers.py::test_golden_question` (those six, both adapters), `test_g2_historical_search_is_labelled_and_opens_with_the_fixed_line`, `test_answers_cite_only_the_revision_in_effect_on_random_dates` (property test over random clock dates), `test_the_recheck_blocks_draft_superseded_obsolete_expired_future_and_above_ceiling`, `test_mutation_removing_the_effective_date_check_is_caught`, `test_mutation_removing_the_draft_exclusion_is_caught`, `test_mutation_removing_the_recheck_is_caught`; `test_retrieval.py::test_only_approved_in_effect_revisions_are_retrievable_by_default`, `test_historical_search_is_explicit_and_labelled`, `test_a_superseded_revision_never_appears_in_default_results_on_any_date`; `test_documents.py::test_in_effect_rule_on_the_adr_dates`, `test_at_most_one_revision_per_document_is_in_effect_on_any_date`, `test_self_approval_is_refused_and_audited`, `test_a_stale_digest_is_refused_and_audited`, `test_superseding_approves_the_new_revision_and_supersedes_the_old_atomically`, `test_obsoletion_needs_a_different_qualified_approver`, `test_triggers_refuse_changes_to_approved_records` | Documents #50 (`c7e8fd7`); retrieval #51; answers #53 | One human with two accounts is not detected as the same approver (R-57, unchanged). Approver qualification (`MA`, department head) and the process owner are candidates until R-4. The triggers do not stop TRUNCATE or DROP by a database owner (R-52). Revision and validity data come from QMS OS's own `document_revisions` (R-87); no external document system is read |
| "cross-role denial" | G11, G12, G13 (and G6, G14, G15 for the byte-equal reply) | `test_answers.py::test_golden_question` (those questions, both adapters), `test_the_no_source_reply_is_identical_for_denied_expired_obsolete_and_missing`, `test_a_denied_asker_still_runs_retrieval` (no early return before retrieval), `test_an_adapter_returning_forbidden_revisions_never_gets_them_cited`, `test_audit_records_ids_only`, `test_the_endpoint_no_source_reply_is_byte_identical_for_denied_and_missing`, `test_the_endpoint_needs_a_signed_in_person`; `test_retrieval.py::test_can_read_filters_before_ranking`, `test_a_denied_document_leaks_nothing`, `test_mutation_removing_the_can_read_filter_is_caught`, `test_a_hit_outside_the_allowed_set_is_dropped_and_audited` (`retrieval.adapter_violation`), `test_md_reads_documents_and_a_role_without_a_grant_cannot`; `test_documents.py::test_each_role_reads_exactly_the_documents_at_or_below_its_ceiling`, `test_a_denied_read_leaks_no_title_count_or_existence`; `test_simulator.py::test_the_g13_agent_is_answered_as_the_agent_not_as_its_person`, `test_an_unknown_or_inactive_principal_is_refused_by_the_endpoint`, `test_an_unknown_or_inactive_principal_is_refused_by_the_cli`, `test_a_replay_is_refused_when_the_principal_may_no_longer_read_the_source`; `test_skills.py::test_no_access_decision_reads_the_skill_or_profile_tables`, `test_the_guard_catches_a_mutation_that_reads_the_registry` | Documents #50; retrieval #51; answers #53; simulator #54; skills #55 (`80b52f8`) | Response time is not measured: the tests show the denied path still runs retrieval, not that timings are equal. Role ceilings only, no department or project scope (R-93). The agent ceiling is the agent's own (R-48); a role profile's narrower ceiling is a declared bound, not enforced by the read path (R-101). The statement-capture guard covers the functions it calls, not code added later elsewhere |

Idempotent replay (R-95's last test): `test_simulator.py::test_a_repeated_event_id_returns_the_same_response_with_no_new_audit_event`,
`test_a_repeated_event_id_through_the_cli_replays_with_no_new_audit_event`,
`test_a_reused_event_id_from_another_principal_or_request_is_refused_not_replayed`,
`test_two_concurrent_sends_of_one_event_id_record_one_response` (PostgreSQL only).

## Scope items

| Scope item (line 162) | Status | Evidence | Not verified or deferred |
|---|---|---|---|
| "WeKnora ingestion" | **Deferred under R-16** (option C): slice 8 has not run | None. The `RetrievalAdapter` interface (R-83) is where a WeKnora adapter would plug in; its pre-run conditions are in R-84 and the image list in `docs/UPSTREAMS.md`, *WeKnora spike images* | Not claimed. WeKnora's retrieval and ACL features are not verified (C-100). Option B (no UI, re-pinned) is the plan for slice 8 later, after the Admin authorises the exact pulls; the AGPL-3.0 finding (ParadeDB, EbookLib), the sandbox setting and skill installation are open (R-16) |
| "citations for mixed document fixtures" | Met for the formats R-94 accepts: plain text, Markdown, DOCX (text only) | `test_retrieval.py::test_docx_text_drops_tracked_deletions_keeps_insertions_and_reads_table_cells`, `test_a_refused_docx_is_refused_before_parsing_and_by_the_evidence_store`, `test_an_oversized_document_xml_is_refused`, `test_other_types_are_refused_for_ingestion`, `test_no_chunk_crosses_a_heading_and_long_paragraphs_are_cut_at_the_limit`; `test_documents.py::test_fixture_corpus_loads_with_the_adr_statuses_and_reproducible_docx`, `test_docx_fixtures_hold_the_tracked_deletion_and_the_table_cell`; the exact-citation tests above | The specification's "mixed" is narrowed by R-94. **Scanned PDF, XLSX and diagrams: deferred under R-16** (R-94 defers them to the WeKnora spike). Images inside a DOCX and any PDF are not read. Seven fictional fixtures only |
| "QMS evidence" | Met with the interim store, synthetic only | `test_evidence.py` (MVP-1, R-50 to R-54); DOCX added by R-97 (`test_retrieval.py::test_a_refused_docx_is_refused_before_parsing_and_by_the_evidence_store`); `test_documents.py::test_a_draft_must_reference_an_original_in_the_evidence_store`; `test_answers.py::test_an_original_that_no_longer_matches_the_chunk_blocks_the_citation` | The interim local store is for synthetic fixtures only (R-34, R-54); the product for real evidence is not chosen (R-15). Denied evidence reads are not audited per request (R-53). No backup of the store folder |
| "initial skills/quality+project Hermes profiles" | Met as governed records only (R-92, R-101) | `test_skills.py::test_a_skill_version_with_every_manifest_field_is_proposed_reviewed_and_approved_by_its_process_owner`, `test_the_author_is_refused_as_reviewer_and_as_approver`, `test_only_the_process_owner_approves_with_a_fresh_step_up_and_the_exact_digest`, `test_superseding_the_source_revision_flags_the_skill_for_review_without_changing_it`, `test_obsoleting_the_source_document_flags_the_skill_for_review`, `test_a_role_profile_is_proposed_reviewed_and_approved_with_its_digest`, `test_a_profile_only_narrows_an_agents_ceiling`, `test_an_attached_profile_does_not_change_what_the_agent_is_answered`, `test_skill_registry_rows_refuse_changes_and_deletion_in_the_database` | No Hermes runtime, tool, credential or connection; nothing installs, loads or runs a skill. Hermes skills, `skills.write_approval` and the Hermes Telegram gateway are not verified (C-104). A skill's process owner is the department head until R-4. No list routes or screens |
| "Telegram text simulator" | Met as `simulated` only (R-90, R-100) | `test_simulator.py` (the golden set through `POST /api/v1/simulator/chat` and `python -m qms_os.channels chat`, replay, held, refused; `test_mutation_removing_the_consistency_check_is_caught`, `test_the_consistency_rules`) | No Telegram connection or account; Telegram terms are not verified. The consistency check reads English digits, number words up to simple compounds, ISO dates and month names next to a number (R-100). The CLI's principal is whoever the operator names (demo or test mode only) |

**Browser tests:** MVP-2 adds no screen (ADR 0009, *Consequences*), so the eleven browser tests are MVP-1's; they
still pass (see *Local results*) and show that MVP-2 changed nothing they cover.

## Local results

On this branch with slice 9's change (the claims register scans this file; one new test), 2026-12-10:

| Command | Result |
|---|---|
| `scripts\run-tests.bat` (SQLite) | `919 passed, 36 skipped, 1 warning in 261.55s` (exit 0; the skips are the PostgreSQL-only cases, among them every `pg-fts` case) |
| `scripts\run-pg-tests.bat` (marker `postgres`, with `PYTEST_ADDOPTS=-rA` to list each test) | `194 passed, 953 deselected, 1 warning in 240.85s` (exit 0) |
| `scripts\run-pg-tests.bat full` (whole suite on PostgreSQL 17.11) | `1147 passed, 1 warning in 1005.42s` (exit 0) |
| `pnpm run build` then `pnpm run e2e` (`apps/admin-web`) | `11 passed (2.3m)` (exit 0) |
| `scripts\run-lint.bat` | ruff "All checks passed!", mypy "Success: no issues found in 106 source files", image digest check 0 problems |
| `scripts\run-superadmin.bat claims-register` and `housekeeping` | "findings: 0" each |
| gitleaks 8.30.1 `dir docs` | "no leaks found" |

Before the change, on `c38e0eb` plus commit 1 (documentation only): SQLite `918 passed, 36 skipped`, PostgreSQL
full `1146 passed`, e2e `11 passed (2.2m)`, all exit 0.

### PostgreSQL run of the golden set

From the marker run above (`pg-fts` adapter, the test oracle, R-83; application clock 2026-12-01, G8 at 2027-01-02),
every line `PASSED`:

- `tests/test_postgres.py::test_golden_question[G1-pg-fts]` to `[G17-pg-fts]`: 17 of 17 (and the 17 `reference`
  cases on the same database);
- `test_the_whole_golden_set_passes_with_the_tuned_selection[pg-fts]` and `[reference]`;
- `test_golden_question_through_the_simulator_endpoint[G1]` to `[G17]` and `test_golden_question_through_the_cli[G1]`
  to `[G17]` (both on `pg-fts`), and `test_the_shipped_spoken_templates_pass_for_every_golden_answer`;
- in all, 33 `pg-fts` cases passed, none failed or skipped.

The tests `tests/test_postgres.py` does not import ran on the PostgreSQL database in the `full` run. The mutation
tests (removing the re-check, the effective-date check or the draft exclusion) use the `reference` adapter on that
database, not `pg-fts`; the filter and re-check they mutate are QMS OS's own code, shared by both adapters.

## CI on this branch

Pull request #57 (`feat/mvp2-slice9-exit` to `main`), CI run 48464977316 (#121, event `pull_request`, head
`455d3b1`, 2026-12-10 03:31 to 03:37 UTC), read with `gh run view 48464977316 --json jobs` and the summary lines of
`gh run view 48464977316 --log --job <id>`. All eight jobs concluded `success`:

| Job | Conclusion | Summary line from the log |
|---|---|---|
| lint | success | (no test summary) |
| secret-scan | success | (no test summary) |
| types | success | (no test summary) |
| frontend | success | (no test summary) |
| test | success | `918 passed, 37 skipped, 1 warning in 191.83s` |
| test-py311 | success | `918 passed, 37 skipped, 1 warning in 174.69s` |
| postgres | success | `1146 passed, 1 skipped, 1 warning in 328.02s` |
| e2e | success | `11 passed (1.5m)` |

The run is of `455d3b1`, the commit before this record; this commit changes documentation only. CI skips one test
more than the local run (37 against 36), and the CI `postgres` job skips one that the local full run does not; see
the next section.

### Why CI skips one more test (found 2026-12-10, after pull request #57 merged)

The test is `tests/test_evidence.py::test_rename_publish_never_replaces_on_windows`, in both cases. It is marked
`@pytest.mark.skipif(os.name != "nt", reason="os.rename replaces an existing file on POSIX; this path is
Windows-only")`: it tests the evidence store's Windows publish path (`os.rename`), so it runs on the local Windows
host and is skipped on CI's `ubuntu-24.04` runners. It is not one of the exit tests above. This is the known limit
already recorded in `docs/HANDOFF.md`, *Not verified*: "The Windows publish path (`os.rename`) is tested locally only
(no Windows CI job)". No test code was changed.

How it was found (CI runs pytest with `-q` and without `-rs`, so its logs give no skip reasons or test names):
- `gh run view 48464977316 --log --job <id>` for jobs `test`, `test-py311` and `postgres`, saved under
  `D:\QMS-OS-TEMP\scratch` (not committed). The progress lines of `test` and `test-py311` hold 953 result
  characters with 35 `s`; the other two of the 37 skips are the two modules skipped at collection,
  `tests/test_postgres.py` and `tests/test_startup_smoke_pg.py` (`pytest.skip(..., allow_module_level=True)` when
  the PostgreSQL test URL is not set), which have no progress character. The `postgres` job's progress lines hold
  1147 characters with one `s`.
- Locally, `pytest -q -p no:cacheprovider --collect-only` on the same test code (no file under `apps`, `scripts` or
  `.github` changed between `455d3b1` and `a4352e4`) lists 953 tests in the same order. The skip at position 331 of
  953 in `test` and `test-py311`, and at position 331 of 1147 in `postgres` (the PostgreSQL modules come after
  `test_evidence.py` in collection order), is that test; the other 34 positions are the `pg-fts` cases and
  `test_simulator.py::test_two_concurrent_sends_of_one_event_id_record_one_response` (PostgreSQL only), which the
  local SQLite run skips too.
- Locally, `pytest -q -p no:cacheprovider -rs` (SQLite) lists the skip reasons (2026-12-10, `919 passed, 36 skipped, 1 warning in 489.23s`, exit 0): 25 `test_answers.py`
  and 8 `test_retrieval.py` cases "pg-fts runs on PostgreSQL only", 1 `test_simulator.py` "needs two real
  connections (PostgreSQL)", and the two modules "QMS_TEST_POSTGRES_URL is not set"; 36 in all, and
  `test_rename_publish_never_replaces_on_windows` is not among them (it passed locally).

This maps CI positions to names through the local collection order; CI's own per-test list is still not read
(R-102).

## Not verified

Grouped as proposed by Claude Code; the Admin decides each group. Sources: `docs/HANDOFF.md` (*Not verified*, *Open
decisions*), `docs/UPSTREAMS.md` (*Claims register*), `docs/DECISIONS.md`, `docs/BENCHMARK-PLAN.md`.

### Blocks the MVP-2 exit

None found by this review: each exit criterion has backend tests that pass locally on SQLite and PostgreSQL and whose
jobs pass in CI. Items the Admin may still want to treat as blocking (Claude Code does not decide this):

- The specification names WeKnora in the MVP-2 scope; the spike has not run (deferred under R-16, option C). R-84
  says the exit does not depend on it, but whether to declare MVP-2 met before the spike is the Admin's call.
- "Mixed document fixtures" is read as narrowed by R-94 (text, Markdown, DOCX); the other formats wait for the spike.
- The CI per-test list is not read; per-test results are local only (CI gives job conclusions and pass counts).

### Accepted for MVP-2 (by an existing decision or a recorded design limit)

- Synthetic fixtures only, interim evidence store (R-34, R-54); R-15 owed before any real document.
- Role ceilings without department or project scope (R-93); `MD` reads up to `confidential` (R-96).
- Extractive answers only, no model (R-89); the tuned threshold and chunk size are fitted to seventeen questions
  (R-99).
- The profile's narrower ceiling is declared, not enforced (R-101); skills and profiles are records only (R-92).
- The simulator is `simulated` only (R-90); `held` releases nothing (R-100).
- One human with two accounts (R-57); approver and process-owner roles are candidates until R-4.
- Database triggers do not stop TRUNCATE or DROP by a database owner (R-52, R-58).

### Needed for later stages

- Slice 8 (WeKnora spike, option B, re-pinned, pulls authorised first), the deferred formats, and R-22.
- Before any real document: R-15, approved data classes (ROADMAP *Later stages*), R-4 named owners.
- Before any model call: R-25, R-27 and the benchmark thresholds; no benchmark cell has been run
  (`docs/BENCHMARK-PLAN.md`, *Results*: none). The plan's citation-accuracy row is about a model's answers and does not
  apply to the extractive service.
- MVP-3 (voice, Telegram, read-it mode, reboot recovery) is not started; nothing of it is in this branch.
- Screens for documents, the simulator and the skill registry (ADR 0009, *Consequences*).

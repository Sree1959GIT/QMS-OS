# QMS OS — MVP-3 exit evidence

Slice 10 of the *MVP-3 plan* in `docs/ROADMAP.md` (documentation; ADR 0010, *Slices*, row 10). This file gives the
evidence for each MVP-3 exit criterion and scope item, marks each **met**, **not met** or **accepted gap**, and lists
what is not verified and what is still owed by the Admin. **It does not declare MVP-3 met; the Admin decides** (as for
MVP-0, R-29; MVP-1, R-82; MVP-2, R-103). The declaration is proposed as **R-124 (Proposed, Claude Code, 2026-12-12)**,
accepted when the Admin merges the pull request that adds this file. The grouping of open items below is Claude
Code's proposal.

Scope and exit are quoted from `docs/SPECIFICATION.md`, line 164: "Telegram voice using Digital-Secretary pattern;
local ASR/TTS; two-dimensional answer (full text + brief spoken explanation), human correction and provenance. Exit:
spoken/typed numerical consistency, read-it mode, reboot recovery."

How the marks are used here:
- **Met**: a test that runs in this repository shows the criterion as ADR 0010 and its accepted decisions read it,
  and it passes locally and in CI (see *How the evidence was gathered*).
- **Accepted gap**: a part of the specification's wording that an Accepted decision (R-104 to R-123) leaves out of
  MVP-3 on purpose; the decision is named. The Admin accepted the decision; whether the gap is acceptable for the
  declaration is the Admin's call in R-124.
- **Not met**: nothing shows it. None of the three exit criteria is marked not met.

**Slice 9 (the WeKnora spike, R-113 A) is deferred by the Admin (2026-12-12), not failed.** It has not started: no
WeKnora image was pulled, installed or run. It waits for the Admin's AGPL-3.0 judgement (ParadeDB, EbookLib) and the
Admin's approval of the image list. It is not an MVP-3 exit item (ADR 0010 (i), R-113), so nothing below depends on it.

## How the evidence was gathered (2026-12-12)

- **Baseline:** `main` at `148e53235f13dd09fd879a301ebbdbdfce2dcaf1` (squash merge of pull request #66, 2026-12-12
  04:21:21 UTC), read with `git pull --ff-only` and `gh pr view 66`. The MVP-3 code is in pull requests #59 to #66
  (slices 1 to 8; table in *Pull requests and CI runs*). This branch, `feat/mvp3-exit`, starts at `a706282` (the R-123
  documentation commit on `feat/mvp3-slice9`) and adds this file, R-124 and one read-only script change: the claims
  register scans this file (`qms_superadmin/claims_register.py`), as R-102 did for `docs/MVP2-EXIT.md`.
- **Mode:** synthetic fixtures only (`fixture-org.example`, FXD-01 to FXD-07, the synthetic voice recordings made by
  `qms_os/channels/voice_fixtures.py`); every MVP-3 component is `simulated` (the voice channel, the recogniser
  `sim-asr`, the synthesiser `sim-tts`) or `test` (the Telegram adapter against a local fake Bot API on 127.0.0.1, the
  admin web screens). Nothing is `live`. No speech model, Telegram bot, token or network service was used. No model
  provider is called (R-89).
- **Local runs** (Windows 11, Python 3.12.7, Node 24.13.1, Playwright 1.63.0 with Chromium;
  `QMS_TEMP_ROOT=D:\QMS-OS-TEMP`, `PLAYWRIGHT_BROWSERS_PATH=D:\QMS-OS-TEMP\ms-playwright`, `QMS_E2E_PYTHON` the
  project's virtual environment): see *Local results*.
- **CI:** read with the authenticated `gh` CLI (`gh run view --json jobs` for job conclusions; `gh run view --log
  --job` for the summary line of each test job's log). CI runs pytest with `-q`, so its logs give pass and skip counts,
  not a per-test list; per-test results are from the local runs (as R-102).

### Pull requests and CI runs

Read 2026-12-12 with `gh pr view`, `gh run view --json headSha,event,attempt,conclusion,jobs` and `gh run list
--branch main`. "All eight" means `test`, `test-py311`, `lint`, `types`, `postgres`, `secret-scan`, `frontend` and
`e2e`, each `success`, on attempt 1.

| Pull request | Slice (ADR 0010) | Decisions Accepted with it | Merge commit | Pull request run (head) | `main` run (shown as) |
|---|---|---|---|---|---|
| #59 | 1: voice event contract, voice originals, `simulated` recogniser | R-115 | `84b44ac` | 48582009174 (`720ea1a`), all eight | 48589489417 (#127), all eight |
| #60 | 2: transcript confirmation, correction and provenance | R-116 | `cf1f4ba` | 48698394140 (`c101ab7`), all eight | 48699284620 (#129), all eight |
| #61 | 3: voice answer, `simulated` synthesiser, numerical consistency, audio outage | R-117 | `12dc6c7` | 48718583939 (`6fa8d68`), all eight | 48720185919 (#131), all eight |
| #62 | 4: read-it and explain | R-118 | `93507a0` | 48751731569 (`3598ea8`), all eight | 48754618678 (#133), all eight |
| #63 | 5: reboot recovery; commit before response | R-119, R-120 | `8fbaa57` | 48774578126 (`ceaaa0d`), all eight | 48776236882 (#135), all eight |
| #64 | 6: Telegram adapter, `test`, local fake Bot API (after the R-114 review) | R-121 | `7107b35` | 48809158135 (`f4963d3`), all eight | 48813672456 (#137), all eight |
| #65 | 7: read-only record screens and list routes | R-122 | `c1634b8` | 48841742574 (`177550e`), all eight | 48918584390 (#139), all eight |
| #66 | 8: review and approve actions on the record screens | R-123 | `148e532` | 48929205411 (`06190d5`), all eight | 48930263237 (#141), all eight |

Run #141 is on the baseline this branch starts from (the same code; this branch changes documentation, one read-only
script and its test), so it ran every MVP-3 test named below at job level. Its test-job summary lines (from `gh run
view 48930263237 --log --job`):

| Job | Summary line |
|---|---|
| `test` | `1326 passed, 38 skipped, 1 warning in 263.75s` |
| `test-py311` | `1326 passed, 38 skipped, 1 warning in 228.93s` |
| `postgres` | `1945 passed, 1 skipped, 1 warning in 818.87s` |
| `frontend` | `Test Files 11 passed (11)`, `Tests 122 passed (122)` |
| `e2e` | `15 passed (2.3m)` |

CI skips one test more than the local Windows runs on SQLite, and the `postgres` job skips one that the local
PostgreSQL `full` run does not (see *Local results*). The counts match the Windows-only test
`tests/test_evidence.py::test_rename_publish_never_replaces_on_windows`, identified by name for MVP-2 in
`docs/MVP2-EXIT.md`; for run #141 the skipped test is **not identified by name** (CI's per-test list is not read).

## Exit criteria

Test files are under `apps/api/tests/`. Every module named here also runs whole on PostgreSQL in
`scripts\run-pg-tests.bat full` and in CI job `postgres` (`QMS_TEST_FULL_SUITE_ON_POSTGRES=1`); the tests that
`tests/test_postgres.py` imports run in the marker run too. `test_voice_restart_pg.py` has marker `postgres` and is
skipped on SQLite. V-cases are ADR 0010's voice golden cases; G-cases are ADR 0009's golden questions.

| Criterion (line 164) | Mark | Voice cases | Tests | Introduced in | Not verified, or the accepted gap |
|---|---|---|---|---|---|
| "spoken/typed numerical consistency" | **Met**, as R-110 A reads it (the text sent to the `simulated` synthesiser equals the checked spoken summary byte for byte, with its SHA-256 recorded; the summary's numbers are checked against the written response, R-91) | V1 to V5, V10 | `test_voice_answers.py::test_v1_to_v4_give_the_same_written_response_as_the_typed_question` (G1, G5, G10, G11), `test_v5_corrected_by_the_speaker_is_answered_from_the_corrected_words_as_g16`, `test_the_text_sent_to_synthesis_equals_the_checked_spoken_summary_byte_for_byte`, `test_a_spoken_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken`, `test_mutation_removing_the_r91_check_is_caught`, `test_speech_that_is_not_the_checked_summary_byte_for_byte_is_held`, `test_mutation_removing_the_byte_equality_check_is_caught`, `test_the_cross_role_case_is_filtered_as_for_typed_questions`, `test_a_failing_tts_health_gives_the_written_response_with_a_speech_unavailable_status`; `test_voice.py::test_the_misrecognised_number_is_kept_as_recognised_with_its_low_confidence`; `test_voice_transcripts.py::test_the_clarification_rules_find_numbers_dates_amounts_names_and_approval_words`, `test_a_word_heard_with_low_confidence_is_asked_about`; `test_simulator.py::test_the_consistency_rules`, `test_mutation_removing_the_consistency_check_is_caught` (MVP-2, R-91) | #61 (`12dc6c7`); transcripts #60 (`cf1f4ba`); recogniser #59 (`84b44ac`); the R-91 check #54 (MVP-2) | **Accepted gap (R-110 A; R-105 B, R-106 B):** no audio is synthesised or recognised; "spoken" is the exact text handed to the `simulated` synthesiser, not sound. A round trip (synthesise, recognise, compare numbers) is R-110 option B, a benchmark item after a real recogniser and synthesiser (R-105 A, R-106 A). The check's limits are unchanged: English digits, number words up to simple compounds, ISO dates and month names next to a number (R-100, R-110) |
| "read-it mode" | **Met**, as R-109 A reads it (explicit commands only; read it sends the selected written text verbatim; explain gives the separately composed template summary, checked by R-91) | V8, V9 (and V10 for the outage) | `test_voice_read_it.py::test_read_it_sends_exactly_the_written_response_to_synthesis_verbatim`, `test_read_it_with_a_citation_number_sends_that_quoted_passage_with_its_citation`, `test_read_it_and_explain_are_only_on_the_explicit_command`, `test_free_text_containing_read_it_is_answered_as_a_question_not_read`, `test_mutation_taking_free_text_as_a_read_it_request_is_caught`, `test_explain_returns_the_template_summary_which_passes_the_consistency_check`, `test_an_explain_summary_contradicting_the_written_response_is_held_and_nothing_is_spoken`, `test_mutation_removing_the_consistency_check_from_explain_is_caught`, `test_speech_that_is_not_the_selected_text_byte_for_byte_is_held`, `test_mutation_removing_the_byte_equality_check_from_the_commands_is_caught`, `test_an_audio_outage_gives_the_text_with_a_speech_unavailable_status`, `test_read_it_and_explain_change_no_approval_state_and_write_only_audit_events` | #62 (`93507a0`) | **Accepted gap (R-109 A, its known limit):** without a model (R-89), "explain" is the template summary composed again, not freshly worded each time (specification section 8: "provide fresh explanation"); a model-written explanation waits for R-25, R-27 and the benchmark thresholds. No audio is produced (R-106 B). Through the Telegram adapter, read it and explain are reached with the CLI's `--channel telegram-test` on the voice commands, not as Telegram messages (R-121) |
| "reboot recovery" | **Met**, as R-111 A reads it (the API server as a separate process on PostgreSQL, stopped abruptly and started again at the two points in ADR 0010 (g)) | V7, V11 | `test_voice_restart_pg.py::test_v11_a_pending_transcript_survives_a_restart_and_confirming_it_answers_as_v1`, `test_a_stored_response_not_fetched_survives_a_restart_and_the_replay_gives_it_with_no_second_work_item`, `test_a_down_recogniser_or_synthesiser_shows_a_degraded_state_after_a_restart` (PostgreSQL only); `test_voice_recovery.py::test_the_status_route_shows_each_adapter_up_or_down_and_the_effects`, `test_a_repeated_update_gets_its_stored_receipt_while_the_recogniser_is_down`, `test_pending_work_can_still_be_decided_and_answered_while_both_adapters_are_down`, `test_mutation_skipping_the_recognisers_health_check_is_caught`; `test_commit_before_response.py::test_a_write_is_committed_before_its_response_starts`, `test_a_refusal_is_committed_and_an_error_rolled_back_before_the_response_starts` (R-120); `test_voice.py::test_a_repeated_update_id_gives_one_event_and_one_work_item`; `test_telegram_adapter.py::test_an_update_delivered_again_after_a_restart_gives_one_work_item_and_the_same_reply`, `test_a_failed_send_leaves_the_update_unacknowledged_and_the_next_poll_replays_it` | #63 (`8fbaa57`); replay #59; Telegram #64 (`7107b35`) | **Accepted gap (R-111 A):** a host reboot is not verified; option B, a manual host reboot drill recorded in a runbook, stays not verified until the Admin runs it. The restart is of the API process only; not verified (R-119): a stop in the middle of a transaction, a host reboot or power loss, the evidence store's flush to disk across a power loss, and a restart of the PostgreSQL service itself. The degraded state is the `simulated` providers' outage switch (`QMS_SIMULATED_SPEECH_OUTAGE`), not a real provider failing |

Two more checks the exit leans on, from ADR 0010 and R-108:
- **No transcript, Telegram message or agent output approves anything** (R-108 A, V6):
  `test_voice_transcripts.py::test_a_spoken_approve_changes_no_approval_state`,
  `test_the_voice_modules_import_no_approval_service`; `test_voice_answers.py::test_answering_a_spoken_approve_changes_no_approval_state`;
  `test_telegram_adapter.py::test_a_telegram_message_saying_approve_changes_no_approval_state`;
  `test_voice_read_it.py::test_read_it_and_explain_change_no_approval_state_and_write_only_audit_events`.
- **Nothing is answered from an unverified transcript** (R-108 A):
  `test_voice_transcripts.py::test_nothing_is_answered_from_an_unverified_transcript`,
  `test_a_mutant_that_answers_the_latest_transcript_whatever_its_status_is_caught`;
  `test_voice_answers.py::test_an_unverified_transcript_is_not_answered`.

## Scope items

| Scope item (line 164) | Mark | Evidence | Not verified, or the accepted gap |
|---|---|---|---|
| "Telegram voice" | **Met as `simulated` and `test` only; live Telegram an accepted gap (R-104 B)** | The `simulated` voice channel: `POST /api/v1/simulator/voice` and the CLI (`test_voice.py`, #59). The Telegram adapter in mode `test` against the local fake Bot API (`test_telegram_adapter.py`, #64): `test_a_voice_update_is_received_unverified_and_its_receipt_comes_back`, `test_a_telegram_voice_message_is_answered_only_after_its_speaker_confirms_it`, `test_only_a_direct_message_from_an_enrolled_numeric_id_is_accepted`, `test_the_display_name_is_never_read`, `test_every_connection_is_to_127_0_0_1_and_checked_before_the_request`, `test_mutation_skipping_the_peer_check_is_caught`, `test_the_adapter_has_no_token_and_reads_none` | No live bot, token or connection to Telegram; nothing starts the adapter's polling outside the tests (R-121). A Telegram voice message is decided, answered, read or explained only through the CLI with `--channel telegram-test`, and its answer is not sent back to Telegram (R-121). The Telegram Bot API terms, voice notes as files and outbound-only polling are not verified (C-110). The voice format `audio/ogg` is named in R-115; there is no audio decoder (R-107 A) |
| "using Digital-Secretary pattern" | **Met as a reviewed reference (R-114 A)** | `docs/UPSTREAMS.md`, *Digital-Secretary review*: the Digital-Secretary repository read at `7cf6701e` through the Admin's read access on 2026-12-11, licence MIT, patterns reused or not reused listed with reasons; nothing copied (C-109) | Read from its files, not run. Its own speech dependencies (a local recogniser and edge-tts) are not used here: edge-tts sends text to a Microsoft online service (C-108) and stays as R-20 decided |
| "local ASR/TTS" | **Accepted gap: interfaces and `simulated` providers only (R-105 B, R-106 B)**, as ADR 0010's *Consequences* requires this file to say plainly | `qms_os/providers/speech.py`: the recogniser and synthesiser contracts and the `simulated` `sim-asr` and `sim-tts` (`test_voice.py::test_speech_registries_refuse_every_recogniser_that_is_not_simulated`, `test_voice_answers.py::test_the_speech_registry_refuses_a_synthesiser_that_is_not_simulated`, `test_the_simulated_synthesiser_records_the_exact_text_and_returns_a_placeholder_hash`) | **No local speech model is installed, measured or run.** No candidate is named, no `docs/UPSTREAMS.md` entry exists for one and no B8 run has a result (`docs/BENCHMARK-PLAN.md`). A local model is a model call: it needs R-25 (two-admin approval of widening provider changes), R-27 and the B8 thresholds first |
| "two-dimensional answer (full text + brief spoken explanation)" | **Met** | The `DualPayloadAgentResponse` with a separately composed `spoken_summary` (ADR 0009 (e), R-90) and the optional `speech` block (R-117): `test_voice_answers.py::test_v1_to_v4_give_the_same_written_response_as_the_typed_question`, `test_the_speech_block_is_optional_and_text_responses_are_unchanged`, `test_the_text_sent_to_synthesis_equals_the_checked_spoken_summary_byte_for_byte`; through Telegram, the written response comes back in parts that join to it (`test_telegram_adapter.py::test_a_long_written_response_comes_back_in_parts_that_join_to_it`), and a held answer sends a fixed notice and no answer text (`test_a_held_answer_sends_a_fixed_notice_and_no_answer_text`) | The spoken explanation is the template summary (R-89, R-109); no audio is sent to a person. Through the Telegram adapter, a typed message's written response is sent back; a voice message gets its unverified receipt back, and its answer is not sent to Telegram in MVP-3 (R-121) |
| "human correction and provenance" | **Met (R-108 A)** | `test_voice_transcripts.py` (#60): `test_a_correction_is_a_new_immutable_version_linked_to_the_audio_hash_and_the_corrector`, `test_only_the_speaker_may_view_confirm_or_correct`, `test_every_transcript_view_carries_the_unverified_label_until_confirmed`, `test_confirmation_needs_every_clarification_item_acknowledged_and_nothing_else`, `test_a_decision_on_another_version_or_text_than_the_one_shown_is_refused`; voice originals by hash: `test_voice.py::test_a_voice_event_stores_its_synthetic_original_by_hash`, `test_refused_types_and_sizes_are_refused_before_anything_is_stored`, `test_voice_rows_refuse_changes_and_deletion_in_the_database` | The speaker confirms every transcript (no confidence threshold, R-108 A). Synthetic recordings only; retention of real recordings is not decided (Production-2). The database triggers do not stop TRUNCATE or DROP by a database owner (R-52) |

**Not exit items, in the plan:** slices 7 and 8, the admin web record screens and their review and approve actions
(R-112, R-122, R-123; `test_record_lists.py`, `test_record_actions.py`, `apps/admin-web/src/records.test.tsx`,
`apps/admin-web/src/recordActions.test.tsx`, `apps/admin-web/e2e/records.spec.ts`,
`apps/admin-web/e2e/recordActions.spec.ts`), merged with pull requests #65 and #66; slice 9, the WeKnora spike,
deferred by the Admin (above). WeKnora's retrieval and ACL features are still not verified (C-100).

## Local results

Run 2026-12-12 on this branch at `6232bde`, one gate after another, against the local PostgreSQL 17.11 container for
the PostgreSQL runs. Each line is the command's own summary.

| Gate | Command | Result |
|---|---|---|
| ruff, mypy, image digest check | `scripts\run-lint.bat` | At `6232bde`: **ruff failed**, one finding (E501, a docstring line of 122 characters in the new test `test_the_claims_register_scans_the_mvp3_exit_document`); mypy `Success: no issues found in 115 source files`; image digest check `3 scanned in 2 files, 0 baselined, 0 problems`. The docstring was rewrapped (no other change) and the rerun gave `All checks passed!`, mypy and the digest check as before |
| Tests on SQLite | `scripts\run-tests.bat` | `1328 passed, 37 skipped, 1 warning in 760.62s` |
| PostgreSQL marker | `scripts\run-pg-tests.bat` (with `-rA`) | `585 passed, 1362 deselected, 1 warning in 813.33s`; the five cases in `test_voice_restart_pg.py` each `PASSED` (the V11 pending transcript, the stored response not fetched, and the degraded state for recognition down, synthesis down, and both down) |
| PostgreSQL full | `scripts\run-pg-tests.bat full` | `1947 passed, 1 warning in 2231.18s` (nothing skipped) |
| Admin web lint | `pnpm lint` | ESLint, no findings |
| Admin web typecheck | `pnpm typecheck` | `tsc --noEmit`, no errors |
| Admin web component tests | `pnpm test` | `Test Files 11 passed (11)`, `Tests 122 passed (122)` |
| Admin web build | `pnpm build` | built (`dist/assets/index-BHYQ-Ke4.js`, 276.00 kB) |
| Browser tests | `pnpm e2e` | `15 passed (4.3m)` |

The local counts are run #141's plus the one test this branch adds (SQLite 1328 + 37 = 1365 = 1326 + 38 + 1; PostgreSQL
full 1947 = 1945 + 1 + 1). The new test was hand-mutated three ways (its C-109 citation removed; the header mention
removed; `MVP3-EXIT.md` removed from the register's files and every anchor), each caught by one failure, and passes
restored. Between `6232bde` and the head of this pull request only documentation and that docstring's line wrap change.

## Not verified and still owed

Grouped as proposed by Claude Code; the Admin decides each group. Sources: `docs/HANDOFF.md` (*Not verified*, *Open
decisions*), `docs/UPSTREAMS.md` (*Claims register*), `docs/DECISIONS.md`, `docs/BENCHMARK-PLAN.md`, ADR 0010
(*Carried prerequisites*).

### Blocks the MVP-3 exit

None found by this review: each exit criterion has tests that pass locally (SQLite and PostgreSQL) and whose jobs pass
in CI. Items the Admin may still want to treat as blocking (Claude Code does not decide this):
- "Local ASR/TTS" is met as interfaces and `simulated` providers only; no local speech model has run.
- "Telegram voice" is met as a `simulated` channel and a `test` adapter; no live Telegram.
- Reboot recovery is shown by restarting the API process, not by rebooting the host (R-111 B not run).
- CI's per-test list is not read; per-test results are local only.

### Accepted for MVP-3 (by an Accepted decision or a recorded design limit)

- `simulated` recogniser and synthesiser (R-105 B, R-106 B); no audio decoder (R-107 A); synthetic recordings only.
- The speaker confirms every transcript; a spoken or typed "approve" is never an approval (R-108 A).
- Explicit read-it and explain commands only; explain is the template (R-109 A).
- Byte equality of the text sent to synthesis, no round trip (R-110 A).
- The API-process restart as the recovery evidence (R-111 A).
- The Telegram adapter in mode `test` only, never started outside the tests (R-104 B, R-121).
- The record screens add no authority; the refusal codes shown come from the server (R-122, R-123).

### Still owed by the Admin

| Before | Owed by the Admin | Decision |
|---|---|---|
| Slice 9, the WeKnora spike | The AGPL-3.0 judgement (ParadeDB, EbookLib) for a local, unmodified evaluation; approval of the exact image list and pulls (after Claude Code re-pins WeKnora and re-reads the images, digests and licences) | R-16, R-113; deferred by the Admin 2026-12-12 |
| Any local speech model (R-105 A, R-106 A) | A named candidate; the B8 thresholds (`docs/BENCHMARK-PLAN.md` open items 1, 4, 5 and 12); two-admin approval of widening provider changes; Ollama cloud features off if Ollama is used | R-25, R-27 |
| Live Telegram | The Telegram terms read (C-110); token storage outside the repository; authorisation of the exact bot | a later decision (ADR 0010, *Carried prerequisites*) |
| Any real document or recording | The object-store product; approved data classes; named owners; retention of real recordings | R-15; ROADMAP *Later stages*; R-4; Production-2 |
| Any real audio | Whether to add an audio decoder (new dependency parsing untrusted audio; security-relevant) | R-107 (a separate decision) |
| The host reboot evidence | Run the manual host reboot drill (R-111 B), if wanted | R-111 |
| The MVP-3 declaration | Decide R-124 (merging this file's pull request accepts it as proposed) | R-124 |
| Branch clean-up | The proposal in `docs/HANDOFF.md`, *Open decisions*; nothing has been deleted | — |

### Needed for later stages

- MVP-4: read-only fixture mail, then one authorised live provider; isolated agent-memory banks and knowledge sync;
  the corrective-action and customer-complaint flow (ROADMAP *Later stages*).
- The chat simulator screen (ADR 0010, *Scope*: not proposed for MVP-3) and proposal forms (R-112 option C).
- A confidence threshold for transcripts (R-108 options B or C), only after a measured recogniser.

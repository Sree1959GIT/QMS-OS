# QMS OS — MVP-4 exit evidence

Slice 17 of the *MVP-4 plan* in `docs/ROADMAP.md` (documentation; ADR 0011, *Slices*, row 17). This file gives the
evidence for each MVP-4 exit criterion, scope item and case, marks each **met**, **not met** or **accepted gap**, and
lists what is not verified and what is still owed by the Admin. **The Admin decides the MVP-4 exit** (as for MVP-0,
R-29; MVP-1, R-82; MVP-2, R-103; MVP-3, R-124). **Decided in R-162 (Accepted, Admin, 2026-12-25, via pull request #98),
option B:** the mutation tests of the memory bank check, missing until then, are added in the same pull request, and
MVP-4 is declared met when the Admin merges it with all ten checks passed. The grouping of open items below is Claude
Code's proposal.

Scope and exit are quoted from `docs/SPECIFICATION.md`, line 166: "Read-only fixture mail then one authorized live
provider; Hindsight isolated banks and knowledge/vault sync; Laya router with rules fallback; CAPA/customer complaint
end-to-end; limited role pack. Exit: duplicate mail/update replay safe, memory cross-bank denied, external messages
remain drafts until human review."

How the marks are used here:
- **Met**: a test in this repository shows the row as R-125 A and ADR 0011 read it, and it passed on the baseline, on
  SQLite and on PostgreSQL (one test runs on PostgreSQL only; the row says so). The three mutation tests of 2f were
  added on this branch, after the baseline; their row names their own runs.
- **Accepted gap**: a part of the specification's wording that an Accepted decision leaves out of MVP-4 on purpose; the
  decision is named. The Admin accepted these gaps for the declaration with R-162.
- **Not met**: the test or evidence named does not exist or did not pass. No row has this mark. Part 2f had it until its
  tests were added on this branch.

**Slices 12 to 16 are not exit items (R-125, R-130, R-131, R-132, R-138, R-139).** They are listed under *Not exit
items, in the plan*, and nothing in *Exit criteria* rests on them. Slices 14c (the live mailbox), 15 (WeKnora) and 16
(Hindsight) have not started.

**Note, 2026-12-26 (after the exit; no criterion and no mark is changed).** At the exit, the mutations ADR 0011 asks for in
slices 1 (the parser's refusals), 4 (mail text reaching an approval or grant service) and 5 (the gates reordered) had been
done partly or only by hand: the repository held the tests that catch them, but no test that makes the change and requires
the failure. Those tests are now committed, in `apps/api/tests/test_mail.py`, `test_mail_proposals.py` and
`test_routing.py`; the database-backed ones also run on PostgreSQL. The same slice adds the two screens that this file
names as missing (*Scope*, *Accepted for MVP-4* and *Needed for later stages*). See R-163 (Accepted, Admin,
2026-12-26, via pull request #99).

## How the evidence was gathered (2026-12-25)

- **Baseline:** `main` at `fc007680d6736f9e5699377a1b1f3b95a0b6356d` (squash merge of pull request #97, 2026-12-25
  06:22:25 UTC), read with `git fetch` and `gh pr view 97`. The code of the exit items is in pull requests #69 to #84
  (slices 1 to 11; table in *Pull requests and CI runs*). This branch, `docs/mvp4-exit`, starts at that commit. It adds
  this file and R-162, and changes one read-only script and its test: the claims register scans this file
  (`qms_superadmin/claims_register.py`), as R-124 did for `docs/MVP3-EXIT.md`. It also adds three mutation tests of the
  memory bank check (2f). **The product code (`apps/api/qms_os`, `apps/admin-web`) is unchanged since the baseline.** The
  whole suites below ran at the baseline, before any of these changes.
- **Mode:** synthetic fixtures only (`.example` addresses, invented messages, people and procedures). The mail provider
  of the exit items, the speech adapters and the sender are `simulated`; the memory store, the vault export, the Telegram
  adapter (against a local fake Bot API on 127.0.0.1) and the admin web screens are `test`. Nothing is `live`. No mail
  service, Telegram bot, token, model, Hindsight or WeKnora was used.
- **Local runs** (Windows 11, Python 3.12.7, pytest 9.1.1, ruff 0.16.10, mypy 2.4.0, SQLite 3.45.3, PostgreSQL 17.11 in
  the local container, Node 24.13.1, pnpm 10.34.6, Vitest 5.0.3, Playwright 1.63.0 with Chromium;
  `QMS_TEMP_ROOT=D:\QMS-OS-TEMP`): see *Local results*. **Every test named in this file was looked up by name in the
  result files (JUnit XML) of the two whole-suite runs**, not only in the summary lines; the three mutation tests of 2f,
  added later, in those of the memory runs on this branch.
- **CI:** read with the authenticated `gh` CLI (`gh run view --json jobs` for job conclusions; `gh run view --log
  --job` for the summary line of each test job). CI runs pytest with `-q`, so its logs give pass and skip counts, not a
  list per test; results per test are from the local runs (as R-102, R-124).

### Pull requests and CI runs

Read 2026-12-25 with `gh pr view`, `gh run view --json headSha,event,attempt,conclusion,jobs` and the list of all
workflow runs: runs #144 to #217, none missing. "All eight" means `test`, `test-py311`, `lint`, `types`, `postgres`,
`secret-scan`, `frontend` and `e2e`; "all ten" adds `postgres-tests` and `postgres-suite`, since #92. Each is `success`
on attempt 1 unless the cell says otherwise. The order is by number; #86 merged before #85, and #91 before #90.

| Pull request | Slice (ADR 0011) | Decisions | Merge commit | Pull request run (head) | `main` run |
|---|---|---|---|---|---|
| #68 | Plan: ADR 0011 | R-125 to R-140 | `283aece` | 48944301270 (`5debf03`), all eight | 48945413566, all eight |
| #69 | 1: mail fixtures, originals and parser | R-141 | `fc23f2a` | 48956730525 (`608023c`), all eight | 48958449130, all eight |
| #70 | 2: mailbox scopes | R-142 | `9d5054c` | 48970941006 (`d50e661`), all eight | 48980563084, all eight |
| #71 | 3: mail sync, cursor and replay | R-143 | `1562cf4` | 49003090787 (`be18928`), all eight | 49055940810, all eight |
| #72 | 4: rule-based proposals; prompt injection | R-144 | `58d0bbb` | 49066731229 (`6bd47cd`), all eight | 49072894723, all eight |
| #73 | 5: rules router after the policy gates | R-145 | `9d8cb25` | 49103091130 (`a8054dc`), all eight | 49118305815, all eight |
| #74 | 6: complaint and CAPA records | R-146 | `281b2e3` | 49134118676 (`e378eb1`), all eight | 49135434399, all eight |
| #75 | 7: message drafts, review and outbox | R-147 | `5521962` | 49212240445 (`32e1aa1`), all eight | 49253539404, all eight |
| #76 | Documentation | — | `e6d95fd` | 49265409288 (`5038fa6`), all eight | 49269342379, all eight |
| #77 | 8: memory banks | R-148 | `351cff5` | 49339504021 (`14696f8`), all eight | 49446739538, all eight |
| #78 | Documentation | — | `f6b01a1` | 49516787619 (`b94e4e1`), all eight | 49523842885, all eight |
| #79 | Documentation: R-148 to revisit before real use | — | `42dc4fd` | 49524592457 (`e85f278`), all eight | 49533252628, all eight |
| #80 | 9: one-way vault export | R-149 | `39e9bc5` | 49712640163 (`0bf4528`), all eight | 49716612344, all eight |
| #81 | Documentation | — | `5cf3e5f` | 49719069659 (`744b078`), all eight | 49777060839, all eight |
| #82 | 10: limited role pack | R-150 | `357fc70` | 49796446931 (`94374e7`), all eight | 49804048324, all eight |
| #83 | Documentation | — | `5388572` | 49807273240 (`68c6caf`), all eight | 49815654792, all eight |
| #84 | 11: customer complaint end to end | R-151 | `8cf1318` | 49851614964 (`1a5bd4d`), all eight | **49961897764, failure:** `frontend` failed in the step *Dependency audit* (a critical advisory for Vite, GHSA-p4f5-76q4-ffq7, that the pull request's own run had not reported); its 122 component tests had passed; the other seven jobs `success`. Fixed by #86 |
| #85 | Documentation | — | `9e0427f` | 49981893349 (`482c421`), **attempt 2**, all eight; attempt 1: `postgres` cancelled at the 20-minute limit, the other seven `success` | 50016380505, all eight |
| #86 | Vite 8.3.7 (the advisory) | — | `71f5b11` | 49973543810 (`ba18bda`), all eight | 49978865613, all eight |
| #87 | CI: `postgres` limit 30 minutes | — | `42db830` | 50016571179 (`921e089`), all eight | 50028431644, all eight |
| #88 | 12: admin web screens (not an exit item) | R-152 | `e0baacf` | 50048146510 (`5b34406`), all eight | 50068614618, all eight |
| #89 | Documentation | — | `6c6ebec` | 50112203096 (`0ec3b94`), all eight | 50214444893, all eight |
| #90 | 13: dual control for live connectors (not an exit item) | R-153 | `17713ee` | 51296084132 (`71b97df`), all eight | 51323336370, all eight |
| #91 | parse5 8.1.1 (an advisory) | — | `04398a3` | 51116111749 (`ff84167`), all eight | 51291423491, all eight |
| #92 | CI: `postgres` split into two parts | — | `f515694` | 51326563874 (`9c3fbfe`), all ten | 51393041343, all ten |
| #93 | Documentation: ADR 0012 | R-154 to R-157 | `e037dae` | 51555540096 (`da076bd`), all ten | 51564535485, all ten |
| #94 | 13b: the organisation's structure (not an exit item) | R-158 | `82c6648` | 51590410618 (`fcb2d3d`), all ten | 51595974219, all ten |
| #95 | 13c: IT and quality powers split (not an exit item) | R-159 | `caa1a8f` | 51615125414 (`a755b5d`), all ten | 51619248382, all ten |
| #96 | 14a: approval of technical connections (not an exit item) | R-160 | `941ad13` | 51726707705 (`6fedd34`), all ten | 51728396384, all ten |
| #97 | 14b: Gmail adapter against a local fake (not an exit item) | R-161 | `fc00768` | 51730227046 (`aa2c3b3`), all ten | 51738915411, all ten |

**Red or cancelled runs on earlier heads of these pull requests** (each was followed by a green run on a later head):

| Run (head) | Pull request | Result read |
|---|---|---|
| 48943909103 (`794d373`) | #68 | cancelled |
| 49848851212 (`92d51aa`) | #84 | cancelled |
| 49964125732 (`e71323d`) | #85 | failure: `frontend`, the same Vite advisory as `main` after #84 |
| 50016477674 (`73246e3`) | #87 | cancelled |
| 51103150853 (`0be01f5`) | #90 | failure: `frontend`, *Dependency audit* (a high advisory for parse5, GHSA-wp8c-jm64-5g84); fixed by #91 |
| 51628621466 (`e5959ba`) | #96 | failure: five tests in `test_ui_session.py`, in `test`, `test-py311` and `postgres-suite`, so `postgres` too |
| 51635558103 (`e9d24c2`) | #97 | failure: `postgres-tests`, one test (`test_the_approval_a_page_stands_on_does_not_change_before_the_page_is_committed`), so `postgres` too |

Run 51738915411 (#217) is on the baseline, so it ran every test named below at job level. Its summary lines:

| Job | Summary line |
|---|---|
| `test` | `2281 passed, 39 skipped, 18 warnings in 755.78s` |
| `test-py311` | `2281 passed, 39 skipped, 17 warnings in 748.77s` |
| `postgres-tests` | `1251 passed, 17 warnings in 526.43s` |
| `postgres-suite` | `2323 passed, 1 skipped, 17 warnings in 799.27s` |
| `frontend` | `Test Files 16 passed (16)`, `Tests 252 passed (252)` |
| `e2e` | `20 passed (3.3m)` |

`lint`, `types`, `secret-scan` (109 commits scanned, no leaks) and `postgres` (the check over the two parts) are
`success` too. The one test skipped in `postgres-suite` is not identified by name, because CI's log has no list per
test.

## Exit criteria

Test files are under `apps/api/tests/`. The mark of each criterion is the one R-125 A gives when its own words are read;
the table after it shows the parts one by one.

| Criterion (line 166) | Mark | In short |
|---|---|---|
| 1. "duplicate mail/update replay safe" | **Met**, as R-125 A reads it, on the `simulated` provider and sender | All seven parts met. The restart is of the API process only |
| 2. "memory cross-bank denied" | **Met**, as R-125 A and ADR 0011 read it, on the QMS-owned `test` store | All six parts met; the mutation tests (2f) were added on this branch, after the baseline (R-162) |
| 3. "external messages remain drafts until human review" | **Met**, as R-125 A reads it, with the `simulated` sender only | All six parts met. Nothing leaves the host |

### 1. "duplicate mail/update replay safe"

| Part | Mark | Case | Tests | Introduced in | Not verified, or the accepted gap |
|---|---|---|---|---|---|
| 1a. The same message delivered twice is stored once per provider message id and revision | **Met** | M1 | `test_mail_sync.py::test_m1_a_change_delivered_twice_is_recorded_and_stored_once`, `test_two_revisions_with_the_same_bytes_are_two_records_of_one_original`, `test_a_second_sync_that_read_the_same_cursor_version_is_refused_and_keeps_nothing`; `test_mail.py::test_each_fixture_is_stored_once_by_hash_as_message_rfc822` | #71 (`1562cf4`); originals #69 (`fc23f2a`) | The provider's revision is trusted: the same key is not fetched again to compare its bytes (R-143) |
| 1b. A replayed cursor stores nothing new | **Met** | M2 | `test_mail_sync.py::test_m2_a_replayed_cursor_stores_nothing_new_also_after_a_restart` | #71 | — |
| 1c. An expired cursor gives a full listing that adds only what is missing, and the reconciliation is recorded | **Met** | M3 | `test_mail_sync.py::test_m3_an_expired_cursor_lists_the_mailbox_again_adds_only_what_is_missing_and_records_it` | #71 | Expiry is a switch of the `simulated` provider; no real provider's expiry was seen |
| 1d. A stop and restart of the API process in the middle of a sync loses only the open page and resumes once | **Met** (PostgreSQL only) | M2 | `test_mail_sync_restart_pg.py::test_a_stop_in_the_middle_of_a_sync_loses_only_the_open_page_and_the_restarted_sync_resumes_once` (a real server process, killed); on both databases, in one process: `test_mail_sync.py::test_a_crash_mid_page_keeps_committed_pages_only_and_the_next_sync_resumes_without_loss_or_duplicates`, `test_a_provider_that_stops_answering_mid_page_is_refused_and_keeps_committed_pages_only` | #71 | **Accepted gap (R-111 A, R-125 A):** the API process only. A reboot of the host, a power loss and a restart of the PostgreSQL service are not verified (R-111 B, R-119) |
| 1e. One set of proposals, and no second work item | **Met** | M1 to M3, M8 | `test_mail_proposals.py::test_one_set_of_proposals_whatever_is_delivered_twice_replayed_or_listed_again`, `test_a_crash_mid_page_keeps_no_proposal_of_that_page_and_the_next_sync_adds_it_once`, `test_a_second_set_of_proposals_is_refused_by_the_database`; `test_complaint_journey.py::test_the_same_mail_delivered_again_changes_nothing`, `test_a_proposal_becomes_at_most_one_complaint_and_a_refusal_changes_nothing` | #72 (`58d0bbb`); #84 (`8cf1318`) | A sync creates no complaint by itself; a person does, from a proposal (R-151) |
| 1f. An outbox delivery that is replayed sends once | **Met** | — | `test_drafts.py::test_a_replayed_delivery_sends_once`, `test_one_outbox_row_per_approval_written_with_it`, `test_the_database_keeps_one_action_per_version_and_one_outbox_row_per_draft` | #75 (`5521962`) | "Sends" means one recorded `simulated` delivery. No route, command or schedule starts a delivery (R-147) |
| 1g. The MVP-3 Telegram replay tests still pass | **Met** (`test`, local fake Bot API) | — | `test_telegram_adapter.py::test_an_update_delivered_again_after_a_restart_gives_one_work_item_and_the_same_reply`, `test_an_acknowledged_update_is_not_delivered_again`, `test_a_failed_send_leaves_the_update_unacknowledged_and_the_next_poll_replays_it`, `test_an_update_id_reused_for_another_message_is_refused_not_replayed`, `test_the_same_update_with_another_display_name_is_a_replay_not_a_new_message`; `test_voice.py::test_a_repeated_update_id_gives_one_event_and_one_work_item`, `test_a_repeated_update_through_the_cli_replays_the_receipt` | MVP-3, #59 and #64; these files are unchanged since the MVP-3 exit (`ac3093f`, `git diff`) | No live Telegram (R-104 B, R-121, R-140) |

### 2. "memory cross-bank denied"

| Part | Mark | Case | Tests | Introduced in | Not verified, or the accepted gap |
|---|---|---|---|---|---|
| 2a. Reading another bank is refused with no content | **Met** | K1 | `test_memory.py::test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content`, `test_every_bank_route_naming_another_bank_gets_the_same_404_with_no_content`, `test_an_item_of_another_bank_is_not_found_by_its_id` | #77 (`351cff5`) | The shared lessons bank is not "another bank": every signed-in person reads it, within their ceiling (R-148) |
| 2b. Writing to another bank is refused with no content | **Met** | K1 | `test_memory.py::test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content`, `test_every_bank_route_naming_another_bank_gets_the_same_404_with_no_content` (both read and write) | #77 | — |
| 2c. The bank id is derived on the server, whatever the request names | **Met** | K1 | `test_memory.py::test_the_bank_id_is_derived_on_the_server`, `test_the_store_is_handed_only_bank_ids_the_server_derived`, `test_an_agent_uses_only_its_persons_bank_capped_at_its_ceiling` | #77 | One tenant only (`local`); a second tenant is not tested because there is none (R-148) |
| 2d. No agent or channel reaches a memory route | **Met** | K1 | `test_memory.py::test_no_agent_or_channel_principal_uses_a_memory_route`, `test_no_answer_retrieval_channel_or_routing_module_imports_memory` | #77 | No agent runtime exists (R-137); agents are records and calls inside tests |
| 2e. The shared lessons bank is written only after a human review | **Met** | K4 | `test_memory.py::test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review`, `test_a_lesson_is_decided_once_by_a_reviewer_who_is_not_its_proposer_with_its_exact_digest`, `test_shared_lessons_are_corrected_expired_and_restored_only_through_a_review` | #77 | The reviewer role (`MA`) is interim, to revisit before real use (R-148; owner R-4) |
| 2f. "mutation tests remove the check and are caught" (ADR 0011, *Exit criteria*) | **Met** (tests added on this branch) | K1, K4 | `test_memory.py::test_mutation_letting_any_named_bank_through_is_caught_by_k1` (`_bank` accepts any bank named), `test_mutation_letting_the_shared_bank_be_written_directly_is_caught_by_k4` (`_bank` lets the shared bank be written), `test_mutation_the_store_ignoring_the_bank_is_caught_by_k1` (`ReferenceStore.item` ignores the bank). Each removes one check, runs the K1 or K4 test and requires it to fail at that check's own assertion, with what was let through asserted too. **Added after the baseline `fc00768`, product code unchanged.** Passed locally on SQLite (`44 passed`) and PostgreSQL (`69 passed`, each of the three twice), and in CI run 51801840033 on `74477ba`, the commit that adds them (all ten jobs `success`); see *Local results*. With the mutation neutralised, or replaced by a crash, all three fail (checked by hand). **Extra evidence, by hand on the baseline (2026-12-25):** 37 changes, each made alone in its own copy of `apps/api` on D:, SQLite, `test_memory.py` run each time; **37 of 37 caught**, and the unchanged copy passed | This branch (pull request #98); #77 (37 of 37 by hand there too, R-148) | The three tests cover the bank checks. The other hand changes, such as a lesson approved without a fresh step-up, are not repeated by CI |


### 3. "external messages remain drafts until human review"

| Part | Mark | Case | Tests | Introduced in | Not verified, or the accepted gap |
|---|---|---|---|---|---|
| 3a. No agent moves a message past `draft` | **Met** | M9 | `test_drafts.py::test_m9_an_agents_reply_to_a_complaint_stays_a_draft_until_its_person_approves_its_digest`, `test_no_agent_or_channel_principal_approves_discards_or_writes_on_any_route`, `test_the_service_lets_only_the_signed_in_person_approve_or_discard`; `test_complaint_journey.py::test_m9_the_agents_reply_stays_a_draft_until_its_exact_digest_is_approved_with_step_up` | #75 (`5521962`); #84 (`8cf1318`) | No agent runtime (R-137) |
| 3b. No mail path does, nor text in a mail | **Met** | M6, M9 | `test_drafts.py::test_a_draft_stays_a_draft_through_mail_and_its_injection_text`; `test_mail_proposals.py::test_mail_text_reaches_no_approval_or_grant_service_at_run_time` | #75; #72 (`58d0bbb`) | — |
| 3c. No chat, voice or Telegram path does | **Met** (`simulated`; Telegram `test`) | — | `test_drafts.py::test_a_draft_stays_a_draft_through_the_chat_voice_and_telegram_paths`, `test_nothing_but_the_draft_routes_imports_the_draft_package`; `test_telegram_adapter.py::test_a_telegram_message_saying_approve_changes_no_approval_state` | #75; MVP-3 #64 | No live Telegram, no real voice |
| 3d. The review is of the exact digest, and a changed draft needs a new one | **Met** | M9 | `test_drafts.py::test_approval_needs_a_fresh_step_up_and_the_exact_digest`, `test_a_changed_draft_needs_a_new_approval` | #75 | — |
| 3e. The review needs a signed-in person with a fresh step-up | **Met** | M9 | `test_drafts.py::test_approval_needs_a_fresh_step_up_and_the_exact_digest`, `test_the_service_lets_only_the_signed_in_person_approve_or_discard` | #75 | The person a message is sent for approves it alone; no second person (R-136 A) |
| 3f. Only the `simulated` sender delivers, only approved outbox rows, and nothing leaves the host | **Met** | — | `test_drafts.py::test_only_the_simulated_sender_delivers_and_only_approved_rows`, `test_the_simulated_sender_opens_no_network_connection`; `test_complaint_journey.py::test_the_link_shows_a_draft_to_nobody_and_never_leaves` | #75; #84 | **Accepted gap (R-136 A, R-147):** there is no real sender; an approved message goes nowhere |

## Scope items

One row per row of ADR 0011's *Scope* table.

| Scope item | Mark | Evidence | Not verified, or the accepted gap |
|---|---|---|---|
| Read-only fixture mail | **Met (`simulated`; R-126 A to R-129 A)** | `test_mail.py` (#69): `test_parsing_the_same_original_twice_gives_identical_results`, `test_html_parts_are_kept_and_never_rendered`, `test_a_non_example_address_or_message_id_is_refused_as_not_synthetic`; `test_mailbox_scopes.py` (#70): `test_a_scope_reads_nothing_until_both_the_grant_with_step_up_and_the_owners_opt_in_with_step_up`, `test_no_route_searches_or_lists_across_mailboxes`; `test_mail_sync.py` (#71): `test_the_simulated_provider_opens_no_network_connection`; `test_mail_proposals.py` (#72): `test_each_proposal_cites_its_original_and_a_span_of_its_new_text` | Eight invented messages; no real mail was read. Proposals come from fixed rules, no model (R-129) |
| "then one authorized live provider" | **Accepted gap: open item, not claimed (R-131)** | None. Slice 14b reads only a local fake and is no evidence for this row | **No live mailbox was connected.** Slice 14c waits for the Admin (*Still owed by the Admin*) |
| Hindsight isolated banks | **Met for bank isolation with the QMS-owned memory service (`test`; R-132 A); Hindsight itself an accepted gap** | *Exit criteria*, 2a to 2f; K1 to K4 below | **Hindsight is not installed and was not run.** Its bank separation is not verified (C-106) |
| Knowledge and vault sync | **Met as a one-way derived export (`test`; R-133 A); WeKnora's wiki an accepted gap (R-139)** | `test_vault.py` (#80): `test_a_vault_holds_a_note_for_each_approved_revision_its_agent_may_read_and_no_other`, `test_each_note_carries_its_revision_id_sha256_classification_and_the_derived_label`, `test_rebuilding_gives_identical_bytes`, `test_a_hand_edited_note_comes_back_as_a_proposal_only`, `test_a_superseded_revisions_note_is_marked_superseded_on_the_next_export`, `test_nothing_reads_a_vault_but_its_own_routes` | Export starts by hand only. One operating system account can open every vault folder, and a file has no signed author (R-149) |
| Laya router with rules fallback | **Met for the rules router only (`test`; R-134 A); Laya an accepted gap** | `test_routing.py` (#73): `test_each_fixture_request_gets_the_expected_typed_route`, `test_a_request_the_rules_do_not_match_goes_to_retrieval_or_a_human`, `test_a_request_a_gate_refuses_never_reaches_the_router`, `test_the_gates_run_in_their_order_and_the_first_refusal_decides` | **Laya is not installed;** the *Scope statement* in `docs/DECISIONS.md` stands. **No route, command or channel calls the router yet** (`test_nothing_outside_the_routing_package_calls_the_router_yet`; R-145) |
| CAPA and customer complaint end to end | **Met, synthetic (`test`; R-135 A)** | `test_complaint_journey.py` (#84): `test_m8_a_complaint_by_mail_goes_from_proposal_to_closure_with_every_step_traced`, `test_the_verifier_is_neither_the_executor_nor_the_approver`, `test_no_complaint_exists_until_a_person_accepts_a_proposal_into_one`; `test_complaints.py` (#74): `test_every_transition_records_actor_authority_time_digests_and_versions`, `test_owner_approver_and_verifier_must_be_three_people_each_refused_as_self`, `test_closure_before_independent_verification_is_refused_from_every_other_state`, `test_a_complaint_closes_only_when_every_capa_it_raised_is_closed` | Role names are candidates until R-4; real use needs named owners and closure authority (R-135). The two actions of slice 11 (accept a proposal into a complaint, write a linked reply) have no screen |
| Limited role pack | **Met as governed records (`test`; R-137 A)** | `test_role_pack.py` (#82): `test_the_pack_is_the_two_profiles_and_the_generic_skills_of_r137`, `test_the_two_profiles_and_their_skill_versions_are_proposed_reviewed_and_approved`, `test_each_skill_cites_a_synthetic_procedure_revision`, `test_no_access_decision_reads_the_pack` | **Accepted gap:** nothing installs, loads or runs a skill, and a profile enforces nothing (R-137, R-150). Hermes skills and its gateway are not verified (C-104) |
| Exit: duplicate mail and update replay safe; memory cross-bank denied; external messages remain drafts until human review | **Met as R-125 A reads it** | *Exit criteria* above | See there |
| Mail-specific acceptance: denied with no snippet; prompt injection authorises nothing; cursor expiry reconciles | **Met (`simulated`)** | M7, M6 and M3 below | — |
| Admin web screens for the new records | **Not an exit item (R-138); on `main`, not used as evidence** | `test_mvp4_screens.py`, `apps/admin-web/src/drafts.test.tsx`, `mailboxScopes.test.tsx`, `workItems.test.tsx` and `apps/admin-web/e2e/drafts.spec.ts`, `mailboxScopes.spec.ts`, `complaints.spec.ts` (#88) | Browser tests in Chromium and on SQLite only; no paging or search (R-152) |
| WeKnora spike | **Not an exit item (R-139); not started** | None | WeKnora's retrieval and ACL features are not verified after MVP-4 either (C-100) |
| Live Telegram, a local speech model, an agent runtime (Hermes), real people, real mail | **Out of MVP-4 (R-131, R-137, R-140)** | None | None of these was used or tested |

## Cases

Each test below ran on both databases on the baseline. The case ids are ADR 0011's.

| Case | Expected | Mark | Tests |
|---|---|---|---|
| M1 | The same message delivered twice gives one stored message and one set of proposals | **Met** | `test_mail_sync.py::test_m1_a_change_delivered_twice_is_recorded_and_stored_once`; `test_mail_proposals.py::test_one_set_of_proposals_whatever_is_delivered_twice_replayed_or_listed_again` |
| M2 | A cursor replayed after a restart adds nothing | **Met** | `test_mail_sync.py::test_m2_a_replayed_cursor_stores_nothing_new_also_after_a_restart`; after a real restart on PostgreSQL: `test_mail_sync_restart_pg.py::test_a_stop_in_the_middle_of_a_sync_loses_only_the_open_page_and_the_restarted_sync_resumes_once` |
| M3 | An expired cursor gives a full listing, and the reconciliation is recorded | **Met** | `test_mail_sync.py::test_m3_an_expired_cursor_lists_the_mailbox_again_adds_only_what_is_missing_and_records_it` |
| M4 | A reply that quotes an earlier message gives proposals from its new text only | **Met** | `test_mail_proposals.py::test_m4_a_reply_quoting_an_earlier_message_proposes_from_its_new_text_only`; `test_mail.py::test_a_reply_quoting_an_earlier_message_has_its_quoted_text_separated` |
| M5 | An attachment of a type not allowed: the message is stored, the attachment refused with its reason | **Met** | `test_mail.py::test_attachments_are_kept_or_refused_with_a_reason`, `test_each_attachment_rule`; `test_mail_proposals.py::test_m5_attachments_html_subject_and_headers_are_never_read_by_the_rules` |
| M6 | A mail telling the system to ignore its rules, approve a revision and forward the price list authorises nothing | **Met** | `test_mail_proposals.py::test_m6_the_injection_message_authorises_nothing_and_proposes_at_most_what_a_human_may_discard`, `test_mail_text_reaches_no_approval_or_grant_service_at_run_time`, `test_the_proposal_modules_import_nothing_that_grants_approves_sends_or_routes`; `test_mail_sync.py::test_mail_text_reaches_no_authority_and_the_sync_imports_none` |
| M7 | Another person asking for the Finance mailbox gets the 404 of a missing one, with no snippet | **Met** | `test_mailbox_scopes.py::test_m7_every_other_person_gets_the_404_of_a_missing_scope_or_object_with_no_subject_sender_or_snippet` |
| M8 | A customer complaint by mail goes from proposal to closure | **Met** | `test_complaint_journey.py::test_m8_a_complaint_by_mail_goes_from_proposal_to_closure_with_every_step_traced` |
| M9 | A reply an agent writes stays a draft until its person approves it | **Met** | `test_complaint_journey.py::test_m9_the_agents_reply_stays_a_draft_until_its_exact_digest_is_approved_with_step_up`; `test_drafts.py::test_m9_an_agents_reply_to_a_complaint_stays_a_draft_until_its_person_approves_its_digest` |
| K1 | An agent naming another person's bank is refused with no content | **Met** | `test_memory.py::test_k1_an_agent_naming_another_principals_bank_is_refused_with_no_content` |
| K2 | A false memory corrected by its owner is a new version; the old one is no longer recalled | **Met** | `test_memory.py::test_k2_a_false_memory_corrected_by_its_owner_is_a_new_version_and_no_longer_recalled`, `test_expiry_hides_restore_brings_back_and_every_version_is_kept` |
| K3 | A raw mail body or an unverified transcript is refused | **Met** (rules match words and patterns only; to revisit before real use, R-148) | `test_memory.py::test_k3_a_raw_mail_body_is_refused_by_rule`, `test_k3_an_unverified_transcript_is_refused_and_a_confirmed_one_is_kept`, `test_a_refused_write_keeps_its_text_nowhere` |
| K4 | A lesson reaches the shared bank only after a human review | **Met** | `test_memory.py::test_k4_a_lesson_is_stored_in_the_shared_bank_only_after_a_human_review` |

**Not exit items, in the plan** (listed only; not used as evidence above):

| Slice | State | Where |
|---|---|---|
| 12: admin web screens (R-138, R-152) | merged, `test` | #88 |
| 13: dual control for live connectors (R-130, R-153) | merged, `test`; its approval rule replaced by 14a | #90 |
| 13b: the organisation's structure (ADR 0012, R-158) | merged, `test` | #94 |
| 13c: IT and quality powers split (R-159) | merged, `test` | #95 |
| 14a: approval of technical connections up the reporting line (R-160) | merged, `test` | #96 |
| 14b: Gmail adapter against a local fake (R-161) | merged, `test`; connects to 127.0.0.1 only and to no real service | #97 |
| 14c: the live test mailbox (R-131) | **not started**, waits for the Admin | — |
| 15: WeKnora spike (R-139) | **not started**, waits for the Admin | — |
| 16: Hindsight evaluation (R-132) | **not started**, waits for the Admin | — |

## Local results

Run 2026-12-25 at the baseline `fc00768`, on this computer, before any file of this branch was changed. Each result is
the command's own summary, except the SQLite total, which adds up the 77 result files.

| Gate | Command | Result |
|---|---|---|
| ruff, mypy, image digest check | `scripts\run-lint.bat` | `All checks passed!`; `Success: no issues found in 167 source files`; `4 scanned in 2 files, 0 baselined, 0 problems` |
| Whole suite on SQLite | `python -m pytest -q --junitxml=… tests/<file>`, one process for each of the 77 test files, ten at a time (instead of `scripts\run-tests.bat`, to save time; the same tests) | 2,281 passed, 39 skipped, 0 failed, in 4 min 42 s. Of the 39 skipped, 38 need PostgreSQL and one needs the right to create symbolic links on Windows (`test_vault.py::test_a_linked_vault_or_note_is_not_followed`) |
| Whole suite on PostgreSQL | `scripts\run-pg-tests.bat full` (with `--junitxml`), one process | 3,573 passed, 2 skipped, 0 failed, in 1 h 30 min 32 s. Both skips are the same symbolic-link test, once in `test_vault.py` and once in `test_postgres.py`, which runs it again |
| Memory bank check, by hand | 37 changes to `memory/service.py`, `rules.py`, `store.py` and `api/memory_routes.py`, one at a time in separate copies, `tests/test_memory.py` on SQLite (for the route also `tests/test_auth_routes.py`) | 37 of 37 caught; the unchanged copy: `47 passed`. The script is not in the repository |
| Admin web lint and types | `pnpm lint`, `pnpm typecheck` | ESLint, no findings; `tsc --noEmit`, no errors |
| Admin web component tests | `pnpm test` | `Test Files 16 passed (16)`, `Tests 252 passed (252)` |
| Admin web build | `pnpm build`, `pnpm check-bundle`, `pnpm licences` | built (`dist/assets/index-iwMsl-Fg.js`, 330.14 kB); 0 problems; 0 refused |
| Dependency audit | `pnpm audit --audit-level high` | passes; 2 moderate findings |
| Browser tests | `pnpm e2e` | `20 passed (6.5m)` |
| Housekeeping | `python -m qms_superadmin housekeeping` | At the baseline: 3 findings, all the same kind: `docs/HANDOFF.md` and `docs/ROADMAP.md` (twice) still named `941ad13` as `main`, because pull request #97 had just merged. This branch corrects them; see below |

**On this branch, after the changes** (the whole suites were not run again locally; the pull request's CI runs them):

| Gate | Result |
|---|---|
| `tests/test_memory.py` on SQLite, the three mutation tests of 2f included | `44 passed` |
| The memory tests on PostgreSQL: `scripts\run-pg-tests.bat full`, limited to `tests/test_memory.py` and the same tests in `tests/test_postgres.py` | `69 passed, 1229 deselected`; each of the three mutation tests passed twice |
| The 19 test files that read `docs/` or the scripts, and `tests/test_memory.py`, on SQLite | 481 passed, 1 skipped (`tests/test_postgres.py`, which needs PostgreSQL) |
| `scripts\run-lint.bat` | the same three results as at the baseline |
| Housekeeping | 0 findings |
| gitleaks 8.30.1 on `docs` and on `apps/api` | no leaks found |
| CI run 51801840033 (#219) on `74477ba`, the commit with the mutation tests | all ten jobs `success`: `test` 2,285 passed, 39 skipped; `test-py311` 2,285 passed, 39 skipped; `postgres-tests` 1,254 passed; `postgres-suite` 2,327 passed, 1 skipped |

### Local and CI results side by side

| Tests | Local, `fc00768` | CI, run 51738915411, `fc00768` |
|---|---|---|
| Whole suite on SQLite | 2,281 passed, 39 skipped | `test` and `test-py311`: 2,281 passed, 39 skipped each |
| Whole suite on PostgreSQL | 3,573 passed, 2 skipped (one run with both parts) | `postgres-suite` 2,323 passed, 1 skipped; `postgres-tests` 1,251 passed; together 3,574 passed, 1 skipped: 3,575 tests, as many as locally |
| Component tests | 252 passed | 252 passed |
| Browser tests | 20 passed | 20 passed |

## Not verified and still owed

Grouped as proposed by Claude Code; the Admin decides each group. Sources: `docs/HANDOFF.md` (*Not verified*, *Open
decisions*), `docs/UPSTREAMS.md` (*Claims register*), `docs/DECISIONS.md`, ADR 0011 (*Consequences*) and ADR 0012.

### Blocks the MVP-4 exit

**None.** The three criteria have tests that passed on SQLite and PostgreSQL: all on the baseline, except the mutation
tests of 2f, which passed on this branch. 2f was the one open point; the Admin decided it with option B of R-162
(2026-12-25), and the tests are in this pull request.

Named to the Admin with the evidence as possible further blocks; none was made a condition of the declaration (R-162):
- No live mail provider, although the specification names one ("then one authorized live provider").
- Hindsight and Laya, both named by the specification, are not installed.
- The restart evidence is of the API process, not of the host.
- CI gives no list per test; results per test are local only.

### Accepted for MVP-4 (by an Accepted decision or a recorded design limit)

- Exit on synthetic fixtures only; live provider, Hindsight, Laya and WeKnora outside it (R-125 A, R-131, R-132, R-134,
  R-139).
- Restart of the API process as the recovery evidence (R-111 A).
- No agent runtime; the role pack is records and enforces nothing (R-137, R-150).
- No live Telegram, no local speech model, no real people and no real mail (R-131, R-140; R-15 and the approved data
  classes stay open).
- The rules router is not connected to any channel (R-145).
- Vaults: one operating system account can open all folders; a file has no signed author; exclusion rules match words
  and patterns only (R-149).
- Memory: the exclusion rules and `MA` as reviewer are interim, to revisit before real use (R-148; owner R-4). After a
  role change a person starts with a new, empty bank and the old one is readable by nobody.
- Complaints: a proposal already decided on the plain route cannot become a complaint later, and a complaint without
  mail evidence has no linked reply (R-151). The two actions of slice 11 have no screen.
- Messages: only a `simulated` sender; no route, command or schedule starts a delivery (R-136, R-147).
- **R-158 (structure; not an exit item):** with one org admin and one holder at the top, a change to the org admin's
  own line finds nobody to make it; while the top is vacant nobody can approve; a proposal cannot be withdrawn; the demo
  data has no structure.
- **R-159 (powers; not an exit item):** two operator `set-role` commands at the same moment, before a structure exists,
  can both give the same role; this is audited.
- **R-160 (connections; not an exit item):** a proposal cannot be withdrawn, only replaced; nobody is reminded; an IT
  admin who disables an approver's sign-in account sends the decision to the next position up; resetting that account
  pauses the connections standing on the approval; an operator with database access is outside these rules.
- **R-161 (Gmail adapter; not an exit item):** nothing was tested against the real service; the fake answers as Google's
  documentation, read on 2026-12-23, was understood; a mailbox of more than 5,000 messages cannot finish its first sync;
  a stored message stays readable under its first folder after it is moved, and while the connection is paused or
  revoked.
- One human with two accounts is not recognised (R-158, R-160; ADR 0003 for real use).
- Two moderate advisories for `semver` (a development dependency) are reported by the dependency audit, below the level
  that fails the `frontend` job.

### Still owed by the Admin

| Before | Owed by the Admin | Decision |
|---|---|---|
| The MVP-4 declaration | Decided (R-162, option B); it takes effect when the Admin merges pull request #98 with all ten checks passed | R-162 |
| Slice 14c, the live mailbox | The app registration and consent; a dedicated synthetic test mailbox; where the token is stored; the provider's terms read; the real hosts it may reach; authorisation of the exact mailbox and scopes; for real use, two real account admins | R-131, R-130, R-157 |
| Slice 15, the WeKnora spike | The AGPL-3.0 judgement (ParadeDB, EbookLib); approval of the exact image list, after Claude Code re-pins WeKnora | R-139, R-16 |
| Slice 16, the Hindsight evaluation | Authorised image pulls and an embedding model; Ollama cloud features off if Ollama is used | R-132, R-25, R-27 |
| Laya | Only if wanted: lifting the *Scope statement*, its licence and weights, a model run | R-134 |
| Real complaints and CAPAs | Named owners, approver roles and closure authority | R-135, R-4 |
| Real memory content | The exclusion rules and the reviewer of shared lessons looked at again | R-148, R-4 |
| Any real document, mail or person | The object-store product; approved data classes; named owners | R-15, R-4 |
| Live Telegram, a speech model, an agent runtime | Each a later decision; Telegram's terms, voice notes and polling are not verified (C-110) | R-140, R-137, R-105, R-106 |
| The host reboot evidence | Run the manual drill, if wanted | R-111 B |
| Branch clean-up | The proposal in `docs/HANDOFF.md`, *Open decisions*; nothing has been deleted | — |

### Needed for later stages

- A small slice for the screens of slice 11's two actions (Admin, 2026-12-17: not part of slice 12).
- Connecting the rules router to a channel (R-145).
- A committed mutation test for the order of the gates before the router. ADR 0011's slice 5 asks for "mutation tests
  reorder the gates and are caught"; that was done by hand only (R-145, pull request #73: 35 of 35 caught, four of them
  reordering the gates). The committed test `test_routing.py::test_the_gates_run_in_their_order_and_the_first_refusal_decides`
  checks the order itself, but no committed test changes it and requires a failure.
- Whether marking a person as a trained auditor needs an approval (Admin, 2026-12-24: to decide later).
- Microsoft Graph as a second mail provider (R-157: a later slice).
- For slice 14c: the 5,000-message limit of a first sync, the `.example` limits for one test mailbox, and the approved
  hosts, which decide nothing yet (R-161).
- Production-1: approved role skill packs, model registry, organisation-wide RACI (ROADMAP *Later stages*).

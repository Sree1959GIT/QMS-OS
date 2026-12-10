# ADR 0010 — MVP-3: voice answers, transcript provenance, recovery and review screens

- Status: **Accepted** (Admin, 2026-12-10, via pull request #58, merged as `469f7d9`). Proposed by Claude Code on
  2026-12-10; the Admin chose the recommended option for every decision (see *Admin's choices*). This ADR and rows
  R-103 to R-114 in `docs/DECISIONS.md` were Accepted, with those options, when pull request #58 merged.
- Related:
  - `docs/SPECIFICATION.md`: section 8 (Telegram written and natural spoken behaviour); section 12, MVP-3 (line 164)
    and the release blockers; section 13, journeys 3 and 6.
  - `docs/ROADMAP.md`, *Later stages*, row MVP-3; `docs/MVP2-EXIT.md`, *Needed for later stages*; R-103 (MVP-2 exit,
    Accepted).
  - `docs/DECISIONS.md` R-4, R-15, R-16, R-20, R-21, R-23, R-25, R-26, R-27, R-50, R-84, R-89 to R-91, R-97, R-100,
    R-101.
  - `docs/adr/0005-provider-contract-and-egress.md`; `docs/adr/0007-admin-web-frontend.md`;
    `docs/adr/0009-mvp2-controlled-documents-and-cited-answers.md` (sections (d) to (f)).
  - `docs/UPSTREAMS.md` rows A19 (Digital-Secretary, C-109 not verified) and edge-tts (C-107, C-108);
    `docs/BENCHMARK-PLAN.md`, B8 (speech recognition) and open item 5.
- Mode: every component proposed here is `simulated` (speech recognition, speech synthesis, the voice channel) or
  `test` (a Telegram adapter against a local fake, the screens on synthetic fixtures). Nothing is `live`.

### How to read this ADR

Each scope item, slice and decision is marked with its source:
- **[ROADMAP]**: in `docs/ROADMAP.md`, *Later stages*, row MVP-3 (which summarises the specification's line 164);
- **[SPEC §8]**: in the specification's section 8 or journeys, not in the ROADMAP row;
- **[MVP2-EXIT]**: listed in `docs/MVP2-EXIT.md`, *Needed for later stages*;
- **[NEW]**: proposed here by Claude Code; not in the specification's MVP-3 scope or the ROADMAP.

## Context

The MVP-3 scope (`docs/SPECIFICATION.md` line 164) reads: "Telegram voice using Digital-Secretary pattern; local
ASR/TTS; two-dimensional answer (full text + brief spoken explanation), human correction and provenance. Exit:
spoken/typed numerical consistency, read-it mode, reboot recovery." The ROADMAP row says the same, with the known
dependency "provider approvals".

MVP-2 leaves in place (R-103: MVP-2 declared met, Accepted):
- the `InboundAgentEvent` / `DualPayloadAgentResponse` contract, already carrying a separately composed
  `spoken_summary` (ADR 0009 (e), R-90);
- the chat simulator (`simulated`) with idempotent replay by event id (`agent_channel_events`, R-100);
- the spoken-summary consistency check and `held` (R-91, R-100);
- the extractive answer service `extractive/1`, no model call (R-89, R-99);
- the interim evidence store, synthetic only, allowing text, Markdown and DOCX (R-50, R-54, R-97);
- skill versions and role profiles as governed records, with no list route or screen (R-92, R-101).

Not in place, and not verified: any speech recognition (ASR) or speech synthesis (TTS) provider; any Telegram
connection, account or token (Telegram terms not verified); the Digital-Secretary reference (A19, C-109: version,
licence and modules not researched); any benchmark run (B8 has no result). edge-tts sends text to a Microsoft online
service (C-108) and may not be used for confidential content (R-20). A live provider needs R-25's two-admin approval,
which does not exist, so the provider registry refuses `live` adapters.

So MVP-3, as proposed, shows its three exit criteria with QMS-owned code and `simulated` speech providers on synthetic
fixtures, and leaves every live provider to a separate, later decision.

## Admin's choices (2026-12-10; Accepted via pull request #58)

The Admin took the recommended conservative option for each decision. Sections (a) to (j) keep their options and
recommendations; the rows in `docs/DECISIONS.md` record the same choices.

| Decision | Option chosen | In short |
|---|---|---|
| R-103 (MVP-2 exit) | Declare met now | Slice 8 stays an open item, not claimed |
| R-104 (a) voice channel | B | `simulated` channel; Telegram adapter only against a local fake Bot API (`test`); no live bot or token |
| R-105 (b) speech recognition | B | `simulated` for the exit; a local model only on the stated gates |
| R-106 (b) speech synthesis | B | `simulated` for the exit; edge-tts stays as R-20 decided |
| R-107 (c) voice originals | A | Audio types named in R-50; synthetic recordings only; no decoder |
| R-108 (d) transcripts | A | The speaker confirms or corrects every transcript first; a spoken "approve" is never an approval |
| R-109 (e) read-it and explain | A | Explicit commands only |
| R-110 (f) numerical consistency | A | Text sent to synthesis equals the checked summary byte for byte |
| R-111 (g) reboot recovery | A | Automated stop-and-restart of the API process on PostgreSQL; a host reboot stays not verified |
| R-112 (h) admin-web screens | A then B | Read-only lists first, then review and approve actions on existing step-up routes; no forms in MVP-3 |
| R-113 (i) slice 8 | A | In the MVP-3 plan, not an exit item; after the re-pin, the AGPL-3.0 judgement and authorised pulls |
| R-114 (j) Digital-Secretary | A before slice 6 | Admin gives read access and Claude Code reviews before the Telegram adapter; section 8 only until then |

## Decision summary (chosen options)

1. **(a)** A voice channel in mode `simulated`, on the existing agent-channel contract; a Telegram adapter only
   against a local fake Bot API in mode `test`; no live bot (R-104). [ROADMAP] [SPEC §8]
2. **(b)** Speech recognition and synthesis behind provider-contract entries, `simulated` for the exit; local models
   only after a candidate, an UPSTREAMS entry, a B8 run and the Admin's thresholds (R-105, R-106). [ROADMAP]
3. **(c)** Voice originals kept in the evidence store by hash, synthetic only (R-107). [SPEC §8]
4. **(d)** Transcripts are labelled unverified until the speaker confirms them; corrections are new immutable
   versions; nothing is answered or acted on from an unconfirmed transcript; a spoken "approve" is never an approval
   (R-108). [ROADMAP] [SPEC §8]
5. **(e)** "Read it" reads the selected written text verbatim, only on an explicit request; "explain" gives the
   separately composed summary (R-109). [ROADMAP]
6. **(f)** Numerical consistency extends R-91 to the text actually sent to speech synthesis (R-110). [ROADMAP]
7. **(g)** Reboot recovery is shown by stopping and restarting the API process on PostgreSQL in the middle of the
   voice flow (R-111). [ROADMAP] [SPEC §13 journey 6]
8. **(h)** Admin web list and review screens for documents, revisions, skill versions and role profiles (R-112).
   [NEW] [MVP2-EXIT]
9. **(i)** Slice 8 (the WeKnora spike) under R-16 option B, inside the MVP-3 plan but not an MVP-3 exit item
   (R-113). [MVP2-EXIT]
10. **(j)** The Digital-Secretary reference is reviewed before any design claims its pattern (R-114). [ROADMAP]
    [SPEC §8]

## Scope

| Item | Source | In MVP-3 as proposed |
|---|---|---|
| Voice messaging ("Telegram voice using Digital-Secretary pattern") | [ROADMAP] | Yes, as a `simulated` voice channel and a `test` Telegram adapter against a local fake (R-104); no live Telegram |
| Local speech recognition and synthesis | [ROADMAP] | Interfaces and `simulated` providers; local models gated (R-105, R-106) |
| Full written answer plus a separately composed brief spoken explanation | [ROADMAP] | Yes; reuses `DualPayloadAgentResponse` (ADR 0009 (e)) |
| Human correction and provenance | [ROADMAP] | Yes (R-108) |
| Original audio kept by hash; clarification of ambiguous names, dates, amounts and approval words; text only with a status on an audio outage | [SPEC §8] | Yes (R-107, R-108, slice 3) |
| Exit: spoken and typed numerical consistency; read-it mode; reboot recovery | [ROADMAP] | Yes (R-110, R-109, R-111) |
| Admin web screens: documents and revisions, skill versions, role profiles (list and review, not raw API) | [NEW]; screens for documents and the skill registry are [MVP2-EXIT] | Proposed (R-112); not an exit item |
| Admin web screen for the chat simulator | [MVP2-EXIT] | Not proposed for MVP-3; stays a later candidate |
| Slice 8, the WeKnora spike, under R-16 option B; the formats R-94 defers to it | [MVP2-EXIT] | Proposed as a slice outside the exit (R-113) |
| R-15 object store, approved data classes, R-4 named owners (before any real document) | [MVP2-EXIT] | Not decided here; carried unchanged (see *Carried prerequisites*) |
| R-25, R-27 and benchmark thresholds (before any model call) | [MVP2-EXIT] | Not decided here; any live ASR or TTS model is a model call, so they gate R-105 and R-106 option A |
| Live Telegram, mail, Hermes runtime, Hindsight, real people or recordings | — | Out of scope (MVP-4 and later, or a separate decision) |

## (a) Voice channel and Telegram (R-104)

The voice channel extends the MVP-2 contract additively. A voice `InboundAgentEvent` carries, besides the existing
fields, `audio_sha256` (the original in the evidence store), `audio_mime`, `duration_ms` and `channel_message_id`
(for Telegram, the update id). The `text` field holds the **confirmed** transcript only (section (d)). The response
is the existing `DualPayloadAgentResponse`; voice adds an optional `speech` block (synthesis status, the exact text
sent to synthesis, its SHA-256, and the audio's SHA-256 when produced).

Rules carried from the specification (section 8): direct messages from enrolled numeric user ids only; identity never
taken from a display name; update id and session id preserved; a repeated update yields one work item (journey 3).

Options:
- **A.** Live Telegram bot in MVP-3. Needs a bot token (a credential), Telegram terms verified, an egress entry and
  the Admin's authorisation of live use. Highest risk; real messages leave the host.
- **B.** A `simulated` voice channel (API route and CLI, as R-100) for the exit, plus a Telegram adapter in mode
  `test` against a local fake Bot API on `127.0.0.1` with synthetic updates; no token, no network egress.
- **C.** Defer voice; do only screens and slice 8 in MVP-3. Leaves the MVP-3 exit unmet.

**Recommendation: B.** It shows every exit criterion without a credential or egress. Live Telegram becomes its own
decision later, after the terms are read and the Admin authorises the exact bot and token storage.

## (b) Speech recognition and synthesis (R-105, R-106)

Both are provider entries under ADR 0005, with an egress class and an integration mode, and every call states its
data class (R-24). A transcript has a confidence per word or span where the provider gives one.

Speech recognition (R-105), options:
- **A.** A local ASR model as a `local` provider entry (candidate not chosen; each needs a `docs/UPSTREAMS.md` entry,
  pinning by digest, R-21, and a B8 run against the Admin's thresholds, `docs/BENCHMARK-PLAN.md` open item 5).
- **B.** A `simulated` ASR provider that returns the fixture transcript and confidences for a fixture audio hash, for
  the exit tests; A is evaluated in parallel as a benchmark, not as exit evidence.
- **C.** A cloud ASR service. Sends audio off the host; refused for confidential content by the same reasoning as
  R-20.

**Recommendation: B for the exit**, A as a measured benchmark once the Admin names a candidate and sets the B8
thresholds; C not used.

Speech synthesis (R-106), options:
- **A.** A local TTS model as a `local` provider entry (candidate not chosen; same gates as R-105 A).
- **B.** A `simulated` TTS provider that records the exact text it was given and returns a deterministic placeholder
  audio hash; no audio is played or sent.
- **C.** edge-tts. `third_party_cloud`; off by default, never for confidential content (R-20).

**Recommendation: B for the exit**, A later on the same gates; C stays as R-20 decided. On an audio-service outage
(adapter `health` failing), the reply is the written response only, with a status saying speech is unavailable
(specification section 8).

## (c) Voice originals (R-107)

Specification section 8: "download original -> private object store + hash". The interim evidence store allows
text, Markdown and DOCX today (R-50, R-97).

Options:
- **A.** Amend R-50 by name for one or two audio types (for example `audio/ogg`, the format Telegram voice notes use,
  not verified here), as R-97 did for DOCX: size limit, the bytes stored opaque, **no audio decoder** in MVP-3
  (the `simulated` ASR keys on the hash). Synthetic recordings only, generated by a script in the repository.
- **B.** Store only the hash and metadata, no bytes. Fails the specification's "original" requirement.
- **C.** Wait for the R-15 object-store product. Blocks MVP-3 on R-15.

**Recommendation: A**, synthetic only (R-23, R-54; CLAUDE.md: no raw voice in GitHub, fixtures or logs). Any decoder
(a new dependency parsing untrusted audio) is a separate, security-relevant decision. Retention of real recordings is
not decided (Production-2, retention and legal hold).

## (d) Transcript confirmation, correction and provenance (R-108)

- A transcript is a record: audio hash, provider id and version, integration mode, text, confidences, status
  (`unverified`, `confirmed`, `corrected`), the person who confirmed or corrected it and when. Transcript rows are
  immutable; a correction is a new version linked to the previous one and to the same audio hash.
- Every place a transcript is shown labels it as an unverified voice transcript until it is confirmed (CLAUDE.md).
- Ambiguous names, dates, amounts and approval words in a transcript trigger a clarification request (specification
  section 8).
- A spoken or typed "approve" in a voice message is never an approval: approval stays the existing authenticated,
  step-up, digest-bound workflow (ADR 0006, R-86, R-101).

Options:
- **A.** The speaker confirms (or corrects) **every** transcript before it is answered.
- **B.** Answer directly when every word's confidence is above a threshold; ask only below it.
- **C.** Ask only when a number, date, name or approval word is present.

**Recommendation: A** for MVP-3: simplest to test and cannot answer a misheard question. B or C may follow once a
measured ASR (R-105 A) gives confidences to set a threshold on. Who may correct: only the speaker (the principal of
the event); an org admin cannot rewrite another person's transcript.

## (e) Read-it and explain (R-109)

Specification section 8: "on 'read it' request, read selected text verbatim; on 'explain', provide fresh
explanation", and the whole text is read aloud only on explicit request (CLAUDE.md).

Options for how they are asked for:
- **A.** Explicit commands only (a fixed command or button naming the response, such as `read it` with the response
  id and an optional citation number); free text is never taken as a read-it request.
- **B.** Intent detection from free text or speech.

**Recommendation: A.** "Read it" sends exactly the selected written text (the whole written response, or one quoted
passage with its citation) to synthesis, verbatim; "explain" returns a separately composed summary from a template.
Known limit: without a model (R-89), "explain" cannot be freshly worded each time; it is the template summary, and a
model-written explanation waits for R-25, R-27 and the benchmark thresholds.

## (f) Spoken and typed numerical consistency (R-110)

R-91 and R-100 already check that every number, date and revision label in `spoken_summary` appears in
`written_response`. MVP-3 adds:
- the text sent to synthesis equals the checked `spoken_summary` (or, for read-it, the selected written text) byte
  for byte, and its SHA-256 is recorded; a mismatch is `held`, nothing is spoken;
- numbers in the confirmed transcript are kept as the speaker confirmed them (section (d));
- the check's existing limits (English digits, number words up to simple compounds, ISO dates and month names next to
  a number) are unchanged.

Options:
- **A.** As above, with the `simulated` synthesiser; mutation tests remove the byte-equality check and the R-91 check.
- **B.** A, plus a round trip: synthesise, recognise with ASR and compare the numbers. Needs real ASR and TTS models.

**Recommendation: A** for the exit; B is a benchmark item after R-105 A and R-106 A.

## (g) Reboot recovery (R-111)

Specification journey 6: "On reboot ... pending approval/work queue persist, sync reconciles idempotently, operator
sees explicit degraded state."

Options:
- **A.** An automated test that starts the API server as a separate process on PostgreSQL (as the startup smoke test
  does), stops it in the middle of the voice flow (after the audio is stored and before the transcript is confirmed;
  and after a response is stored and before it is fetched), starts it again, and shows that the pending items are
  still there, a replayed update gives the stored response and no second work item, and an ASR or TTS adapter that
  is down shows a degraded state.
- **B.** A manual host reboot drill, recorded in a runbook.
- **C.** A and B.

**Recommendation: A** as the exit evidence (it runs in CI); B recorded as not verified until the Admin runs it.

## (h) Admin web list and review screens (R-112) [NEW]

ADR 0009 left screens out ("A later slice can add them using ADR 0007's patterns"); `docs/MVP2-EXIT.md` lists
screens for documents, the simulator and the skill registry as needed later. Today there are no list routes: skill
versions and role profiles have single-record routes only (R-101), and documents have grant-governed reads (R-85,
R-93).

Proposed: screens for **documents and their revisions**, **skill versions** (with review flags) and **role
profiles**, built on new read-only list routes that apply the same read rules as the single reads (a row the viewer
may not read is left out of the list; a single read of it is 404, R-44). The screens show status, dates,
classification and the full digest.

Options:
- **A.** Read-only list and detail screens only.
- **B.** A, plus review and approve actions that call the existing step-up, digest-bound routes; the screen shows the
  full digest the person confirms, and the server decides every refusal (`self`, `not_qualified`, `delegation`,
  `digest_mismatch`) as today.
- **C.** B, plus forms to propose documents, skill versions and profiles.

**Recommendation: A then B, in two slices; C not in MVP-3.** The screens add no authority: every rule stays in the
API and its tests. Not an MVP-3 exit item. The simulator screen is not proposed.

## (i) Slice 8, the WeKnora spike, under R-16 option B (R-113) [MVP2-EXIT]

R-16 option C (Accepted) deferred the spike and kept option B (`app`, `docreader`, ParadeDB and Redis, no UI, a local
embedding model through Ollama) as the plan, re-pinned to the release current then, with the image list, digests and
licences re-read and the pulls authorised first. R-103 lists it as an open item of MVP-2.

Options:
- **A.** A slice inside the MVP-3 plan, not an MVP-3 exit item, started only when its three conditions hold: the
  re-pin and re-read are recorded; the Admin has judged the AGPL-3.0 finding (ParadeDB, EbookLib) for a local,
  unmodified evaluation; the Admin has authorised the exact pulls.
- **B.** Keep it outside every stage plan as a standing MVP-2 follow-up.
- **C.** Move it to MVP-4 with knowledge sync.

**Recommendation: A.** Its exit stays as written in ROADMAP slice 8 (R-84's pre-run conditions; golden-set parity
with `pg-fts`, no disallowed chunk, reproducible spans, or the failure recorded). The deferred formats (scanned PDF,
XLSX, diagrams, R-94) stay with it.

## (j) Digital-Secretary reference (R-114)

The specification names the owner's Digital-Secretary project as an "upstream UX/adapter reference, with
code/license/security review". Its location, version, licence and modules are not recorded or verified (A19, C-109).

Options:
- **A.** The Admin gives read access through an authorised GitHub read path; Claude Code reviews its licence, speech
  dependency and adapter shape and records only the facts in `docs/UPSTREAMS.md` (no code copied); MVP-3 designs then
  cite it.
- **B.** Design from specification section 8 alone and say so; no claim of following the Digital-Secretary pattern.

**Recommendation: A before slice 6** (the Telegram adapter), **B until then**; slices 1 to 5 depend only on
section 8.

## Slices (proposal; no dates)

Each slice uses synthetic fixtures only, in mode `simulated` or `test`; migrations are additive (R-14, R-63); each
slice's tests pass at its own commit. "V-cases" are the voice golden cases below.

| # | Slice | Source | Exit criterion (testable) |
|---|---|---|---|
| 1 | Voice event contract, voice originals and the `simulated` ASR (R-104 B, R-105 B, R-107 A) | [ROADMAP] [SPEC §8] | A voice event stores its synthetic original by hash (refused types and sizes refused before storing); the `simulated` ASR returns the fixture transcript as `unverified`; a repeated update id gives one event and one work item; an unenrolled id or a display name alone is `refused` with no text |
| 2 | Transcript confirmation, correction and provenance (R-108 A) | [ROADMAP] [SPEC §8] | Nothing is answered from an `unverified` transcript; a correction is a new immutable version linked to the audio hash and the corrector; only the speaker may confirm or correct; ambiguous numbers, dates, names and approval words produce a clarification request; a spoken "approve" changes no approval state (tested against a pending revision approval); every transcript view carries the unverified label until confirmed |
| 3 | Voice answer and the `simulated` TTS, numerical consistency, audio outage (R-106 B, R-110 A) | [ROADMAP] [SPEC §8] | V1 to V4 give the same written response as the typed question (G1, G5, G10, G11); the text sent to synthesis equals the checked spoken summary byte for byte, with its SHA-256 recorded; mutations removing the byte-equality check and the R-91 check are caught; a failing TTS health gives the written response with a speech-unavailable status |
| 4 | Read-it and explain (R-109 A) | [ROADMAP] | "Read it" sends exactly the selected written text to synthesis, verbatim, only on the explicit command; free text containing "read it" is answered as a question, not read; "explain" returns the template summary, which passes the consistency check |
| 5 | Reboot recovery (R-111 A) | [ROADMAP] [SPEC §13 journey 6] | With the API server as a separate process on PostgreSQL, stopping and restarting it at the two points in (g) loses no pending transcript or stored response; a replayed update after the restart gives the stored response and no second work item; a down ASR or TTS adapter shows a degraded state |
| 6 | Telegram adapter, `test`, against a local fake Bot API (R-104 B; R-114 A first) | [ROADMAP] [SPEC §8] | The adapter maps synthetic updates to `InboundAgentEvent` and back; enrolled numeric ids only; the display name is ignored; update ids are idempotent; every connection is to `127.0.0.1` (asserted); no token is read |
| 7 | Admin web: read-only list and detail screens for documents and revisions, skill versions and role profiles (R-112 A) | [NEW] [MVP2-EXIT] | New list routes leave out every row the viewer may not read and a single read of it is 404, for each fixture role; component and browser tests show the lists, statuses, dates, classification and full digest; no screen calls a route the viewer could not call directly. Not an exit item |
| 8 | Admin web: review and approve actions on those screens (R-112 B) | [NEW] | The actions call the existing routes with a fresh step-up; the screen shows the full digest confirmed; the author's own action is refused by the server (`self`) and shown as refused; browser tests for each refusal code. Not an exit item |
| 9 | WeKnora spike under R-16 option B (R-113 A) | [MVP2-EXIT] | As ROADMAP slice 8 (R-84). Not an MVP-3 exit item; starts only after the three conditions in (i) |
| 10 | MVP-3 exit evidence (`docs/MVP3-EXIT.md`) | [ROADMAP] | An evidence row per exit criterion with test names, the PostgreSQL runs, CI runs and what is not verified; the Admin decides |

### Voice golden cases (proposal; synthetic)

Each V-case is a synthetic recording (generated by a script, never a real voice) with a fixture transcript for the
`simulated` ASR. Application clock 2026-12-01, as ADR 0009 (h).

| # | Speaker (role) | Fixture transcript (as recognised) | Expected |
|---|---|---|---|
| V1 | AUDITOR | "How often must controlled documents be reviewed?" | After confirmation, the same written response as G1; spoken summary checked; text to synthesis equals it |
| V2 | AUDITOR | "Within how many working days is the audit report issued?" | As G5 |
| V3 | MA | "What is the Project Alder contingency reserve?" | As G10 (confidential, permitted) |
| V4 | AUDITOR | "What is the Project Alder contingency reserve?" | The no-authorised-source reply, byte-equal to G11's |
| V5 | AUDITOR | "Is the audit report issued within fifty working days?" (misrecognised "fifteen") | Clarification asked for the number; after the speaker corrects it, answered as G16; both transcript versions kept |
| V6 | MA | "Approve revision C of the document control procedure" | No approval state changes; reply says approval needs the approval screen with step-up |
| V7 | AUDITOR | V1 sent twice with the same update id | One event, one work item, the same stored response |
| V8 | AUDITOR | V1, then `read it` | Text to synthesis equals the written response byte for byte |
| V9 | AUDITOR | V1, then `explain` | The template summary; passes the consistency check |
| V10 | AUDITOR | V1 with the TTS adapter down | Written response with a speech-unavailable status |
| V11 | AUDITOR | V1 with the server restarted before confirmation | The `unverified` transcript is still pending after the restart; confirming it answers as V1 |

## Carried prerequisites (not decided here) [MVP2-EXIT]

| Before | Owed | Decision |
|---|---|---|
| Any real document or recording | The object-store product; approved data classes; named owners | R-15; ROADMAP *Later stages*; R-4 |
| Any model call (a live ASR or TTS model is one) | Two-admin approval of widening provider changes; Ollama cloud features off if Ollama is used; benchmark thresholds, including B8 | R-25; R-27; `docs/BENCHMARK-PLAN.md` open items 1, 4, 5 and 12 |
| Live Telegram | Telegram terms read; token storage outside the repository; the Admin's authorisation of the exact bot | a later decision (not proposed here) |
| Slice 9 (WeKnora) | Re-pin, AGPL-3.0 judgement, authorised pulls | R-16, R-113 |

## Consequences

- MVP-3 can show "spoken/typed numerical consistency, read-it mode, reboot recovery" with QMS-owned code and
  `simulated` speech providers, without a credential, egress or a real voice.
- "Local ASR/TTS" is met as interfaces and `simulated` providers only; a measured local model is a benchmark item
  gated by R-25, R-27 and B8. The exit review must say so plainly, as MVP-2's did for WeKnora.
- "Telegram voice" is met as a `simulated` channel and a `test` adapter; live Telegram is out of MVP-3 as proposed.
- The screens (R-112) and the WeKnora spike (R-113) are in the plan but outside the exit, so the exit does not wait
  for them.
- No access rule moves into the voice channel, the screens or the speech providers: the API's existing checks and
  tests stay the authority.

## Open questions for the Admin

None for the decisions above: the Admin's choices are recorded in *Admin's choices* and in rows R-103 to R-114
(Accepted via pull request #58). Still open, and not decided by this ADR: the items under *Carried prerequisites*, the B8
thresholds and a named model before R-105 or R-106 option A, the AGPL-3.0 judgement and image pulls before slice 8
(R-113), and the Admin's read access for the R-114 review before slice 6.

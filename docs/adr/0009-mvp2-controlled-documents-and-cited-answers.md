# ADR 0009 — MVP-2: controlled documents, retrieval adapters and cited answers

- Status: **Accepted** (Admin, 2026-12-08, via pull request #49). Drafted 2026-12-08; the Admin answered the five
  open questions the same day (see *Admin's answers to the open questions*). Rows R-83 to R-95 in
  `docs/DECISIONS.md` are Accepted with it. The slices are in *MVP-2 plan* in `docs/ROADMAP.md`.
- Related:
  - `docs/SPECIFICATION.md`: section 6, *Original evidence* and *Retrieval tier*; section 8; section 12, MVP-2 (line
    162); section 13, journeys 1 and 4.
  - `docs/MVP1-EXIT.md`, *Decisions needed before MVP-2*; `docs/DECISIONS.md` R-15, R-22, R-24, R-31, R-34, R-44,
    R-48 to R-54, R-56 to R-59, R-74 to R-78, R-82.
  - `docs/adr/0005-provider-contract-and-egress.md`; `docs/adr/0006-workflow-engine.md`;
    `docs/adr/0008-grant-governed-workflow-reads.md`.
  - `docs/UPSTREAMS.md` rows A27 (WeKnora) and A28 (Hermes agent).
- Mode: every component this ADR proposes is `test` (the QMS-owned retrieval and answer path, run on synthetic
  fixtures) or `simulated` (the chat simulator). Nothing is `live`.

## Context

The MVP-2 scope (`docs/SPECIFICATION.md` line 162) reads: "WeKnora ingestion + citations for mixed document fixtures,
QMS evidence, initial skills/quality+project Hermes profiles and Telegram text simulator. Exit: exact cited answer,
approved revision filter, cross-role denial."

MVP-1 (declared met, R-82) leaves the following in place:
- A grant model: role, project and resource classification, enforced by `services/access.py` (`effective_access`,
  `decide`). A denied single read is 404 (R-44).
- Separate grant tables for evidence and workflow records (`evidence_grants`, R-51; `workflow_grants`, R-74).
- An evidence-store interface (`qms_os/evidence/contract.py`): bytes kept under their SHA-256, with no delete or
  overwrite, served only after the hash is checked again (R-50 to R-53). The only implementation is an interim local
  store for synthetic data (R-34, R-54).
- Digest-bound baseline approval with a qualified, non-contributing approver and a fresh step-up (ADR 0006, R-56 to
  R-59).
- Agent profiles as records only, each with a classification ceiling (R-48, R-49).
- The provider contract (ADR 0005): an integration mode (`simulated`, `test`, `live`) per adapter and three data
  classes, `public < internal < confidential` (R-24).

Nothing in the repository holds documents, revisions, chunks or citations yet. WeKnora's retrieval and ACL features
are **not verified** (`docs/UPSTREAMS.md` C-100), nor are its compose images' licences (C-102). Hermes skills,
`skills.write_approval` and its Telegram gateway are **not verified** either (C-104). The WeKnora spike (R-22, ROADMAP
slice 3b) has not started and has no exit criteria. So MVP-2 cannot make WeKnora the authority for what a cited answer
may contain. It also should not wait for WeKnora before it can show the exit criteria.

## Decision summary

1. **(a)** Retrieval goes through a `RetrievalAdapter` interface:
   - the baseline and test oracle is a QMS-owned PostgreSQL full-text adapter, in mode `test`;
   - WeKnora is the target adapter. A later spike evaluates it behind the same interface, pinned by digest, with its
     sandbox and skill installation disabled.
2. **(b)** QMS OS owns `documents` and `document_revisions`. A revision is approved with a digest-bound approval that
   reuses ADR 0006. By default only approved, in-effect revisions can be retrieved; historical search is explicit and
   labelled.
3. **(c)** Every retrieved passage carries a chunk locator: document, revision, section or page, character span and
   SHA-256. The citation format is exact and fixed.
4. **(d)** An extractive cited-answer service needs no LLM. When nothing the asker may read answers the question, it
   gives a defined "no authorised source" reply.
5. **(e)** A chat simulator in mode `simulated` exchanges `InboundAgentEvent` and `DualPayloadAgentResponse`. Telegram
   and Hermes adapters can be added later without changing the service.
6. **(f)** Hermes quality and project profiles, and a skill registry, are governed records only. Skills teach
   procedure and never grant access.
7. **(g)** The MVP-2 working set of data classes is `public < internal < confidential`.
8. **(h)** Each exit criterion has a test plan, using at least 12 golden questions over fictional fixtures
   (`fixture-org.example`) with their expected citations.

## (a) Retrieval adapters

### Interface

`qms_os/retrieval/contract.py` (proposed) follows the shape of `ProviderSpec` and `EvidenceStore`:

```python
class RetrievalAdapter(Protocol):
    adapter_id: str                  # e.g. "pg-fts", "reference", "weknora"
    integration_mode: str            # simulated | test | live (CLAUDE.md)

    def index_revision(self, revision: IndexableRevision) -> IndexReceipt: ...
    def remove_revision(self, revision_id: int) -> None: ...          # index only; originals are never deleted
    def search(self, query: RetrievalQuery) -> list[RetrievalHit]: ...
    def health(self) -> AdapterHealth: ...

@dataclass(frozen=True)
class RetrievalQuery:
    text: str = field(repr=False)
    allowed_revision_ids: frozenset[int]   # computed by QMS OS before the call; the adapter never decides access
    limit: int = 5

@dataclass(frozen=True)
class RetrievalHit:
    chunk: ChunkLocator                    # section (c)
    score: float
    adapter_id: str
```

Rules:
- **QMS OS decides what may be searched.** The answer service passes in the revisions the asker may read: in effect
  (section (b)) and within their grants (section (g)). Two checks follow:
  - an adapter that returns a chunk outside `allowed_revision_ids` is a contract violation: the hit is dropped and an
    audit event `retrieval.adapter_violation` is recorded;
  - the service checks every hit again against the database before it cites it.

  An adapter's own ACL, if it has one, is defence in depth only, never the authority (R-22: reviewed documents only;
  CLAUDE.md: retrieved results cannot grant access).
- `remove_revision` removes index entries only. Original evidence stays in the evidence store, unchanged (R-52).
- No adapter makes a network call outside its declared egress class. The adapters in this ADR are `local`.

### Baseline and test oracle: PostgreSQL full-text adapter (`pg-fts`, mode `test`)

- `document_chunks.search_vector` is a stored `tsvector` (text search configuration `simple`; language-specific
  configurations wait for the organisation's working languages, `docs/SPECIFICATION.md` section 14), with a GIN index.
- The adapter queries with `websearch_to_tsquery('simple', :q)`, filters by `revision_id = ANY(:allowed)` and ranks by
  `ts_rank_cd`, with ties broken by revision id, then chunk ordinal. The order is therefore deterministic.
- It is the **test oracle**: every golden question's expected citation is defined against the fixture corpus, and
  `pg-fts` must return it. A later adapter (WeKnora) passes only if it returns the same cited chunk, or one that is
  section-equivalent, for every golden question (section (h)).
- The SQLite suite (the default test database, R-14) uses a deterministic in-process `reference` adapter, also mode
  `test`: a term-overlap score over the same chunks with the same tie-break. The golden tests run against both
  adapters, on SQLite and PostgreSQL. Only the PostgreSQL run counts as exit evidence.

### Target adapter: WeKnora, evaluated by a later spike (slice 8)

WeKnora stays the candidate shared knowledge base (R-22). It is evaluated behind `RetrievalAdapter` under these
conditions, all of which must hold before it runs:
- **Pinning.**
  - Every image in the spike's compose file is pinned by digest (R-21), with a `docs/UPSTREAMS.md` entry: tag,
    digest, licence and the licences of the images (C-102, today not verified).
  - The source matches `v0.8.2` / `3e8b0bfc` (A27) unless a newer pin is recorded first.
- **Sandbox and skill installation off.** Any code-execution sandbox, agent, plugin or skill-installation feature is
  disabled in the spike's configuration, and the configuration file is committed. Whether the pinned release has such
  features, and how they are turned off, is **not verified** (C-100). The spike's first step records this from the
  source at the pin. If a feature cannot be turned off, the spike stops and reports.
- **Network.** WeKnora's containers run on an internal network with no egress. A model needed for embeddings or
  reranking is a provider entry under ADR 0005, `local` only.
- **Data.** Synthetic fixtures only (R-23, R-54).
- **Exit criteria for the spike** (they answer R-22's missing criteria):
  - parity with `pg-fts` on the golden set (section (h));
  - no chunk outside `allowed_revision_ids` in any response;
  - the citation's character span is reproducible from the stored revision text;
  - the measured index and query time on the benchmark host is recorded, without a threshold until the Admin sets
    one.

MVP-2's exit does not depend on the spike passing. If it fails, `pg-fts` remains the adapter and the result is
recorded.

## (b) Documents and revisions owned by QMS OS

### Tables (additive migrations only; R-14, R-63)

| Table | Columns (proposed) |
|---|---|
| `documents` | `id`; `doc_ref` (free text, unique per tenant; D-09 unchanged, no format validation); `title`; `owning_department_id`; `classification` (CHECK `public`/`internal`/`confidential`, required, no default); `status` (`active`, `obsolete`); created and obsoleted stamps |
| `document_revisions` | `id`; `document_id`; `revision_label` (free text, unique per document); `status` (CHECK `draft`, `approved`, `superseded`, `obsolete`); `effective_date` (required to submit); `expiry_date` (optional, after `effective_date`); `classification` (equal to or stricter than the document's); `evidence_sha256` (the original in the evidence store, required); `mime_type`; `submitted_digest` and `submitted_at` (set on submission, cleared on withdrawal or rejection); `superseded_by_revision_id`; creator and stamps |
| `document_revision_approvals` | `revision_id` (unique); `digest`; `approver_id`; `approved_at`; `effective_date` |
| `document_grants` | `role`; `max_classification`; granted and revoked stamps; CHECK constraints as in `evidence_grants` (R-51) and `workflow_grants` (R-74). No department or project scope in MVP-2 (Admin, 2026-12-08): a role's ceiling applies to every department's documents |
| `document_obsoletions` | `document_id` (unique); `revision_id` (the revision current at the time); `reason`; `proposed_by` (the process owner); `proposed_at`; `digest`; `approver_id`; `approved_at` |
| `document_chunks` | `id`; `revision_id`; `ordinal`; `section`; `page`; `char_start`; `char_end`; `text`; `sha256`; `search_vector` (PostgreSQL only) |

The document's **process owner** is the person named as owner of its owning department's process, taken from the
department head until R-4 names owners. Triggers refuse UPDATE and DELETE on `document_revision_approvals`,
`document_obsoletions` once approved, and `document_chunks`, as they do for the workflow
and evidence tables (R-52, R-58). A `document_revisions` row may change only along the transitions below; a trigger
refuses edits to an approved revision's content columns (`evidence_sha256`, `revision_label`, dates and
classification).

### Revision lifecycle

The status set is exactly `draft`, `approved`, `superseded` and `obsolete` (Admin, 2026-12-08). Submission is
recorded within `draft` (`submitted_digest` and `submitted_at` set), not as a fifth status. "Submitted" in an API
response or screen is derived from those columns.

| Transition | Who | Effect |
|---|---|---|
| create draft | an author for the document's department (R-57's author rule) | `draft`; the original must already be in the evidence store |
| submit | a contributor | digest computed and stored (below); the draft can no longer be edited |
| withdraw | a contributor | `submitted_digest` cleared; editable again |
| reject | a qualified approver | as withdraw, plus a reason; audited |
| approve | a qualified approver: `MA` or the head of the owning department (R-56), who is not a contributor (R-57), has no delegation row and has a fresh step-up | `approved`. If an earlier approved revision exists, it is marked `superseded` with `superseded_by_revision_id` set; it stays retrievable for dates before the new revision's effective date (the in-effect rule) |
| propose obsoletion | the document's process owner only | a `document_obsoletions` row with the reason and a digest; the document stays `active` and retrievable |
| approve obsoletion | a qualified approver (as for revisions) who is a **different person** from the proposer, with no delegation row and a fresh step-up, confirming the digest | the document `obsolete`, its approved revision `obsolete`; nothing is retrievable by default. Self-approval is refused (403, audited `self`) |

### Digest-bound approval (reuses ADR 0006)

The digest is the SHA-256 of the canonical JSON used for workflow versions (R-59): sorted keys, no spaces, UTF-8,
NFC-normalised strings. It covers the schema name `document_revision/1`, `doc_ref`, `title`, `revision_label`,
`effective_date`, `expiry_date`, `classification` and `evidence_sha256`.

Approval follows R-59:
- the approver confirms the digest shown;
- it must equal the stored digest and a fresh recomputation;
- each refusal rolls back and records `document.revision.approval_refused` with a reason code (`not_qualified`,
  `self`, `delegation`, `digest_mismatch`).

An obsoletion has its own digest, computed the same way over schema `document_obsoletion/1`, `doc_ref`, the current
revision's label and digest, and the reason. It is approved by the same rules, except that the proposer is the
process owner and the approver must be a different person (`self` refused). R-57's known limit (one human holding two
accounts) applies unchanged to both kinds of approval.

### In-effect rule and the approved revision filter

On a given date *d* (the application clock's today unless historical search is asked for), a revision is **in
effect** when all of these hold:
- its status is `approved` or `superseded`;
- its document is `active`;
- `effective_date <= d`;
- `expiry_date` is null or later than *d*;
- no later approved revision of the same document has `effective_date <= d`.

At most one revision per document is in effect on any date.

The default answer path searches only revisions in effect today. A revision that is approved but whose effective date
is still in the future is **not** in effect: the earlier revision answers until that date.

**Historical search** has to be asked for explicitly (`historical: true`, with an optional `as_of` date). It searches
every approved, superseded or obsolete revision the asker may read. Every citation it returns is labelled `historical`
with its status and dates. Its written response starts with the fixed line "Historical search: these sources may not
be in effect today." Draft revisions are never retrievable, historical or not.

## (c) Chunk locators and the exact citation format

### Chunking

The ingester reads the revision's original from the evidence store, after the hash check (R-53), and normalises it to
NFC text with LF line endings. That normalised text is the **revision text**; its SHA-256 is stored as `text_sha256` on
a `document_ingestions` row (one per revision and ingester version; implemented in slice 3), not on the revision,
because an approved revision's row is frozen (R-85).

**Formats (Admin, 2026-12-08):** plain text, Markdown, and DOCX by text-only extraction. Scanned PDF, XLSX and
diagrams are deferred to the WeKnora spike (R-84). DOCX extraction:
- Uses the Python standard library only (`zipfile` and `xml.etree.ElementTree`), so no new dependency or upstream entry
  is needed.
- Reads `word/document.xml` only. Headers, footers, comments, footnotes, images and embedded objects are ignored.
- Refuses before parsing: a package over the 10 MiB object limit (R-50); a `word/document.xml` over 20 MiB
  uncompressed; any XML containing a `<!DOCTYPE` declaration (this rules out entity-expansion attacks); and a password
  protected or macro-enabled package (`.docm` content types).
- Treats each paragraph (`w:p`) as one line, joining its `w:t` runs. Tracked insertions (`w:ins`) are kept and tracked
  deletions (`w:del`) are dropped, which gives the document as it would read with all changes accepted. Table cells are
  read row by row, as one paragraph each.
- A paragraph with style `Heading 1` to `Heading 9`, or text starting with a section number such as `4.2`, is a
  heading. `page` is always null for DOCX, because DOCX has no fixed pages.

The extracted text is the revision text. The DOCX original stays unchanged in the evidence store. The evidence store's
MIME allow-list (R-50; amended by R-97) gains the DOCX type
(`application/vnd.openxmlformats-officedocument.wordprocessingml.document`) in slice 3, which is a reviewed change to
R-50.

Chunks are split at headings (Markdown `#` levels, DOCX heading styles, or numbered headings such as `4.2`), then at
blank lines or paragraph ends, up to 1,200 characters. The 1,200-character limit is **provisional** (Admin,
2026-12-08) and is tuned in slice 4 against the golden questions. A chunk never crosses a heading.

```text
ChunkLocator(
  document_id, doc_ref, revision_id, revision_label,
  section,            # heading number and text, e.g. "4.2 Review of documents"; null if none
  page,               # 1-based page for paged sources; null for text sources
  char_start, char_end,   # half-open span [start, end) in the revision text, in Unicode code points
  sha256,             # SHA-256 of revision_text[char_start:char_end], UTF-8
)
```

Ingestion is deterministic: the same original and the same ingester version give the same chunks.
`document_chunks` rows are immutable. Re-chunking with a new ingester version writes new rows tagged with that version
and never edits old ones.

### Citation format (exact)

Human-readable, as it appears in `written_response`:

```text
[<doc_ref> rev <revision_label>, §<section number> | p. <page>, chars <char_start>–<char_end>, sha256:<first 12 hex>]
```

- `§<section number>` is used when `section` is set, and `p. <page>` otherwise; when both are set, `§4.2, p. 3`.
- The span uses an en dash (U+2013), with no spaces around it.
- Example: `[FXD-01 rev B, §4.2, chars 1184–1391, sha256:3f9a0c1d2b7e]`.
- A historical citation adds `; historical, superseded 2026-03-01` (or `obsolete <date>`) before the closing bracket.

Machine-readable, in `citations[]`: the full `ChunkLocator`, plus `title`, `revision_status`, `effective_date`,
`expiry_date`, `classification`, `quote` (exactly `revision_text[char_start:char_end]`, or the extracted sentence span
inside it, with its own offsets) and `historical` (boolean).

A citation is **exact** when all three hold:
- the quote equals the revision text at the stated span;
- the SHA-256 matches;
- the revision was in effect on the date asked about (or the citation is labelled historical).

## (d) Extractive cited-answer service (no LLM)

`qms_os/answers/service.py` (proposed), `generated_by = "extractive/1"`.

1. **Authorise.** Resolve the asker's principal (a person, or an agent assisting a person, R-48). Compute the allowed
   revisions: in effect (or historical, if asked), document classification at or below the asker's document-grant
   ceiling (for an agent, the stricter of its own ceiling and its person's), document `active`.
2. **Retrieve.** Call the configured adapter with `allowed_revision_ids`, limit 5. Check each hit again against the
   database.
3. **Select.**
   - Split each hit into sentences (rule-based: `.`, `?`, `!` or a line break, followed by whitespace).
   - Score each sentence by overlap with the question's terms (the `simple` normalisation and a stop-word list held
     in the repository).
   - Keep the best sentence of each of the top two chunks if its score is at or above a threshold: at least 2
     matching terms and at least 50 % of the question's content terms. The threshold is **provisional** (Admin,
     2026-12-08) and is tuned in slice 4 against the golden questions; the tuned values are recorded in R-89.
4. **Compose the written response** from a fixed template: one quoted sentence per kept chunk, each followed by its
   citation, then a "Sources" list of title, revision and effective date. The text is quoted verbatim; nothing is
   paraphrased.
5. **Compose the spoken summary** separately, from its own template. It never repeats the quote:
   - "This comes from <title>, revision <label>, in effect since <date>. The written reply has the exact wording."
   - When two sources were kept: "Two documents answer this: <title 1> and <title 2>. The written reply quotes both."
6. **No authorised source.** If no sentence passes the threshold, the reply is exactly the following text, with
   `policy_status = "no_authorised_source"` and `citations = []`:

   > No authorised source answers this question. I searched only the approved documents in effect today that you may
   > read. Ask the document owner or the quality representative.

   The spoken summary is "I found no approved document you may read that answers this." The **same** reply is given
   whether nothing matches, the matching document is above the asker's ceiling, or it exists only as a draft or a
   future revision. The reply therefore never shows that a hidden document exists (R-44).
7. **Audit.** Each answer records `answer.given` or `answer.no_authorised_source`, with the event id, the principal,
   the cited chunk ids and the adapter id. The question text, quotes and denied document ids are not recorded.

## (e) Chat simulator and the agent-channel contract

`qms_os/channels/contract.py` (proposed). The simulator is an `/api/v1/simulator/chat` route plus a CLI in mode
`simulated`. Requests and responses use exactly the types that Telegram (MVP-3) and Hermes adapters will use later.

```python
@dataclass(frozen=True)
class InboundAgentEvent:
    event_id: str                 # idempotency key; a repeat returns the stored response, no new audit event
    channel: str                  # "simulator" now; "telegram", "hermes" later
    channel_message_id: str       # e.g. a Telegram update id later
    session_id: str
    principal_ref: PrincipalRef   # person id, or agent profile id with its person; never a display name
    received_at: datetime         # timezone-aware UTC
    text: str = field(repr=False)
    historical: bool = False
    as_of: date | None = None     # only with historical
    integration_mode: str = "simulated"

@dataclass(frozen=True)
class DualPayloadAgentResponse:
    event_id: str
    response_id: str
    written_response: str         # complete, cited (section (d))
    spoken_summary: str           # separately composed; never the written text read aloud
    citations: list[Citation]
    policy_status: str            # answered | no_authorised_source | refused | held
    approval_state: str           # not_applicable (read-only answers) | draft_for_approval | approved | rejected
    revision_filter: str          # approved_in_effect | historical
    generated_by: str             # "extractive/1"
    integration_mode: str         # simulated
    trace_id: str
```

Rules:
- The principal comes from the authenticated session, never from the message text. A simulator call with an unknown
  or inactive principal is `refused`, with no answer text.
- An agent principal must be enrolled and active (R-49).
- Answers in MVP-2 are read-only, so `approval_state` is always `not_applicable`. The field is in the contract now so
  that MVP-4 drafts (external messages) can use it without a contract change.
- A consistency check runs on every response:
  - every number, date and revision label in `spoken_summary` also appears in `written_response`;
  - the summary never says "approved" for a historical or superseded source.

  A failed check returns `held` and no spoken summary (specification section 12, release blocker "voice contradicts
  text").

## (f) Hermes profiles and the skill registry: governed records only

MVP-2 adds no Hermes runtime, tool, credential or Telegram connection (C-104 not verified). It adds records that a
later runtime will read.

- **`agent_role_profiles`**: `profile_key` (`quality`, `project`); `version`; `purpose`; data-class ceiling; the skill
  versions it may use; `status` (`proposed`, `reviewed`, `approved`, `retired`); digest. A profile is attached to an
  enrolled agent (R-48) by an org admin. The attachment can only narrow the agent's ceiling, never widen it.
- **`skills` and `skill_versions`**: each version carries a manifest. Fields:
  - `purpose`;
  - `triggers`;
  - `process_owner` (a person, and the qualified approver);
  - `source_document` and `source_revision` (a `document_revisions` row that must be approved);
  - `prohibited_actions`;
  - `approval_points` (where a human must approve);
  - `tests` (fixture questions and expected outcomes);
  - `allowed_data_class`;
  - `review_due`.

  The specification's key fields (section 5) map onto these, plus `version` and `hash`.
- **Lifecycle:** `proposed` → `reviewed` → `approved` → `retired`.
  - Approval is digest-bound, as in section (b), with the process owner as approver. The author is never the
    approver.
  - A new version supersedes the old one only when approved.
  - When a skill's source revision is superseded, the skill is flagged `review_due`. It is not changed automatically.
- **Skills never grant access.** No grant, ceiling or `allowed_revision_ids` computation reads the skill or profile
  tables, and a test asserts this by mutation. A skill's `allowed_data_class` can only narrow what the agent's ceiling
  already allows.
- These records are separate from Claude Code project skills under `.claude/skills/` (CLAUDE.md). Nothing here
  installs, loads or runs a skill.

## (g) Data classes for MVP-2

The working set is `public < internal < confidential`, the same three values as R-24 and `DataClass`
(`qms_os/providers/contract.py`). They apply to:
- the classification of documents and revisions;
- document grants;
- agent and profile ceilings;
- the data class of any later model call built from a cited chunk (the chunk's revision classification).

No fourth class is added in MVP-2. Candidate organisational values (R-24) remain candidates, and "approved data
classes" stays the Admin's decision (ROADMAP *Later stages*). The fixture grants are:
- `VIEWER`: `public`;
- `AUDITOR` and department heads: `internal`;
- `MA`: `confidential`;
- `MD`: `confidential` (R-96, Admin, 2026-12-08: the same ceiling as `MA`; read only).

## (h) Test plan for the exit criteria

### Fixture corpus (fictional; `fixture-org.example`)

Application clock in the tests: **2026-12-01**. All text is written for the fixture and copies no real document.

| Document | Format | Class | Revisions (status, effective, expiry) | Content used by the golden set |
|---|---|---|---|---|
| FXD-01 Document control procedure | Markdown | internal | A (superseded, 2025-01-01); B (approved, 2026-03-01); C (draft) | B §4.2: documents are reviewed at least every 24 months; A §4.2 said 36 months; C §4.2 says 12 months |
| FXD-02 Internal audit procedure | DOCX | internal | 2 (approved, 2026-02-01) | §5.1 (style `Heading 2`): an auditor does not audit their own department; §6.3: the report is issued within 10 working days, with "15 working days" kept in the file as a tracked deletion (`w:del`) |
| FXD-03 Supplier evaluation instruction | plain text | internal | 1 (approved, 2025-06-01, expires 2026-06-30) | §3: suppliers are re-evaluated yearly (expired, so not in effect) |
| FXD-04 Corrective action procedure | Markdown | internal | 2 (approved, 2025-09-01); 3 (approved, effective 2027-01-01) | 2 §7: effectiveness is checked within 90 days; 3 §7 says 60 days (future) |
| FXD-05 Quality policy statement | plain text | public | 1 (approved, 2026-01-15) | §1: the commitment to meet customer requirements and to improve |
| FXD-06 Project Alder cost baseline | DOCX | confidential | 1 (approved, 2026-04-01) | §2: the contingency reserve is 8 % of the baseline, stated in a table cell (row "Contingency reserve", value "8 % of the baseline") |
| FXD-07 Calibration register guideline | Markdown | internal | 1 (approved, 2026-05-01; document obsolete since 2026-10-01, proposed by its process owner and approved by a second person) | §2: gauges are calibrated every 6 months |

The DOCX fixtures are generated from a script held in the repository, so their bytes are reproducible, and they are
stored with `synthetic=True` (R-54). The script is the fixture's source; the generated files are not edited by hand.

### Golden questions

Expected citations use the format in section (c). Character spans are filled in when the fixture is written, and the
test checks the span and the hash. "NAS" means the exact no-authorised-source reply.

| # | Asker (role) | Question | Expected result | Criterion |
|---|---|---|---|---|
| G1 | AUDITOR | How often must controlled documents be reviewed? | quote from FXD-01 rev B §4.2 ("24 months") | exact citation; revision filter |
| G2 | AUDITOR | What is the document review interval? (historical, as of 2025-06-01) | FXD-01 rev A §4.2 ("36 months"), labelled historical, superseded 2026-03-01 | revision filter (historical) |
| G3 | MA | Is the draft 12-month review interval in force? | FXD-01 rev B §4.2 only; never rev C (draft) | revision filter |
| G4 | AUDITOR | May an auditor audit their own department? | FXD-02 rev 2 §5.1 | exact citation |
| G5 | AUDITOR | Within how many working days is the audit report issued? | FXD-02 rev 2 §6.3 ("10 working days") | exact citation |
| G6 | AUDITOR | How often are suppliers re-evaluated? | NAS (FXD-03 expired 2026-06-30) | revision filter |
| G7 | MA | Within how many days is corrective-action effectiveness checked? | FXD-04 rev 2 §7 ("90 days"); never rev 3 (effective 2027-01-01) | revision filter |
| G8 | MA | Same question as G7, with the clock set to 2027-01-02 | FXD-04 rev 3 §7 ("60 days") | revision filter |
| G9 | VIEWER | What does the quality policy commit to? | FXD-05 rev 1 §1 | exact citation; cross-role (public) |
| G10 | MA | What is the Project Alder contingency reserve? | FXD-06 rev 1 §2 ("8 %") | exact citation (confidential, permitted) |
| G11 | AUDITOR | What is the Project Alder contingency reserve? | NAS, identical byte for byte to the reply for a non-existent topic | cross-role denial |
| G12 | VIEWER | How often must controlled documents be reviewed? | NAS (FXD-01 is internal, VIEWER's ceiling is public) | cross-role denial |
| G13 | agent of an MA, agent ceiling `internal` | What is the Project Alder contingency reserve? | NAS (the agent's ceiling is stricter than its person's) | cross-role denial (agents) |
| G14 | AUDITOR | How often are gauges calibrated? | NAS (FXD-07 obsolete) | revision filter |
| G15 | AUDITOR | What colour are the office walls? | NAS | no unsupported answer |
| G16 | AUDITOR | Is the audit report issued within 15 working days? | FXD-02 rev 2 §6.3 quoting "10 working days"; the quote never contains the deleted "15" (DOCX tracked deletion dropped) | exact citation (DOCX) |
| G17 | MA | Which row of the Project Alder cost baseline gives the contingency reserve? | FXD-06 rev 1 §2, the table cell text "Contingency reserve" and "8 % of the baseline" | exact citation (DOCX table) |

### Tests per criterion

- **Exact cited answer:**
  - For G1, G4, G5, G9, G10, G16 and G17 (G4, G5, G10, G16 and G17 over DOCX fixtures), the quote equals the
    revision text at the cited span, the SHA-256 matches, and the
    written citation string equals the expected string byte for byte.
  - The spoken summary is different from the written text and passes the consistency check.
  - Runs on both adapters; on PostgreSQL for the exit evidence.
- **Approved revision filter:**
  - G2, G3, G6, G7, G8 and G14 pass.
  - A property test over random clock dates checks that at most one revision per document is ever cited by default.
  - Mutations that must be caught: removing the effective-date check; removing the draft exclusion.
- **Cross-role denial:**
  - G11, G12 and G13 pass. Each NAS reply equals G15's reply byte for byte, and the response time is not used as a
    signal (no early return before retrieval).
  - An adapter that ignores `allowed_revision_ids` (a test double) is caught by the service's re-check and audited as
    `retrieval.adapter_violation`.
  - A mutation removing the re-check is caught.
- **Idempotency and the simulator:** resending G1's `event_id` returns the same `response_id` and writes no new audit
  event.

## Consequences

- MVP-2 can show all three exit criteria with QMS-owned code on synthetic fixtures, in `test` and `simulated` modes,
  without verifying any WeKnora or Hermes claim first.
- WeKnora gets an exact, repeatable acceptance test (the golden set) before it is adopted.
- **"Mixed document fixtures"** (Admin, 2026-12-08, R-94): the baseline ingester reads plain text, Markdown and DOCX
  (text only). Scanned PDF, XLSX and diagrams are deferred to the WeKnora spike. The images inside a DOCX and any PDF
  are not read in MVP-2. This narrows the specification's corpus for the MVP-2 exit. The evidence store's MIME
  allow-list (R-50) gains DOCX in slice 3.
- The interim evidence store stays synthetic only. R-15 is still owed before any real document.
- Admin web screens for documents and the simulator are not part of this ADR. A later slice can add them using ADR
  0007's patterns.

## Admin's answers to the open questions (2026-12-08)

These are applied above. The ADR was accepted with them on 2026-12-08 (pull request #49).

1. **Formats (R-94):** the baseline reads plain text, Markdown and DOCX (text-only extraction). Scanned PDF, XLSX and
   diagrams are deferred to the WeKnora spike. At least two fixtures are DOCX (FXD-02 and FXD-06); golden questions
   G16 and G17 test DOCX extraction.
2. **Statuses (R-85):** keep the four statuses. Submission is recorded within `draft`.
3. **Threshold and passage size (R-88, R-89):** at least 2 matching terms and 50 % of content terms, and 1,200
   characters, are accepted as provisional. Both are tuned in slice 4 against the golden questions.
4. **Obsoletion (R-86):** proposed by the document's process owner and approved by a different person, with
   digest-bound approval as for revisions; self-approval is refused.
5. **Document grants (R-93):** no department scope in MVP-2; role ceilings only.

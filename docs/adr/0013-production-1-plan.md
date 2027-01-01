# ADR 0013 — Production-1: what is there, the slices, and when it is finished

- Status: **Accepted** (Admin, 2027-01-01, via pull request #111), with R-173 to R-182 in `docs/DECISIONS.md`: option A of
  each, except R-181: B. Proposed by Claude Code on the same day, on the Admin's order. Documents only; nothing is built.
  Each slice starts only on the Admin's word.
- Related: `docs/SPECIFICATION.md` sections 3 to 14 (line 168 names Production-1, line 172 the release blockers);
  D-07, D-08, D-12 to D-16, R-4, R-9, R-15, R-24, R-27, R-60, R-131, R-136, R-150, R-152, R-154, R-158, R-160, R-161,
  R-168, R-172; ADR 0011 and ADR 0012; `docs/MVP4-EXIT.md`.
- How to read it: section 1 was read from the code at `76ff54a`, file by file. Sections 2 to 4 are the accepted plan. Job titles
  are generic examples; no real organisation or person is described. "Nothing" means that a search of the code found
  nothing.

## 1. What is there

### 1.1 The nine parts

Paths are under `apps/api/qms_os/` unless the row says otherwise.

| Part | In the code today | Missing |
|---|---|---|
| **Model registry** | Adapters are listed in code, and only simulated ones exist (`providers/registry.py:45`). Every call passes one gateway with 3 data classes, an allow-list, the cloud switch and the approval check (`providers/gateway.py:42`, `:180`). The allow-list and a log of calls are tables (`models.py:770`, `:800`). A local model needs a proposal and an approval by the position above (`connectors/model.py:51`). Speech adapters are separate (`providers/speech.py`) | What a model can do (context length, tool calls, fixed output form, images, parallel calls); which model serves which task (answers, routing, ranking, embeddings, reading scans, speech); measured results; counts of use and time in the log, and a limit; a screen for the allow-list (only *Connections* has one) |
| **Approved role skill packs** | Skill versions with a digest, proposal, review and approval; a flag when the source revision is replaced (`skills/service.py`, `skills/digest.py:16`). Three profiles: quality, project, complaint intake (`skills/service.py:67`). One synthetic pack (`skills/pack.py`) | Packs for the other functions of specification section 5; edition; form of input and output; running a skill's own tests. `review_due` is stored and shown, but nothing happens when it has passed (`skills/service.py:181`). No agent runs a skill (R-137) |
| **RACI** (who does the work, who answers for it, who is asked, who is told) | Nothing: no table, no screen, no `docs/RACI.md`. Near to it: one role per workflow step (`workflow/graph.py:20`) and the powers of a position, with one kind of subject (`structure/rules.py:46`) | The chart itself, its approval, and a check of workflows against it |
| **ISO edition mapping** | One free text field on a finding (`models.py:168`). No list of editions | A list of editions with their period of use; the link from documents, workflows and skills to an edition; the clause mapping, which needs the licensed text |
| **Audit and management review** | Audit programme, auditor assignment, findings, corrective actions, a monthly report and a dashboard (`services/program.py`, `services/findings.py`, `services/reports.py:53`, `:83`), and a risk register. Three things are held until they are decided: an audit report with a disagreement (`services/findings.py:101`; D-12), closing a risk (`services/risks.py:240`; D-15) and the gates of a project risk outside demo and test (`services/risks.py:62`; D-16) | Management review: nothing but the words in one routing rule (`routing/rules.py:77`) |
| **Calendar and delegation** | Monday to Friday, fixed, for audits and findings (`rules/calendar.py:21`). A saved working week, time zone and holidays, used for approval limits only (`structure/rules.py:209`). Deputies of a position with dates (ADR 0012). An older table of delegations that only blocks approvers and that only the test start-up fills (`models.py:636`, `documents/service.py:99`) | Absences of people; one calendar for everything; a check of absence and working days in workflows (R-60) |
| **Workflow simulation** | Nothing. A completeness check (`workflow/validator.py`), with due dates in calendar days (`:162`) and a check that somebody holds each role (`:185`); a case records who does what, but its steps do not run (`workflow/cases.py:91`) | A trial run that shows dates, people and gaps before approval |
| **Security reviews** | Seven read-only review skills (`.claude/skills/`, repository root), among them separation of duties, knowledge integrity and workflow completeness. Secret scan, licence check and package audit in CI | From the list in the specification: reviews of model providers, of connections, of skills, of ISO gaps, and of security as a whole; `docs/SECURITY.md` and `docs/SKILL_CATALOG.md` |
| **Data-loss rules** | Parts only: data classes at the model gateway; four kinds of text refused for memory and for notes of a vault (`memory/rules.py:27`, `:53`; `memory/service.py:277`; `vault/service.py:120`); a message leaves only after its exact text is approved, and its sender is simulated (R-136) | One written rule for everything that leaves; a check of the text and attachments of a message draft. The data classes are still candidates (R-24) |

### 1.2 Where the specification is overtaken

| The specification says | What holds now |
|---|---|
| A registry of "all approved providers" with OpenRouter and other cloud models, spend policies and cost controls (lines 51, 55, 168) | Local models only, without keys or subscriptions (R-168). "Cost" becomes use, time and load of this computer. The cloud switch stays in the code, switched off |
| Dual control on every change of a provider (line 53) | A connection and a local model need a proposal and the approval of the position above (R-155, R-160, R-168). One admin alone can still widen the allow-list; R-25 leaves that open until a real adapter exists |
| Time-limited delegation as part of a person's rights (line 53) | Deputies of a position, with dates (ADR 0012). A deputy gets no right to approve quality matters. The older table stays as it is |
| A RACI by role (lines 51, 57) | Positions exist since ADR 0012, so a chart can name positions instead of people or role codes (R-173) |
| Backup and restore only in Production-2 (line 170) | "Missing ability to restore" is also a release blocker (line 172), and no restore was ever tried. A small restore test belongs here; the independent drill stays in Production-2 |
| Hermes runs the approved skills (line 65) | No agent runtime exists and none is approved (R-137). A skill pack is a set of checked records |
| A mapping to ISO 9001:2026 (lines 61, 168) | Not before the licensed text is there. Nothing here contains a clause or claims a certification |

## 2. Slices

Each slice is one pull request. **A** can be built now, with invented data, without the graphics card and without another
person. **B** needed a decision of the Admin, taken on 2027-01-01 (R-173 to R-182). **C** waits for something from outside. Invented data stays invented:
no slice makes QMS OS ready for real people or documents by itself.

### 2.1 A: can be built now, in this order

| Slice | What it adds | Exit (a test shows it) |
|---|---|---|
| **P1-1** Audit trail fixed in the database (built 2027-01-01, R-184 Proposed) | Triggers on `audit_events`, as evidence and workflow tables already have | On PostgreSQL, changing, deleting or emptying the table fails, and writing a new event works. The owner of the database can still remove a trigger; the exit record says so |
| **P1-2** Backup tried by a restore | A backup of the database and the folder of originals, with one copy on another device (R-182), and a restore into an empty database and folder | After the restore every table has the same number of rows, every original the same checksum, and a changed file is reported. The script refuses a target that is not empty |
| **P1-3** Pages in the lists | Complaints, CAPAs, message drafts, findings and risks in pages, by the rule of R-172 | With 45 invented complaints each appears exactly once over three pages; a person without access sees none and learns no number |
| **P1-4** Search in these lists | Words and status, on the server, only within what the person may read | A search finds the planted complaint; the same search by a person without access gives the same answer as for a word that does not exist |
| **P1-5** Two missing screens | Register a complaint by hand; write and revise a message draft. The routes exist (`api/complaint_routes.py:60`, `api/draft_routes.py:55`, `:75`); R-152 asks for an R entry | A browser test registers a complaint with evidence, and another revises a draft, after which the old approval no longer fits |
| **P1-6** One list "Waiting for me" | Everything that waits for the signed-in person, with its age and its limit where one is saved | For each kind of approval, the invented approver sees it, the proposer does not, and it goes when it is decided |
| **P1-7** Workflow trial run | Steps with dates from the saved working week and holidays, the people for each step, and gaps. Absences follow in P1-15 | The same workflow with one more holiday ends one working day later; a step without a person is named; no row is written except the audit event |
| **P1-8** List of editions | Name, year, period of use and the contracts it applies to, for invented standards; links from workflows and skills. No clause | A case dated before the change gets the old edition, one after it the new one; a date without an edition is refused |
| **P1-9** Skill versions checked further | Edition, form of input and output, and an effect of `review_due` | A skill past its review date is flagged and cannot be attached; an input in the wrong form is refused |
| **P1-10** What a model can do, and for which task | Stated abilities per model, and one model per task, with the simulated providers only | A task that needs a fixed output form refuses a model that does not state it; no model without approval can be assigned |
| **P1-11** Use of models, and their screen | Count of calls, size and time in the log, without any text; a screen for the allow-list | 10 simulated calls give exactly 10 counted calls; the log holds no word of a prompt; the screen shows what the server refuses |
| **P1-12** Review skills | Read-only reviews of model providers, connections and skills; `docs/SECURITY.md` and `docs/SKILL_CATALOG.md` | On an invented database with planted faults each review names every fault and writes nothing |

**Why this order.** P1-1 and P1-2 protect what is already stored, and every later slice adds data. P1-3 to P1-6 make the
screens usable with more than a few rows, and later slices use the same lists. P1-7 and P1-8 come next because P1-9 and
most B slices build on them. P1-9 to P1-12 are records and checks that gain their full use only with a real model
and real procedures, so they come last.

### 2.2 B: opened by a decision of the Admin (2027-01-01)

| Slice | What it adds | Decision | Exit (a test shows it) |
|---|---|---|---|
| **P1-13** RACI chart | Who does, answers for, is asked and is told, per activity; approved and versioned | R-173 | An activity with nobody or two to answer for it is refused; an old version stays readable |
| **P1-14** RACI in workflows | The completeness check and the trial run compare a workflow with the chart (after P1-7, P1-13) | R-173 | A planted step done by the wrong position is named |
| **P1-15** Absences | Dates of absence, and their effect on dates in the trial run (after P1-7) | R-174 | An absent approver moves the date or is named as a gap; the deputy still cannot approve a quality matter |
| **P1-16** Management review | A meeting record with its inputs, decisions, owners and dates | R-175 | A record changed after signing no longer counts as signed; a decision without an owner is refused |
| **P1-17** Check of outgoing messages | A check of text and attachments before approval and again before sending, with the release of R-176 and patterns tuned for messages ("pin: 5 mm" and long web addresses are no credentials) | R-176 | A draft with a planted password never reaches the outbox; one with a confidential attachment reaches it only after the release; a quoted reply does too |
| **P1-18** Trained auditor with approval | The Quality Manager approves the mark; the holder of the topmost position does, if the Quality Manager proposes or receives it | R-177 | One person alone cannot create a person who may verify a complaint |
| **P1-19** Disagreement in an audit | A way out for a held report | R-178 | The report goes out only by the decided way, and the disagreement stays readable in it |
| **P1-20** Closing a risk | The closing step that is held today | R-179 | The owner alone cannot close a risk |
| **P1-21** Project managers | Assignment of a project manager with dates | R-180 | A project risk passes only with an assigned manager; the history stays |
| **P1-23** Store for originals | The protected folder on the computer that runs QMS OS, behind the interface that exists (`evidence/local.py:87`) | R-182 | The same tests pass on it, and P1-2 restores it from the copy on the other device |

P1-22 (one calendar for audits) is dropped: audits stay on Monday to Friday (R-181 B). Its number is not used again.

### 2.3 C: wait for something from outside

| Slice | Waits for | Exit (a test shows it) |
|---|---|---|
| **P1-24** A pace in the Gmail adapter, and a first sync that can be continued | The live mail test of the Admin | Against the local fake, 6,000 messages arrive over several starts, each once, and the pace is never exceeded |
| **P1-25** Reminders by e-mail | A live sender (R-136) and its mailbox | One reminder per waiting approval and day, without the content of the matter |
| **P1-26** First local model, with measured results | The end of the Founder-OS testing, a model, and R-27 (R-168) | The registry shows the measured results of exactly the approved digest; another digest is refused |
| **P1-27** Real role packs | Real procedures and named process owners (R-4, R-150) | Each skill names an approved procedure and revision, and its owner approved it |
| **P1-28** Mapping to ISO 9001:2026 | The licensed text and a qualified person who checks it | Every mapping has a named checker; one that is not checked cannot be used in an answer |

Closing the stage is a last pull request with an exit record, as for the earlier stages. WeKnora and Hindsight keep their
numbers, slices 15 and 16 of MVP-4; what was read about them is in `docs/UPSTREAMS.md`.

## 3. The open points of the order

| Point | Answer |
|---|---|
| Registering a complaint by hand; writing a message draft | P1-5 (A) |
| Does marking a trained auditor need an approval? | P1-18 (B), R-177 |
| Search in the lists | P1-3, then P1-4 (A) |
| A pace in the Gmail adapter, and a first sync that can be continued | P1-24 (C). It could be built against the fake today, but the live test shows how Google really answers, and *Next tasks* in `docs/HANDOFF.md` puts it after that test. Nobody needs it before a mailbox with more than 5,000 messages (`services/mail_sync.py:85`, `mail/gmail.py:175`) |
| Reminders for waiting approvals | On the screen: P1-6 (A). By e-mail: P1-25 (C), because no message can leave yet |
| Append-only audit events in the database | P1-1 (A), built (R-184); the owner of the database can still remove a trigger |
| A restore drill for the backup | P1-2 (A). The independent drill stays in Production-2 |

## 4. When Production-1 is finished

1. A trial run of a workflow in an invented organisation names every planted gap in people, absences, holidays and RACI,
   and changes no record.
2. A management review built from that organisation's audits, complaints and risks counts only when top management has
   signed exactly that version.
3. A model, skill version or edition that is not approved or not in force on the day is refused, each with its reason.
4. A message draft with a planted secret, or with a planted confidential attachment without that release (R-176), never
   reaches the outbox.
5. A backup restored into an empty database and store gives the same records, originals and audit trail, and the database
   refuses to change that trail.
6. The exit record names the local model, the real role packs and the ISO 9001:2026 mapping each as proven by its own
   slice or as not claimed, and claims no certification.

Sentence 1 needs P1-7, P1-14 and P1-15; 2 needs P1-16; 3 needs P1-8 to P1-10; 4 needs P1-17; 5 needs P1-1 and P1-2.
The stage can therefore end without any C slice; the decisions it needs (R-173 to R-176) are taken.

## 5. What this plan does not do

- It decides nothing beyond R-173 to R-182. D-07, D-08 and D-13 stay open and block no slice here: the rating scale of risks, the valid version of
  the procedure for documents, and the pairing of auditors are values or advice that the organisation sets.
- D-14 (how long records are kept) and the named owners of R-4 stay open. Real people, documents, mails or complaints need
  them, and also the points under *Before real people, documents, mails or complaints* in `docs/HANDOFF.md`.
- The review skills of P1-12 do not replace an independent security review. That one is in Production-2.

// Complaints and CAPAs (MVP-4 slice 12; ADR 0011 (m), (j); R-138 A, R-135 A, R-146): the lists, the details with their
// transitions, and the actions of the specification's section 9 states. Both kinds have the same fields and the same
// state machine, so they share this file. An action is offered by the record's status alone (mvp4Screens.json, checked
// against the API's own tables by apps/api/tests/test_mvp4_screens.py), to everyone who can open the record: the
// server decides who may act and every refusal (`self`, `not_qualified`, `stale_version`, `capa_open`, ...), and the
// screen shows it as returned. Each action sends the version and the full digest shown, and its own fields
// (digestForm.tsx). A complaint that rests on mail also has the form that drafts a reply to it (ComplaintReply.tsx,
// R-163); the complaint never shows that a reply exists (R-151). Not here: registering a complaint by hand (R-152);
// registering one from a mail proposal is on the mailbox owner's own screen (ScopeProposals.tsx). People and evidence
// are shown by id, as on the record screens (R-122).
import { useCallback, useEffect, useState } from "react";

import { get } from "./api";
import { ReplyForm } from "./ComplaintReply";
import { type Act, DigestForm } from "./digestForm";
import screens from "./mvp4Screens.json" with { type: "json" };
import { Done, listOf, show } from "./Records";
import { ErrorMessage, useRows } from "./ui";

type Kind = "complaint" | "capa";
type Action = keyof typeof screens.actions;
type Field = "owner_id" | "note" | "proposal" | "due_date" | "summary" | "detail";

const PATHS: Record<Kind, string> = { complaint: "/api/v1/complaints", capa: "/api/v1/capas" };
const NAMES: Record<Kind, string> = { complaint: "complaint", capa: "CAPA" };
const TITLES: Record<Action, string> = { triage: "Triage", propose: "Propose an action for",
  check_evidence: "Check the evidence of", submit: "Submit for human review", approve: "Approve", reject: "Reject",
  execute: "Record the execution of", verify: "Verify independently", rework: "Send to rework", close: "Close",
  raise_capa: "Raise a CAPA from", block: "Block", unblock: "Unblock" };

export type WorkItem = { id: number; version: number; status: string; summary: string; detail: string;
  owner_id: number | null; proposal: string | null; due_date: string | null; overdue: boolean;
  blocked_from: string | null; approved_by_id: number | null; verified_by_id: number | null;
  closed_by_id: number | null; created_by_id: number; created_at: string; updated_at: string; digest: string;
  evidence?: { kind: string; ref_id: number; sha256: string }[]; capa_ids?: number[]; mail_proposal_id?: number | null;
  complaint_id?: number };
export type Transition = { id: number; action: string; from_status: string | null; to_status: string;
  version: number; actor_id: number; authority: string; confirmed_digest: string | null;
  payload: { fields: Record<string, unknown> }; payload_digest: string; result_digest: string; at: string };

/** The actions the record's status offers (display only: the server decides). */
function offered(kind: Kind, status: string): Action[] {
  return (Object.keys(screens.actions) as Action[])
    .filter((a) => screens.actions[a].from.includes(status) && (kind === "complaint" || a !== "raise_capa"));
}

const person = (id: number | null) => (id === null ? "—" : `person ${String(id)}`);
const text = (v: unknown): string => (typeof v === "string" ? v : JSON.stringify(v));

function FieldInput({ field, required, value, onChange }: { field: Field; required: boolean; value: string;
  onChange: (v: string) => void }) {
  const label = { owner_id: "Owner (person id)", note: required ? "Note" : "Note (optional)", proposal: "Proposal",
    due_date: "Due date", summary: "CAPA summary", detail: "CAPA detail" }[field];
  const props = { value, required, onChange: (e: { target: { value: string } }) => onChange(e.target.value) };
  return (
    <label>{label}
      {field === "proposal" || field === "detail" ? <textarea rows={3} cols={80} maxLength={4000} {...props} />
        : field === "owner_id" ? <input type="number" min={1} step={1} {...props} />
          : field === "due_date" ? <input type="date" {...props} />
            : <input maxLength={field === "summary" ? 300 : 1000} {...props} />}
    </label>
  );
}

function ActionForm({ kind, item, action, busy, act, onDone }: { kind: Kind; item: WorkItem; action: Action;
  busy: boolean; act: Act; onDone: (message: string) => void }) {
  const [values, setValues] = useState<Partial<Record<Field, string>>>({});
  const spec = Object.entries(screens.actions[action].fields) as [Field, boolean][];
  const fields = Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "")
    .map(([f, v]) => [f, f === "owner_id" ? Number(v) : v]));
  return (
    <DigestForm name={`${TITLES[action]} ${NAMES[kind]} ${String(item.id)}`} button="Confirm this digest"
      digest={item.digest} version={item.version} fields={fields} busy={busy} act={act} onDone={onDone}
      path={`${PATHS[kind]}/${String(item.id)}/${action.replace("_", "-")}`}>
      {spec.map(([field, required]) => (
        <FieldInput key={field} field={field} required={required} value={values[field] ?? ""}
          onChange={(v) => setValues({ ...values, [field]: v })} />
      ))}
    </DigestForm>
  );
}

function History({ rows }: { rows: Transition[] }) {
  return (
    <table aria-label="Transitions">
      <thead><tr><th>Version</th><th>Action</th><th>From</th><th>To</th><th>By</th><th>Authority</th><th>At</th>
        <th>Recorded</th><th>Digest confirmed</th><th>Digest of the action</th><th>Digest after</th></tr></thead>
      <tbody>
        {rows.map((t) => (
          <tr key={t.id}>
            <td>{t.version}</td><td>{t.action}</td><td>{show(t.from_status)}</td><td>{t.to_status}</td>
            <td>{person(t.actor_id)}</td><td>{t.authority}</td><td>{t.at}</td>
            <td>{listOf(Object.entries(t.payload.fields).map(([k, v]) => `${k}: ${text(v)}`))}</td>
            <td><code>{show(t.confirmed_digest)}</code></td><td><code>{t.payload_digest}</code></td>
            <td><code>{t.result_digest}</code></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ItemView({ kind, id, onChanged }: { kind: Kind; id: number; onChanged: () => void }) {
  const load = useCallback(async () => {
    const item = await get<WorkItem>(`${PATHS[kind]}/${id}`);
    const transitions = await get<Transition[]>(`${PATHS[kind]}/${id}/transitions`);
    return { item, transitions };
  }, [kind, id]);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  const i = rows?.item;
  const mail = kind === "complaint" ? (i?.evidence ?? []).filter((e) => e.kind === "mail_message") : [];
  const doing: Act = (action) => { setMessage(null); return act(action); };
  const title = `${kind === "capa" ? "CAPA" : "Complaint"} ${String(id)}`;
  return (
    <article aria-label={title}>
      <h3>{title}</h3>
      <button type="button" disabled={busy} onClick={() => { setMessage(null); void reload(); }}>Read again</button>
      <ErrorMessage error={error} />
      <Done message={message} />
      {i && (
        <>
          <dl aria-label={`${title} details`}>
            <dt>Status</dt><dd>{i.status}{i.overdue && " (overdue)"}</dd>
            {i.blocked_from !== null && <><dt>Blocked from</dt><dd>{i.blocked_from}</dd></>}
            <dt>Version</dt><dd>{i.version}</dd>
            <dt>Digest</dt><dd><code aria-label="Digest">{i.digest}</code></dd>
            <dt>Summary</dt><dd>{i.summary}</dd>
            <dt>Detail</dt><dd>{i.detail}</dd>
            <dt>Owner</dt><dd>{person(i.owner_id)}</dd>
            <dt>Proposal</dt><dd>{show(i.proposal)}</dd>
            <dt>Due date</dt><dd>{show(i.due_date)}</dd>
            <dt>Approved by</dt><dd>{person(i.approved_by_id)}</dd>
            <dt>Verified by</dt><dd>{person(i.verified_by_id)}</dd>
            <dt>Closed by</dt><dd>{person(i.closed_by_id)}</dd>
            <dt>Created</dt><dd>{i.created_at} by {person(i.created_by_id)}, last changed {i.updated_at}</dd>
            {kind === "capa" ? <><dt>Complaint</dt><dd>{show(i.complaint_id)}</dd></> : (
              <>
                <dt>CAPAs raised</dt><dd>{listOf(i.capa_ids ?? [])}</dd>
                <dt>Mail proposal</dt><dd>{show(i.mail_proposal_id)}</dd>
                <dt>Evidence</dt>
                <dd><ul aria-label="Evidence">{(i.evidence ?? []).map((e) => (
                  <li key={`${e.kind}-${String(e.ref_id)}`}>{e.kind} {e.ref_id}, SHA-256 <code>{e.sha256}</code></li>
                ))}</ul></dd>
              </>
            )}
          </dl>
          {offered(kind, i.status).map((action) => (
            <ActionForm key={`${action}-${String(i.version)}`} kind={kind} item={i} action={action} busy={busy}
              act={doing} onDone={(m) => { setMessage(m); onChanged(); }} />
          ))}
          {mail.length > 0 && <ReplyForm complaintId={id} mail={mail} busy={busy} act={doing} onDone={setMessage} />}
          <History rows={rows.transitions} />
        </>
      )}
    </article>
  );
}

function ItemList({ kind, title, none }: { kind: Kind; title: string; none: string }) {
  const load = useCallback(() => get<WorkItem[]>(PATHS[kind]), [kind]);
  const { rows, error, reload } = useRows(load);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label={title}>
      <h2>{title}</h2>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>{none}</p>}
      {rows && rows.length > 0 && (
        <table aria-label={`${title} list`}>
          <thead><tr><th>Id</th><th>Summary</th><th>Status</th><th>Version</th><th>Owner</th><th>Due date</th>
            <th>Digest</th><th /></tr></thead>
          <tbody>
            {rows.map((i) => (
              <tr key={i.id}>
                <td>{i.id}</td><td>{i.summary}</td><td>{i.status}{i.overdue && " (overdue)"}</td><td>{i.version}</td>
                <td>{person(i.owner_id)}</td><td>{show(i.due_date)}</td>
                <td><code aria-label={`Digest of ${NAMES[kind]} ${String(i.id)}`}>{i.digest}</code></td>
                <td><button type="button" aria-label={`Open ${NAMES[kind]} ${String(i.id)}`}
                  onClick={() => setOpen(i.id)}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open !== null && <ItemView key={open} kind={kind} id={open} onChanged={() => void reload()} />}
    </section>
  );
}

export function Complaints() {
  return <ItemList kind="complaint" title="Complaints" none="No complaint you may read." />;
}

export function Capas() {
  return <ItemList kind="capa" title="CAPAs" none="No CAPA you may read." />;
}

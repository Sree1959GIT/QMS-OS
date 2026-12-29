// From mail to complaint (MVP-4 clean-up slice; ADR 0011 cases M4 and M8; R-144, R-151, R-163): the owner of an active
// mailbox scope opens its proposals (GET /api/v1/mailbox-scopes/{id}/proposals) and registers a complaint from a
// complaint proposal that is still to be decided (POST /api/v1/complaints/from-mail-proposal, a fresh step-up). Shown is
// what the proposals route returns and nothing else of the message: the short quote each proposal cites, with the value
// the rules took from it, is the only mail text on any screen (it narrows R-152's "No screen shows a mail message,
// subject or sender"; R-163). The person writes the summary and the
// detail themselves: the form starts empty and copies no mail text. The plain accept and discard are not offered here.
// A stored message the parser refuses now has no quote; its proposals say "not readable" (R-165).
// The server decides every request; after a refusal nothing is loaded again by itself and what was typed stays.
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Act } from "./digestForm";
import { Done, show } from "./Records";
import { ErrorMessage, useRows } from "./ui";
import type { WorkItem } from "./WorkItems";

const SCOPES = "/api/v1/mailbox-scopes";
const FROM_MAIL = "/api/v1/complaints/from-mail-proposal";

export type MailProposal = { id: number; sha256: string; rules: string; parser: string; kind: string;
  span: [number, number]; value: string; status: string; decided_by_id: number | null; decided_at: string | null;
  created_at: string; folder: string; readable: boolean; quote: string | null };

const canBecomeComplaint = (p: MailProposal) => p.kind === "complaint" && p.status === "proposed";

function ComplaintForm({ scopeId, proposalId, busy, act, onDone }: { scopeId: number; proposalId: number;
  busy: boolean; act: Act; onDone: (message: string) => void }) {
  const [summary, setSummary] = useState("");
  const [detail, setDetail] = useState("");
  const name = `Register a complaint from mail proposal ${String(proposalId)}`;

  async function submit(e: FormEvent) {
    e.preventDefault();
    let complaint: WorkItem | undefined;
    if (await act(async () => {
      complaint = await post<WorkItem>(FROM_MAIL, { scope_id: scopeId, proposal_id: proposalId, summary, detail });
    })) {
      onDone(`Complaint ${String(complaint?.id)} registered from mail proposal ${String(proposalId)}. It is listed `
        + "under \"Complaints\".");
    }
  }
  return (
    <form aria-label={name} onSubmit={(e) => void submit(e)}>
      <h4>{name}</h4>
      <p>Write the summary and the detail in your own words. The message is kept as the complaint&apos;s evidence;
        registering accepts the proposal, once and finally.</p>
      <label>Summary
        <input value={summary} required maxLength={300} onChange={(e) => setSummary(e.target.value)} /></label>
      <label>Detail
        <textarea value={detail} required rows={3} cols={80} maxLength={4000}
          onChange={(e) => setDetail(e.target.value)} /></label>
      <button type="submit" disabled={busy}>Register complaint</button>
    </form>
  );
}

export function ScopeProposals({ scopeId }: { scopeId: number }) {
  const load = useCallback(() => get<MailProposal[]>(`${SCOPES}/${String(scopeId)}/proposals`), [scopeId]);
  const { rows, error, busy, reload, act } = useRows(load);
  const [chosen, setChosen] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  const title = `Mail proposals of mailbox scope ${String(scopeId)}`;
  const open = rows?.find((p) => p.id === chosen && canBecomeComplaint(p));
  return (
    <article aria-label={title}>
      <h3>{title}</h3>
      <p>What fixed rules found in your mail, each with the words it was found in. A proposal changes nothing until you
        decide.</p>
      <button type="button" disabled={busy} onClick={() => { setMessage(null); void reload(); }}>Read again</button>
      <ErrorMessage error={error} />
      <Done message={message} />
      {rows && rows.length === 0 && <p>No proposal in this scope.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="Mail proposal list">
          <thead><tr><th>Id</th><th>Kind</th><th>Value</th><th>Quote</th><th>Folder</th><th>Message (SHA-256)</th>
            <th>Characters</th><th>Rules</th><th>Found</th><th>Status</th><th>Decided</th><th /></tr></thead>
          <tbody>
            {rows.map((p) => (
              <tr key={p.id}>
                <td>{p.id}</td><td>{p.kind}</td><td>{p.value}</td>
                <td>{!p.readable ? "not readable" : p.quote === null ? "not available" : <q>{p.quote}</q>}</td>
                <td>{p.folder}</td>
                <td><code>{p.sha256}</code></td><td>{p.span.join(" to ")}</td><td>{p.rules}, {p.parser}</td>
                <td>{p.created_at}</td><td>{p.status}</td>
                <td>{p.decided_at === null ? "no" : `${p.decided_at} by person ${show(p.decided_by_id)}`}</td>
                <td>{canBecomeComplaint(p) && <button type="button" disabled={busy}
                  aria-label={`Write a complaint from mail proposal ${String(p.id)}`}
                  onClick={() => { setMessage(null); setChosen(p.id); }}>Write a complaint</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open && <ComplaintForm key={open.id} scopeId={scopeId} proposalId={open.id} busy={busy}
        act={(a) => { setMessage(null); return act(a); }} onDone={setMessage} />}
    </article>
  );
}

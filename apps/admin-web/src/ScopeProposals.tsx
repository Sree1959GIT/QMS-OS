// From mail to complaint (MVP-4 clean-up slice; ADR 0011 cases M4 and M8; R-144, R-151, R-163): the owner of an active
// mailbox scope opens its proposals (GET /api/v1/mailbox-scopes/{id}/proposals) and registers a complaint from a
// complaint proposal that is still to be decided (POST /api/v1/complaints/from-mail-proposal, a fresh step-up). Shown is
// what the proposals route returns and nothing else of the message: the short quote each proposal cites, with the value
// the rules took from it, is the only mail text on any screen (it narrows R-152's "No screen shows a mail message,
// subject or sender"; R-163). The person writes the summary and the
// detail themselves: the form starts empty and copies no mail text. The plain accept and discard are not offered here.
// A stored message the parser refuses now has no quote; its proposals say "not readable" (R-165).
// "Sync now" (R-169) fetches new mail through the owner's own routes (GET and POST /api/v1/mailbox-scopes/{id}/sync,
// R-143: no step-up). Only this press starts a sync; opening the view reads the state only. It shows counts, never a
// subject, sender or text.
// The proposals come in pages of at most 20, newest first (R-172): "Newer" and "Older" ask for the list only, never for
// the state of the sync, so they never reach the mail provider.
// The server decides every request; after a refusal nothing is loaded again by itself and what was typed stays.
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";

import { get, post } from "./api";
import type { Act } from "./digestForm";
import { Done, show } from "./Records";
import { ErrorMessage, LIVE_MODE, useRows } from "./ui";
import type { WorkItem } from "./WorkItems";

const SCOPES = "/api/v1/mailbox-scopes";
const FROM_MAIL = "/api/v1/complaints/from-mail-proposal";

export type MailProposal = { id: number; sha256: string; rules: string; parser: string; kind: string;
  span: [number, number]; value: string; status: string; decided_by_id: number | null; decided_at: string | null;
  created_at: string; folder: string; readable: boolean; quote: string | null };
type Page = { items: MailProposal[]; next: number | null };

type SyncState = { mail_provider: { status: string; integration_mode?: string; problem?: string }; evidence_store: { status: string };
  messages_stored: number; messages_refused: number; last_batch: { committed_at: string } | null };
type Synced = { batches: number; stored: number; already_present: number; refused: number; conflicts: number;
  out_of_scope: number; proposals: number; more: boolean };

const PROVIDER: Record<string, string> = {
  up: "The mail provider answers.",
  down: "The mail provider does not answer.",
  not_configured: "No mail provider is set up.",
  not_approved: "The connection to this mailbox has no approval in use, so nothing is fetched.",
};
const MODE: Record<string, string> = {
  simulated: "simulated (invented mail, no real mailbox)",
  test: "test (a stand-in on this computer, no real mailbox)",
  live: LIVE_MODE,
};
// Why the provider cannot be used when that is no outage (R-171)
const PROBLEM: Record<string, string> = {
  provider_denied: "The access to the mailbox has ended or is refused. A new sign-in is needed.",
  provider_certificate: "The certificate of the mail provider is not trusted on this computer, so nothing was sent to it.",
};

/** What one sync did, in counts. A sync that found nothing new also answers `more`, though no limit stopped it: only
 * one that read something can have stopped at the limit. */
function outcome(d: Synced): string {
  if (d.batches === 0) return "Sync finished: nothing new.";
  return `${d.more ? "Sync stopped at its limit before the end; not everything was read." : "Sync finished."} `
    + `Stored: ${String(d.stored)}; already there: ${String(d.already_present)}; refused: ${String(d.refused)}; `
    + `outside the scope: ${String(d.out_of_scope)}; in another folder than before: ${String(d.conflicts)}; `
    + `new proposals: ${String(d.proposals)}.`;
}

const canBecomeComplaint = (p: MailProposal) => p.kind === "complaint" && p.status === "proposed";

function ComplaintForm({ scopeId, proposalId, busy, act, onDone, onTyped }: { scopeId: number; proposalId: number;
  busy: boolean; act: Act; onDone: (message: string) => void; onTyped: (something: boolean) => void }) {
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
        <input value={summary} required maxLength={300}
          onChange={(e) => { setSummary(e.target.value); onTyped(e.target.value + detail !== ""); }} /></label>
      <label>Detail
        <textarea value={detail} required rows={3} cols={80} maxLength={4000}
          onChange={(e) => { setDetail(e.target.value); onTyped(summary + e.target.value !== ""); }} /></label>
      <button type="submit" disabled={busy}>Register complaint</button>
    </form>
  );
}

function SyncStatus({ state }: { state: SyncState }) {
  const { status, integration_mode: mode, problem } = state.mail_provider;
  return (
    <>
      <p>{PROBLEM[problem ?? ""] ?? PROVIDER[status] ?? `Mail provider: ${status}.`}{mode !== undefined && ` Mode: ${MODE[mode] ?? mode}.`}
        {state.evidence_store.status !== "configured" && " No evidence store is set up, so nothing can be stored."}</p>
      <p>{state.last_batch === null ? "Nothing has been fetched yet."
        : `Last fetch that brought something: ${state.last_batch.committed_at}.`}
        {` Messages of this mailbox stored: ${String(state.messages_stored)}; refused and not stored: ${
          String(state.messages_refused)}.`}</p>
    </>
  );
}

export function ScopeProposals({ scopeId }: { scopeId: number }) {
  // the `before` of every page after the first, up to the one to load; what is shown carries its own, so the buttons
  // always start from the page on the screen
  const wanted = useRef<number[]>([]);
  const load = useCallback(async () => {
    const trail = wanted.current;
    const before = trail.length > 0 ? `?before=${String(trail[trail.length - 1])}` : "";
    return { ...await get<Page>(`${SCOPES}/${String(scopeId)}/proposals${before}`), trail };
  }, [scopeId]);
  const { rows, error, busy, reload, act } = useRows(load);
  const path = `${SCOPES}/${String(scopeId)}/sync`;
  const sync = useRows(useCallback(() => get<SyncState>(path), [path]));
  const readState = sync.reload;
  const [chosen, setChosen] = useState<number | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const typed = useRef(false);
  useEffect(() => { void reload(); void readState(); }, [reload, readState]);
  const title = `Mail proposals of mailbox scope ${String(scopeId)}`;
  // new mail can push the chosen proposal to the next page; its form stays, and the server decides
  const listed = rows?.items.find((p) => p.id === chosen);
  const open = chosen !== null && (!listed || canBecomeComplaint(listed)) ? { id: chosen } : null;
  const number = (rows?.trail.length ?? 0) + 1;

  function choose(id: number | null) {
    typed.current = false;
    setChosen(id);
  }

  /** Leaves the page on the screen for another one, unless the person wants to keep what they typed. */
  function leave(trail: number[]): boolean {
    if (typed.current && !window.confirm("Change the page? What you typed for the complaint is lost.")) return false;
    choose(null);
    wanted.current = trail;
    return true;
  }
  const toFirst = () => wanted.current.length === 0 || leave([]);

  function turn(trail: number[]) {
    if (!leave(trail)) return;
    setMessage(null);
    void act(() => Promise.resolve());                         // loads the list, and nothing else
  }

  async function syncNow() {
    if (!toFirst()) return;
    setMessage("Syncing: new mail is being fetched. This can take a while.");
    if (!await sync.act(async () => {
      const done = await post<Synced>(path, {});
      await reload();
      setMessage(outcome(done));
    })) {
      setMessage(null);
    }
  }
  return (
    <article aria-label={title}>
      <h3>{title}</h3>
      <p>What fixed rules found in your mail, each with the words it was found in. A proposal changes nothing until you
        decide.</p>
      <section aria-label="Mail sync">
        {sync.rows && <SyncStatus state={sync.rows} />}
        {sync.rows && <button type="button" disabled={sync.busy} onClick={() => void syncNow()}>Sync now</button>}
        <ErrorMessage error={sync.error} />
      </section>
      <button type="button" disabled={busy || sync.busy}
        onClick={() => { if (toFirst()) { setMessage(null); void reload(); void readState(); } }}>Read again</button>
      <ErrorMessage error={error} />
      <Done message={message} />
      {rows && rows.items.length === 0 && <p>No proposal in this scope.</p>}
      {rows && rows.items.length > 0 && (
        <table aria-label="Mail proposal list">
          <thead><tr><th>Id</th><th>Kind</th><th>Value</th><th>Quote</th><th>Folder</th><th>Message (SHA-256)</th>
            <th>Characters</th><th>Rules</th><th>Found</th><th>Status</th><th>Decided</th><th /></tr></thead>
          <tbody>
            {rows.items.map((p) => (
              <tr key={p.id}>
                <td>{p.id}</td><td>{p.kind}</td><td>{p.value}</td>
                <td>{!p.readable ? "not readable" : p.quote === null ? "not available" : <q>{p.quote}</q>}</td>
                <td>{p.folder}</td>
                <td><code>{p.sha256}</code></td><td>{p.span.join(" to ")}</td><td>{p.rules}, {p.parser}</td>
                <td>{p.created_at}</td><td>{p.status}</td>
                <td>{p.decided_at === null ? "no" : `${p.decided_at} by person ${show(p.decided_by_id)}`}</td>
                <td>{canBecomeComplaint(p) && <button type="button" disabled={busy}
                  aria-label={`Write a complaint from mail proposal ${String(p.id)}`}
                  onClick={() => { setMessage(null); choose(p.id); }}>Write a complaint</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {rows && (number > 1 || rows.next !== null) && (
        <nav aria-label="Pages of proposals">
          <button type="button" disabled={busy || sync.busy || number === 1}
            onClick={() => turn(rows.trail.slice(0, -1))}>Newer</button>
          {" "}<span>Page {number}</span>{" "}
          <button type="button" disabled={busy || sync.busy || rows.next === null}
            onClick={() => { if (rows.next !== null) turn([...rows.trail, rows.next]); }}>Older</button>
        </nav>
      )}
      {open && <ComplaintForm key={open.id} scopeId={scopeId} proposalId={open.id} busy={busy}
        act={(a) => { setMessage(null); return act(a); }} onTyped={(something) => { typed.current = something; }}
        onDone={(done) => { choose(null); setMessage(done); }} />}
    </article>
  );
}

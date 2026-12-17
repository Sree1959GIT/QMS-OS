// Message drafts (MVP-4 slice 12; ADR 0011 (m), (k); R-138 A, R-136 A, R-147): the signed-in person reviews the
// external messages that would be sent in their name. The exact message is shown (sender, recipients, subject, body,
// attachments by SHA-256, the original it answers) with its version and its full digest; approving or discarding sends
// exactly that digest and version (digestForm.tsx). Both are offered while the server says the draft is a `draft`; the
// server decides everything else and returns only the person's own drafts. Writing and revising a draft are not on
// this screen (R-152), nor is drafting the reply to a complaint (slice 11's action, left out by the Admin). Approving
// queues the message for the `simulated` sender: nothing leaves QMS OS.
import { useCallback, useEffect, useState } from "react";

import { get } from "./api";
import { type Act, DigestForm } from "./digestForm";
import { Done, listOf, show } from "./Records";
import { ErrorMessage, useRows } from "./ui";

export const DRAFTS = "/api/v1/message-drafts";

export type Outbox = { id: number; status: string; draft_version: number; digest: string; sender_mode: string | null;
  external_message_id: string | null; delivered_at: string | null };
export type Draft = { id: number; version: number; status: string; from: string; recipients: string[];
  subject: string; body: string; attachments: string[]; in_reply_to: string | null; sender_id: number;
  digest: string; decided_by_id: number | null; decided_at: string | null; created_at: string; updated_at: string;
  integration_mode: string; complaint_id: number | null; outbox: Outbox | null };
export type DraftAction = { id: number; action: string; expected_version: number; version: number;
  actor_kind: string; person_id: number; agent_id: number | null; confirmed_digest: string | null; digest: string;
  at: string };

function DraftView({ id, onChanged }: { id: number; onChanged: () => void }) {
  const load = useCallback(async () => {
    const draft = await get<Draft>(`${DRAFTS}/${id}`);
    const history = await get<DraftAction[]>(`${DRAFTS}/${id}/actions`);
    return { draft, history };
  }, [id]);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  const doing: Act = (action) => { setMessage(null); return act(action); };
  const done = (m: string) => { setMessage(m); onChanged(); };
  const d = rows?.draft;
  return (
    <article aria-label={`Message draft ${id}`}>
      <h3>Message draft {id}</h3>
      <button type="button" disabled={busy} onClick={() => { setMessage(null); void reload(); }}>Read again</button>
      <ErrorMessage error={error} />
      <Done message={message} />
      {d && (
        <>
          <dl aria-label="Message">
            <dt>From</dt><dd>{d.from}</dd>
            <dt>To</dt><dd>{d.recipients.join(", ")}</dd>
            <dt>Subject</dt><dd>{d.subject}</dd>
            <dt>Body</dt>
            <dd><pre aria-label="Body" style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{d.body}</pre></dd>
            <dt>Attachments (SHA-256)</dt>
            <dd>{d.attachments.length === 0 ? "none" : (
              <ul aria-label="Attachments">{d.attachments.map((a) => <li key={a}><code>{a}</code></li>)}</ul>)}</dd>
            <dt>Answers mail original (SHA-256)</dt><dd>{show(d.in_reply_to)}</dd>
          </dl>
          <dl aria-label="Draft details">
            <dt>Status</dt><dd>{d.status}</dd>
            <dt>Version</dt><dd>{d.version}</dd>
            <dt>Digest</dt><dd><code aria-label="Digest">{d.digest}</code></dd>
            <dt>Complaint</dt><dd>{show(d.complaint_id)}</dd>
            <dt>Written</dt><dd>{d.created_at}, last changed {d.updated_at}</dd>
            <dt>Decided</dt><dd>{d.decided_at === null ? "no" : `${d.decided_at} by person ${show(d.decided_by_id)}`}</dd>
            <dt>Delivery mode</dt><dd>{d.integration_mode}</dd>
            <dt>Outbox</dt>
            <dd>{d.outbox === null ? "not queued" : <>{d.outbox.status}, version {d.outbox.draft_version}, digest
              {" "}<code aria-label="Digest of the queued message">{d.outbox.digest}</code></>}</dd>
          </dl>
          {d.status === "draft" && (
            <>
              <DigestForm name={`Approve message draft ${String(id)}`} button="Approve this digest" digest={d.digest}
                version={d.version} path={`${DRAFTS}/${String(id)}/approve`} busy={busy} act={doing} onDone={done} />
              <DigestForm name={`Discard message draft ${String(id)}`} button="Discard this digest" digest={d.digest}
                version={d.version} path={`${DRAFTS}/${String(id)}/discard`} busy={busy} act={doing} onDone={done} />
            </>
          )}
          <table aria-label="Draft history">
            <thead><tr><th>Version</th><th>Action</th><th>By</th><th>At</th><th>Digest confirmed</th>
              <th>Digest after</th></tr></thead>
            <tbody>
              {rows.history.map((a) => (
                <tr key={a.id}>
                  <td>{a.version}</td><td>{a.action}</td>
                  <td>{a.agent_id === null ? `person ${String(a.person_id)}`
                    : `agent ${String(a.agent_id)} of person ${String(a.person_id)}`}</td>
                  <td>{a.at}</td><td><code>{show(a.confirmed_digest)}</code></td><td><code>{a.digest}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </article>
  );
}

export function Drafts() {
  const load = useCallback(() => get<Draft[]>(DRAFTS), []);
  const { rows, error, reload } = useRows(load);
  const [open, setOpen] = useState<number | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  return (
    <section aria-label="Message drafts">
      <h2>Message drafts</h2>
      <p>External messages in your name. Approving queues a message for the simulated sender; nothing is sent outside
        QMS OS.</p>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>No message draft of yours.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="Message draft list">
          <thead><tr><th>Id</th><th>Status</th><th>Version</th><th>To</th><th>Subject</th><th>Digest</th><th /></tr>
          </thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d.id}>
                <td>{d.id}</td><td>{d.status}</td><td>{d.version}</td><td>{listOf(d.recipients)}</td>
                <td>{d.subject}</td>
                <td><code aria-label={`Digest of message draft ${String(d.id)}`}>{d.digest}</code></td>
                <td><button type="button" aria-label={`Open message draft ${String(d.id)}`}
                  onClick={() => setOpen(d.id)}>Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open !== null && <DraftView key={open} id={open} onChanged={() => void reload()} />}
    </section>
  );
}

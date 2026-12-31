// Mailbox scopes (MVP-4 slice 12; ADR 0011 (m), (b); R-138 A, R-127 A, R-142): the org admin's half (list, grant,
// revoke through /api/v1/org/mailbox-scopes) and the owner's half (list, opt in, withdraw through
// /api/v1/mailbox-scopes). A scope reads nothing until both have acted; the server decides every step, the owner's
// opt-in needs a fresh step-up, and revoking and withdrawing are final. The owner opens the
// proposals of an active scope (ScopeProposals.tsx, R-163), whose short quotes are the only mail text on any screen: no
// message, subject or sender is shown (R-152). That view also offers "Sync now" (R-169). These routes keep the reason code of a refusal out of their answers
// (R-142), so a 403 stays generic here (R-72); any other refusal is shown with the server's own words.
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Person } from "./People";
import { show } from "./Records";
import { ScopeProposals } from "./ScopeProposals";
import { ErrorMessage, Select, typedLines, useRows } from "./ui";

const ORG_SCOPES = "/api/v1/org/mailbox-scopes";
const PEOPLE = "/api/v1/org/people";
const MY_SCOPES = "/api/v1/mailbox-scopes";

export type Scope = { id: number; owner_id: number; mailbox_ref: string; folders: string[] | null; state: string;
  granted_by_id: number | null; granted_at: string; opted_in_at: string | null; opted_out_at: string | null;
  revoked_at: string | null; revoked_by_id: number | null };

const covers = (s: Scope) => (s.folders === null ? "the whole mailbox" : `folders: ${s.folders.join("; ")}`);
const isOpen = (s: Scope) => s.state === "awaiting_owner" || s.state === "active";

export function MailboxScopes() {
  const load = useCallback(async () => {
    const scopes = await get<Scope[]>(ORG_SCOPES);
    const people = await get<Person[]>(PEOPLE);
    return { scopes, people };
  }, []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [owner, setOwner] = useState("");
  const [mailbox, setMailbox] = useState("");
  const [extent, setExtent] = useState("folders");
  const [folders, setFolders] = useState("");
  useEffect(() => { void reload(); }, [reload]);

  const nameOf = (id: number) => rows?.people.find((p) => p.id === id)?.name ?? `#${String(id)}`;

  function chooseOwner(id: string) {
    setOwner(id);
    setMailbox(rows?.people.find((p) => String(p.id) === id)?.email ?? "");
  }

  async function grant(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(ORG_SCOPES, { owner_id: Number(owner), mailbox_ref: mailbox,
      folders: extent === "mailbox" ? null : typedLines(folders) }))) {
      setOwner("");
      setMailbox("");
      setExtent("folders");
      setFolders("");
    }
  }

  return (
    <section aria-label="Mailbox scopes">
      <h2>Mailbox scopes</h2>
      <p>A scope reads nothing until the mailbox owner opts in. To change a scope, revoke it and grant a new one.</p>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.scopes.length === 0 && <p>No mailbox scope.</p>}
      {rows && rows.scopes.length > 0 && (
        <table aria-label="Mailbox scope list">
          <thead><tr><th>Id</th><th>Owner</th><th>Mailbox</th><th>Covers</th><th>State</th><th>Granted</th>
            <th>Opted in</th><th>Withdrawn</th><th>Revoked</th><th /></tr></thead>
          <tbody>
            {rows.scopes.map((s) => (
              <tr key={s.id}>
                <td>{s.id}</td><td>{nameOf(s.owner_id)}</td><td>{s.mailbox_ref}</td><td>{covers(s)}</td>
                <td>{s.state}</td><td>{s.granted_at} by person {show(s.granted_by_id)}</td>
                <td>{show(s.opted_in_at)}</td><td>{show(s.opted_out_at)}</td><td>{show(s.revoked_at)}</td>
                <td>{isOpen(s) && <button type="button" aria-label={`Revoke mailbox scope ${String(s.id)}`}
                  disabled={busy} onClick={() => void act(() => post(`${ORG_SCOPES}/${String(s.id)}/revoke`, {}))}>
                  Revoke (final)</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <form aria-label="New mailbox scope" onSubmit={(e) => void grant(e)}>
        <h3>New mailbox scope</h3>
        <Select label="Owner" value={owner} allowNone="(choose)" onChange={chooseOwner}
          options={(rows?.people ?? []).map((p) => ({ value: String(p.id), text: p.name }))} />
        <label>Mailbox (the owner&apos;s own address)
          <input value={mailbox} required maxLength={200} onChange={(e) => setMailbox(e.target.value)} /></label>
        <Select label="Covers" value={extent} onChange={setExtent} options={[
          { value: "folders", text: "named folders" }, { value: "mailbox", text: "the whole mailbox" }]} />
        {extent === "folders" && (
          <label>Folders (one per line)
            <textarea value={folders} rows={3} onChange={(e) => setFolders(e.target.value)} /></label>
        )}
        <button type="submit" disabled={busy || owner === ""}>Grant mailbox scope</button>
      </form>
    </section>
  );
}

/** The live test mailbox is the only one whose address is not under `.example` (R-142, R-170). */
const isLive = (s: Scope) => !s.mailbox_ref.endsWith(".example");

export function MyMailboxScopes() {
  const load = useCallback(() => get<Scope[]>(MY_SCOPES), []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [proposalsOf, setProposalsOf] = useState<number | null>(null);
  useEffect(() => { void reload(); }, [reload]);
  const open = rows?.find((s) => s.id === proposalsOf && s.state === "active");
  return (
    <section aria-label="My mailbox scopes">
      <h2>My mailbox scopes</h2>
      <p>What an org admin asks to make readable from your own mailbox, to you and to your own agent. Nothing is
        readable unless you opt in.</p>
      <button type="button" onClick={() => void reload()}>Refresh</button>
      <ErrorMessage error={error} />
      {rows && rows.length === 0 && <p>No scope of your mailbox.</p>}
      {rows && rows.length > 0 && (
        <table aria-label="My mailbox scope list">
          <thead><tr><th>Id</th><th>Mailbox</th><th>Covers</th><th>State</th><th>Granted</th><th>Opted in</th>
            <th>Withdrawn</th><th>Revoked</th><th /></tr></thead>
          <tbody>
            {rows.map((s) => (
              <tr key={s.id}>
                <td>{s.id}</td><td>{s.mailbox_ref}</td><td>{covers(s)}</td><td>{s.state}</td>
                <td>{s.granted_at} by person {show(s.granted_by_id)}</td><td>{show(s.opted_in_at)}</td>
                <td>{show(s.opted_out_at)}</td><td>{show(s.revoked_at)}</td>
                <td>
                  {s.state === "active" && <button type="button"
                    aria-label={`Open the proposals of mailbox scope ${String(s.id)}`}
                    aria-describedby={isLive(s) ? `asks-google-${String(s.id)}` : undefined}
                    onClick={() => setProposalsOf(s.id)}>Open proposals</button>}
                  {s.state === "active" && isLive(s) && <span id={`asks-google-${String(s.id)}`}>Opening asks Google
                    whether the mailbox answers. Mail is fetched only by &quot;Sync now&quot;.</span>}
                  {s.state === "awaiting_owner" && <button type="button" disabled={busy}
                    aria-label={`Opt in to mailbox scope ${String(s.id)}`}
                    onClick={() => void act(() => post(`${MY_SCOPES}/${String(s.id)}/opt-in`, {}))}>Opt in</button>}
                  {isOpen(s) && <button type="button" disabled={busy}
                    aria-label={`Withdraw from mailbox scope ${String(s.id)}`}
                    onClick={() => void act(() => post(`${MY_SCOPES}/${String(s.id)}/opt-out`, {}))}>
                    Withdraw (final)</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {open && <ScopeProposals key={open.id} scopeId={open.id} />}
    </section>
  );
}

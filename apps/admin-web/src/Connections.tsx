// Approval of technical connections (MVP-4 slice 14a; ADR 0012 (2), (3); R-155, R-156, R-160). "Connectors" is for the IT
// admin: every version with its route up the reporting line, a new proposal, activation and revocation. "Waiting for me"
// is for the person whose turn it is: the exact configuration with its full digest, the time left, and approve, reject,
// confirm (a deputy's approval), approve again (after a pause) or revoke. These screens decide nothing: the server
// checks the digest, whose turn it is, the time limit and every right again, and its refusal is shown with its code.
import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Act } from "./digestForm";
import { words } from "./Structure";
import { ErrorMessage, Select, useRows } from "./ui";

const ADMIN = "/api/v1/admin/connectors/mail";
const MINE = "/api/v1/connections";
type Config = { provider: string; mode: string; mailbox: string; scopes: string[]; egress_hosts: string[];
  secret_ref: string };
type Step = { position_id: number; limit_days: number; started_at: string | null; due_at: string | null;
  ended_at: string | null; outcome: string | null; decided_by_id: number | null; as_deputy: boolean | null };
export type Version = { id: number; connector: string; version: number; status: string; state: string; digest: string;
  configuration: Config; integration_mode: string; proposed_by_id: number; proposed_at: string;
  proposer_position_id: number | null; approved_by_id: number | null; approved_at: string | null;
  approving_position_id: number | null; approved_as_deputy: boolean | null; use_by: string | null;
  confirmed_by_id: number | null; confirmed_at: string | null; activated_by_id: number | null;
  activated_at: string | null; ended_by_id: number | null; ended_at: string | null; end_reason: string | null;
  rejection_reason: string | null; time_zone: string | null; steps: Step[]; turn_position_id: number | null;
  paused_at: string | null; pause_reason: string | null; resumed: { by_id: number; at: string }[];
  term_ends_at?: string | null };
type Names = { positions: Record<string, string>; people: Record<string, string> };
type Overview = Names & { connector: string; latest_version: number; approved_version: number | null;
  versions: Version[]; my_positions: { id: number; title: string }[] };
type Waiting = Names & Record<"decide" | "confirm" | "resume" | "in_force", Version[]>;

const STATES: Record<string, string> = { proposed: "waiting for approval", approved: "approved, not in use yet",
  active: "approved and in use", paused: "paused: nothing is fetched", old_rule: "from before the reporting line decided; "
  + "not usable, propose it again", lapsed: "lapsed", void: "void: the proposer lost the right to propose",
  rejected: "rejected", revoked: "revoked", superseded: "replaced by a newer version" };

/** A moment on the clock that counts for the version: the organisation's when it was proposed, or else UTC. */
export function moment(at: string, zone: string | null): string {
  const text = new Intl.DateTimeFormat("en-GB", { timeZone: zone ?? "UTC", weekday: "short", year: "numeric",
    month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).format(new Date(at));
  return `${text} (${zone ?? "UTC"})`;
}

function outcome(st: Step, v: Version, person: (id: number | null) => string): string {
  if (st.outcome === "approved" || st.outcome === "rejected") {
    return `${st.outcome} by ${person(st.decided_by_id)}${st.as_deputy ? " as deputy" : ""}`;
  }
  if (st.outcome !== null) return words(st.outcome);
  if (v.state === "proposed" && st.started_at !== null) return "has the turn";
  return st.started_at === null && v.state === "proposed" ? "comes later" : "not decided";
}

function Card({ v, names, children }: { v: Version; names: Names; children?: ReactNode }) {
  const person = (id: number | null) => id === null ? "nobody" : names.people[String(id)] ?? `person ${String(id)}`;
  const place = (id: number | null) => id === null ? "none" : names.positions[String(id)] ?? `position ${String(id)}`;
  const at = (t: string) => moment(t, v.time_zone);
  const c = v.configuration;
  return (
    <article aria-label={`${v.connector} version ${String(v.version)}`}>
      <h3>{v.connector} version {v.version}: {STATES[v.state] ?? v.state}</h3>
      <p>Mode: {v.integration_mode}. Digest: <code>{v.digest}</code></p>
      <dl aria-label="Configuration">
        <dt>Provider</dt><dd>{c.provider}</dd>
        <dt>Mode</dt><dd>{c.mode}</dd>
        <dt>Mailbox</dt><dd>{c.mailbox}</dd>
        <dt>Scopes</dt><dd>{c.scopes.join(", ")}</dd>
        <dt>Hosts it may reach</dt><dd>{c.egress_hosts.join(", ")}</dd>
        <dt>Name of the secret</dt><dd>{c.secret_ref}</dd>
      </dl>
      <p>Proposed by {person(v.proposed_by_id)} for {place(v.proposer_position_id)}, {at(v.proposed_at)}.</p>
      {v.approved_at && <p>Approved by {person(v.approved_by_id)}{v.approved_as_deputy ? " as deputy" : ""} for{" "}
        {place(v.approving_position_id)}, {at(v.approved_at)}.
        {v.confirmed_at && ` Confirmed by ${person(v.confirmed_by_id)}, ${at(v.confirmed_at)}.`}</p>}
      {v.state === "approved" && v.use_by && <p>Lapses if it is not in use by {at(v.use_by)}.</p>}
      {v.activated_at && <p>In use since {at(v.activated_at)}, by {person(v.activated_by_id)}.</p>}
      {v.paused_at && <p>Paused since {at(v.paused_at)}: {words(v.pause_reason ?? "")}.</p>}
      {v.resumed.map((r) => <p key={r.at}>Approved again after a pause by {person(r.by_id)}, {at(r.at)}.</p>)}
      {v.ended_at && <p>Ended {at(v.ended_at)}{v.ended_by_id !== null && ` by ${person(v.ended_by_id)}`}
        {v.end_reason && `: ${words(v.end_reason)}`}.</p>}
      {v.rejection_reason && <p>Reason given: {v.rejection_reason}</p>}
      {v.steps.length > 0 && (
        <table aria-label="Route">
          <thead><tr><th>Position</th><th>Working days</th><th>Decide before</th><th>Result</th></tr></thead>
          <tbody>
            {v.steps.map((st) => (
              <tr key={st.position_id}><td>{place(st.position_id)}</td><td>{st.limit_days}</td>
                <td>{st.due_at === null ? "–" : at(st.due_at)}</td><td>{outcome(st, v, person)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      {children}
    </article>
  );
}

/** One action on exactly the version and digest the card shows. */
function Action({ v, name, base, action, digest = true, reason = false, busy, act, onDone, children }: { v: Version;
  name: string; base: string; action: string; digest?: boolean; reason?: boolean; busy: boolean; act: Act;
  onDone: (message: string) => void; children?: ReactNode }) {
  const [why, setWhy] = useState("");
  async function submit(e: FormEvent) {
    e.preventDefault();
    const body = { ...(digest ? { digest: v.digest } : {}), ...(reason ? { reason: why } : {}) };
    if (await act(() => post(`${base}/versions/${String(v.version)}/${action}`, body))) {
      onDone(`${name}: accepted by the server for ${v.connector} version ${String(v.version)}.`);
    }
  }
  return (
    <form aria-label={`${name} version ${String(v.version)}`} onSubmit={(e) => void submit(e)}>
      {digest && <p>Digest you confirm: <code>{v.digest}</code></p>}
      {children}
      {reason && <label>Reason<textarea required maxLength={500} value={why}
        onChange={(e) => setWhy(e.target.value)} /></label>}
      <button type="submit" disabled={busy || (reason && why.trim() === "")}>{name}</button>
    </form>
  );
}

/** Each provider with its one scope, read-only. Both are synthetic: nothing outside this computer is reached. */
const PROVIDERS: Record<string, string> = { "sim-mail": "mail-read", gmail: "gmail.readonly" };
const list = (text: string) => text.split(/[\s,]+/).filter((x) => x !== "");

function Propose({ overview, busy, act, onDone }: { overview: Overview; busy: boolean; act: Act;
  onDone: (message: string) => void }) {
  const last = overview.versions.at(-1)?.configuration;
  const [position, setPosition] = useState(String(overview.my_positions[0]?.id ?? ""));
  const [provider, setProvider] = useState(last?.provider ?? "sim-mail");
  const [mailbox, setMailbox] = useState(last?.mailbox ?? "");
  const [hosts, setHosts] = useState(last?.egress_hosts.join(", ") ?? "");
  const [secret, setSecret] = useState(last?.secret_ref ?? "");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const configuration: Config = { provider, mode: "test", mailbox, scopes: [PROVIDERS[provider] ?? ""],
      egress_hosts: list(hosts), secret_ref: secret };
    if (await act(() => post(`${ADMIN}/versions`, { position_id: Number(position),
      expected_version: overview.latest_version, configuration }))) {
      onDone("Proposed. It goes up the reporting line, one position after the other.");
    }
  }
  return (
    <form aria-label="Propose a connection" onSubmit={(e) => void submit(e)}>
      <h3>Propose version {overview.latest_version + 1}</h3>
      <p>Mode test, read-only (scope {PROVIDERS[provider]}). Gmail is a fake on this computer. A new proposal ends one
        that still waits.</p>
      <Select label="For your position" value={position} onChange={setPosition}
        options={overview.my_positions.map((p) => ({ value: String(p.id), text: p.title }))} />
      <Select label="Provider" value={provider} onChange={setProvider}
        options={Object.keys(PROVIDERS).map((p) => ({ value: p, text: p }))} />
      <label>Mailbox<input required value={mailbox} onChange={(e) => setMailbox(e.target.value)} /></label>
      <label>Hosts it may reach<input required value={hosts} onChange={(e) => setHosts(e.target.value)} /></label>
      <label>Name of the secret, never its value
        <input required value={secret} onChange={(e) => setSecret(e.target.value)} /></label>
      <button type="submit" disabled={busy}>Propose</button>
    </form>
  );
}

export function Connectors() {
  const load = useCallback(() => get<Overview>(ADMIN), []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState("");
  useEffect(() => { void reload(); }, [reload]);
  const rest = { busy, act, onDone: setMessage, base: ADMIN };
  return (
    <section aria-label="Connectors">
      <h2>Connectors</h2>
      <p>Test and simulated connections only. Nothing is fetched without an approval in use.</p>
      <button type="button" onClick={() => { setMessage(""); void reload(); }}>Refresh</button>
      <ErrorMessage error={error} />
      {message && <p role="status">{message}</p>}
      {rows && (
        <>
          {rows.my_positions.length > 0
            ? <Propose key={rows.latest_version} overview={rows} busy={busy} act={act} onDone={setMessage} />
            : <p>You cannot propose a connection: that takes a position with the power to propose technical
              connections.</p>}
          {rows.versions.length === 0 && <p>No version yet.</p>}
          {[...rows.versions].reverse().map((v) => (
            <Card key={v.id} v={v} names={rows}>
              {v.state === "approved" && <Action v={v} name="Put into use" action="activate" {...rest} />}
              {["approved", "active", "paused"].includes(v.state)
                && <Action v={v} name="Revoke" action="revoke" digest={false} {...rest} />}
            </Card>
          ))}
        </>
      )}
    </section>
  );
}

export function WaitingForMe() {
  const load = useCallback(() => get<Waiting>(MINE), []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState("");
  useEffect(() => { void reload(); }, [reload]);
  const one = (v: Version, children: (rest: { v: Version; busy: boolean; act: Act; base: string;
    onDone: (message: string) => void }) => ReactNode) => (
    <Card key={v.id} v={v} names={rows as Names}>
      {children({ v, busy, act, onDone: setMessage, base: `${MINE}/${v.connector}` })}
    </Card>
  );
  const nothing = rows && rows.decide.length + rows.confirm.length + rows.resume.length === 0;
  return (
    <section aria-label="Waiting for me">
      <h2>Waiting for me</h2>
      <p>Technical connections. You receive no e-mail about them yet: look here.</p>
      <button type="button" onClick={() => { setMessage(""); void reload(); }}>Refresh</button>
      <ErrorMessage error={error} />
      {message && <p role="status">{message}</p>}
      {nothing && <p>Nothing is waiting for you.</p>}
      {rows?.decide.map((v) => one(v, (rest) => (
        <>
          <Action name="Approve" action="approve" {...rest} />
          <Action name="Reject" action="reject" reason {...rest} />
        </>
      )))}
      {rows?.resume.map((v) => one(v, (rest) => (
        <>
          <Action name="Approve again" action="resume" {...rest} />
          <Action name="Revoke" action="revoke" digest={false} {...rest} />
        </>
      )))}
      {rows?.confirm.map((v) => one(v, (rest) => (
        <>
          <Action name="Confirm" action="confirm" {...rest}>
            <p>Your deputy approved this.{v.term_ends_at && ` It pauses when the deputy's term ends, ${
              moment(v.term_ends_at, v.time_zone)}, unless you confirm it.`}</p>
          </Action>
          <Action name="Revoke" action="revoke" digest={false} {...rest} />
        </>
      )))}
      {rows && rows.in_force.length > 0 && <h3>Approved for your position</h3>}
      {rows?.in_force.map((v) => one(v, (rest) => (
        <Action name="Revoke" action="revoke" digest={false} {...rest} />
      )))}
    </section>
  );
}

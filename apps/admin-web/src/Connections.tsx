// Approval of technical connections (MVP-4 slice 14a; ADR 0012 (2), (3); R-155, R-156, R-160), the mailbox and the local
// AI models (R-168), one kind at a time. "Connectors" is for the IT
// admin: every version with its route up the reporting line, a new proposal, activation and revocation. "Waiting for me"
// is for the person whose turn it is: the exact configuration with its full digest, the time left, and approve, reject,
// confirm (a deputy's approval), approve again (after a pause) or revoke. These screens decide nothing: the server
// checks the digest, whose turn it is, the time limit and every right again, and its refusal is shown with its code.
// Mode `live` can be proposed only while the server says that its setting names a live test mailbox (R-170, R-171).
import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Act } from "./digestForm";
import { words } from "./Structure";
import { ErrorMessage, LEVELS, LIVE_MODE, plain, Select, useRows } from "./ui";

const ADMIN = { mail: "/api/v1/admin/connectors/mail", model: "/api/v1/admin/connectors/model" };
const MINE = "/api/v1/connections";
type Kind = keyof typeof ADMIN;
type MailConfig = { provider: string; mode: string; mailbox: string; scopes: string[]; egress_hosts: string[];
  secret_ref: string };
type Model = { name: string; digest: string; max_data_class: string };
type ModelConfig = { provider: string; mode: string; endpoint: string; models: Model[] };
type Config = MailConfig | ModelConfig;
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
  versions: Version[]; my_positions: { id: number; title: string }[]; live_offered?: boolean };
type Waiting = Names & Record<"decide" | "confirm" | "resume" | "in_force", Version[]>;

const STATES: Record<string, string> = { proposed: "waiting for approval", approved: "approved, not in use yet",
  active: "approved and in use", paused: "paused: nothing is fetched", old_rule: "from before the reporting line decided; "
  + "not usable, propose it again", lapsed: "lapsed", void: "void: the proposer lost the right to propose",
  rejected: "rejected", revoked: "revoked", superseded: "replaced by a newer version" };

const stateOf = (v: Version) => v.state === "paused" && "models" in v.configuration
  ? "paused: no model may be used" : STATES[v.state] ?? v.state;

const modeOf = (mode: string) => mode === "live" ? LIVE_MODE : mode;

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

/** The configuration in full, exactly as it is approved. */
function Configuration({ c }: { c: Config }) {
  return (
    <>
      <dl aria-label="Configuration">
        <dt>Provider</dt><dd>{c.provider}</dd>
        <dt>Mode</dt><dd>{modeOf(c.mode)}</dd>
        {"models" in c ? <><dt>Address on this computer</dt><dd>{c.endpoint}</dd></> : (
          <>
            <dt>Mailbox</dt><dd>{c.mailbox}</dd>
            <dt>Scopes</dt><dd>{c.scopes.join(", ")}</dd>
            <dt>Hosts it may reach</dt><dd>{c.egress_hosts.join(", ")}</dd>
            <dt>Name of the secret</dt><dd>{c.secret_ref}</dd>
          </>
        )}
      </dl>
      {"models" in c && (
        <table aria-label="Models">
          <thead><tr><th>Model</th><th>Digest</th><th>Data up to</th></tr></thead>
          <tbody>
            {c.models.map((m) => <tr key={m.name}><td>{m.name}</td><td><code>{m.digest}</code></td>
              <td>{m.max_data_class}</td></tr>)}
          </tbody>
        </table>
      )}
    </>
  );
}

function Card({ v, names, children }: { v: Version; names: Names; children?: ReactNode }) {
  const person = (id: number | null) => id === null ? "nobody" : names.people[String(id)] ?? `person ${String(id)}`;
  const place = (id: number | null) => id === null ? "none" : names.positions[String(id)] ?? `position ${String(id)}`;
  const at = (t: string) => moment(t, v.time_zone);
  return (
    <article aria-label={`${v.connector} version ${String(v.version)}`}>
      <h3>{v.connector} version {v.version}: {stateOf(v)}</h3>
      <p>Mode: {modeOf(v.integration_mode)}. Digest: <code>{v.digest}</code></p>
      <Configuration c={v.configuration} />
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

/** Each provider with its one scope, read-only. In mode test nothing outside this computer is reached. */
const PROVIDERS: Record<string, string> = { "sim-mail": "mail-read", gmail: "gmail.readonly" };
/** The two hosts a live connection names, no more and no fewer (R-170). */
const LIVE_HOSTS = ["gmail.googleapis.com", "oauth2.googleapis.com"];
const list = (text: string) => text.split(/[\s,]+/).filter((x) => x !== "");

type Proposing = { overview: Overview; busy: boolean; act: Act; onDone: (message: string) => void };

/** The form of either kind: the position, the fields of the kind, and the next version of exactly that configuration. */
function ProposeForm({ kind, about, configuration, overview, busy, act, onDone, children }: Proposing & { kind: Kind;
  about: string; configuration: () => Config; children: ReactNode }) {
  const [position, setPosition] = useState(String(overview.my_positions[0]?.id ?? ""));
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(`${ADMIN[kind]}/versions`, { position_id: Number(position),
      expected_version: overview.latest_version, configuration: configuration() }))) {
      onDone("Proposed. It goes up the reporting line, one position after the other.");
    }
  }
  return (
    <form aria-label="Propose a connection" onSubmit={(e) => void submit(e)}>
      <h3>Propose version {overview.latest_version + 1}</h3>
      <p>{about} A new proposal ends one that still waits.</p>
      <Select label="For your position" value={position} onChange={setPosition}
        options={overview.my_positions.map((p) => ({ value: String(p.id), text: p.title }))} />
      {children}
      <button type="submit" disabled={busy}>Propose</button>
    </form>
  );
}

function ProposeMail(props: Proposing) {
  const offered = props.overview.live_offered === true;
  const newest = props.overview.versions.at(-1)?.configuration as MailConfig | undefined;
  const [mode, setMode] = useState(offered && newest?.mode === "live" ? "live" : "test");
  const live = mode === "live";
  // the values of the last version, if it was of this kind: live and test values never go together
  const last = newest !== undefined && (newest.mode === "live") === live ? newest : undefined;
  const [provider, setProvider] = useState(last?.provider ?? "sim-mail");
  const [mailbox, setMailbox] = useState(last?.mailbox ?? "");
  const [hosts, setHosts] = useState(last?.egress_hosts.join(", ") ?? "");
  const [secret, setSecret] = useState(last?.secret_ref ?? "");
  const configuration = (): Config => ({ provider: live ? "gmail" : provider, mode, mailbox,
    scopes: [PROVIDERS[live ? "gmail" : provider] ?? ""], egress_hosts: live ? LIVE_HOSTS : list(hosts),
    secret_ref: secret });
  const about = live
    ? "One live test mailbox with invented messages only, read-only (scope gmail.readonly). The server accepts no other "
      + "address than the one it was started with."
    : `Mode test, read-only (scope ${PROVIDERS[provider] ?? ""}). Gmail is a fake on this computer.`;
  return (
    <ProposeForm {...props} kind="mail" configuration={configuration} about={about}>
      {offered && <Select label="Mode" value={mode} onChange={(m) => { setMode(m); setMailbox(""); }}
        options={[{ value: "test", text: "test" }, { value: "live", text: LIVE_MODE }]} />}
      {!live && <Select label="Provider" value={provider} onChange={setProvider}
        options={Object.keys(PROVIDERS).map((p) => ({ value: p, text: p }))} />}
      <label>Mailbox<input required value={mailbox} onChange={(e) => setMailbox(e.target.value)} /></label>
      {live ? <p>Provider gmail. Hosts it may reach: {LIVE_HOSTS.join(", ")}.</p>
        : <label>Hosts it may reach<input required value={hosts} onChange={(e) => setHosts(e.target.value)} /></label>}
      <label>Name of the secret, never its value
        <input required value={secret} onChange={(e) => setSecret(e.target.value)} /></label>
    </ProposeForm>
  );
}

const MODEL_PROVIDERS = ["ollama-local"];
const MAX_MODELS = 8;
const NEW_MODEL: Model = { name: "", digest: "", max_data_class: "public" };

function ProposeModels(props: Proposing) {
  const last = props.overview.versions.at(-1)?.configuration as ModelConfig | undefined;
  const [provider, setProvider] = useState(last?.provider ?? MODEL_PROVIDERS[0] ?? "");
  const [endpoint, setEndpoint] = useState(last?.endpoint ?? "");
  const [models, setModels] = useState<Model[]>(last?.models ?? [NEW_MODEL]);
  const change = (i: number, part: Partial<Model>) =>
    setModels(models.map((m, n) => n === i ? { ...m, ...part } : m));
  return (
    <ProposeForm {...props} kind="model" configuration={() => ({ provider, mode: "test", endpoint, models })}
      about="Mode test, local models on this computer only. Approving a model neither loads nor calls it.">
      <Select label="Provider" value={provider} onChange={setProvider} options={plain(MODEL_PROVIDERS)} />
      <label>Address on this computer<input required placeholder="http://127.0.0.1:port" value={endpoint}
        onChange={(e) => setEndpoint(e.target.value)} /></label>
      {models.map((m, i) => (
        <fieldset key={i}>
          <legend>Model {i + 1}</legend>
          <label>Exact name<input required value={m.name} onChange={(e) => change(i, { name: e.target.value })} /></label>
          <label>Digest, sha256: and 64 characters
            <input required value={m.digest} onChange={(e) => change(i, { digest: e.target.value })} /></label>
          <Select label="Most sensitive data it may be given" value={m.max_data_class} options={plain(LEVELS)}
            onChange={(max_data_class) => change(i, { max_data_class })} />
          {models.length > 1 && <button type="button"
            onClick={() => setModels(models.filter((_, n) => n !== i))}>Remove model {i + 1}</button>}
        </fieldset>
      ))}
      {models.length < MAX_MODELS
        && <button type="button" onClick={() => setModels([...models, NEW_MODEL])}>Add another model</button>}
    </ProposeForm>
  );
}

const KINDS: Record<Kind, { text: string; about: string; Propose: (props: Proposing) => ReactNode }> = {
  mail: { text: "Mailbox", about: "Nothing is fetched without an approval in use.",
    Propose: ProposeMail },
  model: { text: "Local AI models", about: "Local models only. No model may be used without an approval in use.",
    Propose: ProposeModels },
};

export function Connectors() {
  const [kind, setKind] = useState<Kind>("mail");
  return (
    <section aria-label="Connectors">
      <h2>Connectors</h2>
      <Select label="Kind of connection" value={kind} onChange={(k) => setKind(k as Kind)}
        options={Object.entries(KINDS).map(([value, { text }]) => ({ value, text }))} />
      <OneKind key={kind} kind={kind} />
    </section>
  );
}

function OneKind({ kind }: { kind: Kind }) {
  const { about, Propose } = KINDS[kind];
  const load = useCallback(() => get<Overview>(ADMIN[kind]), [kind]);
  const { rows, error, busy, reload, act } = useRows(load);
  const [message, setMessage] = useState("");
  useEffect(() => { void reload(); }, [reload]);
  const rest = { busy, act, onDone: setMessage, base: ADMIN[kind] };
  return (
    <>
      <p>{about}</p>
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
    </>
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

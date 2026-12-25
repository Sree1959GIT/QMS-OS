// Changes to the organisation's structure (MVP-4 slice 13b; ADR 0012, OC-2 A; R-154, R-158): an org admin proposes one
// change; the holder of the topmost position reads it in full with its digest, and approves or rejects it. This screen
// decides nothing: the server checks the digest, the version of the structure, the person and the whole structure
// again, and its refusal is shown with its code. Time limits and holidays are proposed on their own screen and
// reviewed here. Who becomes Quality Manager, top management or head of a department is such a change too, and so is a
// reactivation that would bring one of these back (MVP-4 slice 13c; OC-3 A; R-159).
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { get, post } from "./api";
import type { Department } from "./Departments";
import { type Act, DigestForm } from "./digestForm";
import type { Person } from "./People";
import { type Detail, type Overview, STRUCTURE, words } from "./Structure";
import { ErrorMessage, Select, useRows } from "./ui";

const CHANGES = `${STRUCTURE}/changes`;
type Fields = Record<string, unknown>;
type Change = { id: number; kind: string; fields: Fields; digest: string; base_version: number; status: string;
  proposed_by_id: number; proposed_at: string; decided_by_id: number | null; decided_at: string | null;
  reason: string | null; position_id: number | null };
type Names = Record<string, string>;
type Changes = { version: number; changes: Change[]; people: Names; departments: Names; positions: Names;
  deputies: Record<string, number> };

const KINDS: Record<string, string> = { add_holder: "Give a position a holder", add_deputy: "Add a deputy",
  end_deputy: "End a deputy's term", add_position: "Add a position", update_position: "Change a position's details",
  move_position: "Move a position", close_position: "Close a position", add_power: "Give a position a power",
  set_limits: "Set the time limits and working week", set_holidays: "Set the holidays",
  give_role: "Make somebody Quality Manager or top management", name_head: "Name the head of a department",
  reactivate_person: "Reactivate a person with their role or department",
  reactivate_department: "Reactivate a department with its head" };
const GIVEN: Record<string, string> = { MA: "Quality Manager (MA)", MD: "top management (MD)" };
const role = (r: unknown) => GIVEN[String(r)] ?? String(r);
const ON_THIS_FORM = Object.keys(KINDS).filter((k) => k !== "set_limits" && k !== "set_holidays");
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

export const weekdays = (week: string) => DAYS.filter((_, i) => week[i] === "1").join(", ");

/** Every field of a change in words, with the ids the digest covers. */
export function fieldLines(c: Pick<Change, "fields">, n: Changes): [string, string][] {
  const named = (names: Names, id: unknown) => `${names[String(id)] ?? "unknown"} (${String(id)})`;
  return Object.entries(c.fields).map(([key, value]) => {
    if (key === "add") {
      const added = value as { day: string; name: string }[];
      return ["holidays to add", added.map((h) => `${h.day} ${h.name}`).join("; ") || "none"];
    }
    if (key === "remove") return ["holidays to remove", (value as string[]).join("; ") || "none"];
    if (key === "working_week") return ["working week", weekdays(value as string)];
    if (key === "replaces_current") return ["replaces the current holder", value ? "yes" : "no"];
    if (key === "role") return ["role", role(value)];
    if (key === "current_role") return ["role until then", role(value)];
    if (key === "current_head_id") return ["head until then", value === null ? "none" : named(n.people, value)];
    if (key === "department_ids") {
      return ["head again of", (value as number[]).map((id) => named(n.departments, id)).join("; ") || "no department"];
    }
    if (value === null) {
      return [words(key), { starts_on: "when approved", ends_on: "no end", step_limit_days: "the organisation's",
        department_id: "none" }[key] ?? "none"];
    }
    if (key === "position_id" || key === "above_id") return [words(key), named(n.positions, value)];
    if (key === "person_id") return ["person", named(n.people, value)];
    if (key === "department_id") return ["department", named(n.departments, value)];
    if (key === "deputy_id") return ["deputy", named(n.people, n.deputies[String(value)])];
    return [words(key), words(String(value))];
  });
}

/** What a change is about: its position, or else its department or person. */
function about(c: Change, n: Changes): string {
  if (c.position_id !== null) return n.positions[String(c.position_id)] ?? "";
  return n.departments[String(c.fields.department_id)] ?? n.people[String(c.fields.person_id)] ?? "";
}

function Propose({ overview, busy, act, onDone }: { overview: Overview; busy: boolean; act: Act;
  onDone: (message: string) => void }) {
  const load = useCallback(async () => ({ people: await get<Person[]>("/api/v1/org/people"),
    departments: await get<Department[]>("/api/v1/org/departments") }), []);
  const { rows, error, reload } = useRows(load);
  useEffect(() => { void reload(); }, [reload, overview]);         // a change names what the lists show now
  const [kind, setKind] = useState("add_holder");
  const [position, setPosition] = useState("");
  const [above, setAbove] = useState("");
  const [who, setWho] = useState("");
  const [title, setTitle] = useState("");
  const [department, setDepartment] = useState("");
  const [limit, setLimit] = useState("");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [replaces, setReplaces] = useState(false);
  const [action, setAction] = useState("approve");
  const [deputy, setDeputy] = useState("");
  const [given, setGiven] = useState("MA");
  const [detail, setDetail] = useState<Detail | null>(null);

  const chosen = overview.positions.find((p) => String(p.id) === position);
  const has = (...kinds: string[]) => kinds.includes(kind);
  const people = rows?.people ?? [];
  const departments = rows?.departments ?? [];
  const nameOf = (id: number | null) => people.find((p) => p.id === id)?.name ?? "nobody";
  const person = people.find((p) => String(p.id) === who);
  const unit = departments.find((d) => String(d.id) === department);
  const headed = (id: number) => departments.filter((d) => d.active && d.head_user_id === id);
  const aboutPeople = has("give_role", "name_head", "reactivate_person", "reactivate_department");
  const persons = people.filter((p) => has("reactivate_person")
    ? !p.active && (p.role in GIVEN || headed(p.id).length > 0) : p.active);
  const units = departments.filter((d) => has("reactivate_department") ? !d.active && d.head_user_id !== null : d.active);
  const options = (withTop: boolean) => overview.positions.filter((p) => withTop || !p.topmost)
    .map((p) => ({ value: String(p.id), text: `${"– ".repeat(p.depth)}${p.title}` }));

  function choosePosition(id: string) {
    setPosition(id);
    const p = overview.positions.find((x) => String(x.id) === id);
    setTitle(p?.title ?? "");
    setDepartment(p?.department_id ? String(p.department_id) : "");
    setLimit(p?.step_limit_days ? String(p.step_limit_days) : "");
    setDeputy("");
    setDetail(null);
    if (kind === "end_deputy" && p) void loadDeputies(p.id);
  }
  function chooseKind(k: string) {
    setKind(k);
    setPosition("");
    setWho("");
    setAbove("");
    setTitle("");
    setDepartment("");
    setLimit("");
    setDeputy("");
    setReplaces(false);
    setDetail(null);
  }
  async function loadDeputies(id: number) {
    await act(async () => { setDetail(await get<Detail>(`${STRUCTURE}/positions/${String(id)}`)); });
  }

  function fields(): Fields {
    const position_id = Number(position);
    const step_limit_days = limit === "" ? null : Number(limit);
    const department_id = department === "" ? null : Number(department);
    const dates = { person_id: Number(who), starts_on: from === "" || replaces ? null : from,
      ends_on: to === "" ? null : to };
    switch (kind) {
      case "add_position": return { title, department_id, above_id: Number(above), step_limit_days };
      case "update_position": return { position_id, title, department_id, step_limit_days };
      case "move_position": return { position_id, above_id: Number(above) };
      case "add_holder": return { position_id, ...dates, replaces_current: replaces };
      case "add_deputy": return { position_id, ...dates };
      case "end_deputy": return { position_id, deputy_id: Number(deputy) };
      case "give_role": return { person_id: Number(who), role: given, current_role: person?.role };
      case "name_head": return { department_id, person_id: Number(who), current_head_id: unit?.head_user_id ?? null };
      case "reactivate_person": return { person_id: Number(who), role: person?.role,
        department_ids: headed(Number(who)).map((d) => d.id) };
      case "reactivate_department": return { department_id, person_id: unit?.head_user_id };
      case "add_power": return { position_id, action, subject: "technical_connection" };
      default: return { position_id };
    }
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(CHANGES, { kind, fields: fields() }))) {
      onDone(`Proposed: ${KINDS[kind] ?? kind}. The holder of the topmost position decides.`);
      chooseKind(kind);
      setWho("");
      setFrom("");
      setTo("");
    }
  }
  const terms = detail?.deputies.filter((d) => d.state !== "ended") ?? [];
  const missing = (!has("add_position") && !aboutPeople && position === "")
    || (has("add_position", "move_position") && above === "")
    || (has("add_holder", "add_deputy", "give_role", "name_head", "reactivate_person") && who === "")
    || (has("name_head", "reactivate_department") && department === "") || (has("end_deputy") && deputy === "");
  return (
    <form aria-label="Propose a change" onSubmit={(e) => void submit(e)}>
      <h3>Propose a change</h3>
      <p>Not for your own position, one above it, or a change that names you. Dates are days in the
        organisation's time zone.</p>
      <ErrorMessage error={error} />
      <Select label="Change" value={kind} onChange={chooseKind}
        options={ON_THIS_FORM.map((k) => ({ value: k, text: KINDS[k] as string }))} />
      {!has("add_position") && !aboutPeople && <Select label="Position" value={position} allowNone="(choose)"
        onChange={choosePosition} options={options(false)} />}
      {has("add_position", "move_position") && <Select label="Reports to" value={above} allowNone="(choose)"
        onChange={setAbove} options={options(true)} />}
      {has("add_position", "update_position") && (
        <>
          <label>Title<input value={title} required maxLength={120} onChange={(e) => setTitle(e.target.value)} /></label>
          <Select label="Department" value={department} allowNone="(none)" onChange={setDepartment}
            options={(rows?.departments ?? []).filter((d) => d.active)
              .map((d) => ({ value: String(d.id), text: d.name }))} />
          <label>Own time limit in working days (empty: the organisation&apos;s)
            <input type="number" min={1} max={30} value={limit} onChange={(e) => setLimit(e.target.value)} /></label>
        </>
      )}
      {has("add_holder", "add_deputy") && (
        <>
          <Select label="Person" value={who} allowNone="(choose)" onChange={setWho}
            options={(rows?.people ?? []).filter((p) => p.active)
              .map((p) => ({ value: String(p.id), text: p.name }))} />
          {has("add_holder") && chosen?.holding_open && (
            <label>Replace {chosen.holder?.name ?? "the deactivated holder"} when this is approved
              <input type="checkbox" checked={replaces} onChange={(e) => setReplaces(e.target.checked)} /></label>
          )}
          {!replaces && <label>First day (empty: when approved)
            <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>}
          <label>Last day{has("add_holder") && " (empty: no end)"}
            <input type="date" value={to} required={has("add_deputy")} onChange={(e) => setTo(e.target.value)} />
          </label>
        </>
      )}
      {has("name_head", "reactivate_department") && <Select label="Department" value={department} allowNone="(choose)"
        onChange={setDepartment} options={units.map((d) => ({ value: String(d.id), text: d.name }))} />}
      {has("give_role", "name_head", "reactivate_person") && <Select label="Person" value={who} allowNone="(choose)"
        onChange={setWho} options={persons.map((p) => ({ value: String(p.id), text: p.name }))} />}
      {has("give_role") && <Select label="Role" value={given} onChange={setGiven}
        options={Object.entries(GIVEN).map(([value, text]) => ({ value, text }))} />}
      {has("give_role") && person && <p>Role now: {role(person.role)}.</p>}
      {has("give_role") && given === "MA" && <p>The Quality Manager&apos;s position reports directly to the topmost one:
        give the person that position first.</p>}
      {has("name_head", "reactivate_department") && unit && <p>Head now: {nameOf(unit.head_user_id)}.</p>}
      {has("reactivate_person") && person && <p>Comes back with: {[role(person.role),
        ...headed(person.id).map((d) => `head of ${d.name}`)].join(", ")}.</p>}
      {has("end_deputy") && <Select label="Deputy" value={deputy} allowNone="(choose)" onChange={setDeputy}
        options={terms.map((d) => ({ value: String(d.id), text: `${d.name}, until ${String(d.ends_at)}` }))} />}
      {has("add_power") && <Select label="May" value={action} onChange={setAction} options={[
        { value: "approve", text: "approve technical connections" },
        { value: "propose", text: "propose technical connections" }]} />}
      <button type="submit" disabled={busy || missing}>Propose</button>
    </form>
  );
}

function Review({ c, data, mayDecide, busy, act, onDone }: { c: Change; data: Changes; mayDecide: boolean;
  busy: boolean; act: Act; onDone: (message: string) => void }) {
  const [reason, setReason] = useState("");
  const path = `${CHANGES}/${String(c.id)}`;

  async function reject(e: FormEvent) {
    e.preventDefault();
    if (await act(() => post(`${path}/reject`, { digest: c.digest, reason }))) {
      onDone(`Change ${String(c.id)}: rejected.`);
    }
  }
  return (
    <article aria-label={`Change ${String(c.id)}`}>
      <h3>Change {c.id}: {KINDS[c.kind] ?? c.kind}</h3>
      <dl>
        {fieldLines(c, data).map(([name, value]) => <div key={name}><dt>{name}</dt><dd>{value}</dd></div>)}
        <div><dt>digest</dt><dd><code>{c.digest}</code></dd></div>
        <div><dt>proposed</dt><dd>{c.proposed_at} by {data.people[String(c.proposed_by_id)]}, for version{" "}
          {c.base_version} of the structure</dd></div>
        {c.decided_by_id !== null && <div><dt>{c.status}</dt><dd>{c.decided_at} by{" "}
          {data.people[String(c.decided_by_id)]}{c.reason && <>: {c.reason}</>}</dd></div>}
      </dl>
      {mayDecide && c.status === "proposed" && (
        <>
          <DigestForm name="Approve this change" button="Approve" digest={c.digest} version={data.version}
            path={`${path}/approve`} busy={busy} act={act} onDone={onDone}>
            <p>It takes effect at once. The version above is that of the structure you see now.</p>
          </DigestForm>
          <form aria-label="Reject this change" onSubmit={(e) => void reject(e)}>
            <label>Reason<input value={reason} required maxLength={500} onChange={(e) => setReason(e.target.value)} />
            </label>
            <button type="submit" disabled={busy}>Reject (final)</button>
          </form>
        </>
      )}
    </article>
  );
}

export function StructureChanges() {
  const load = useCallback(async () => {
    const overview = await get<Overview>(STRUCTURE);
    return { overview, data: overview.all ? await get<Changes>(CHANGES) : null };
  }, []);
  const { rows, error, busy, reload, act } = useRows(load);
  const [openId, setOpenId] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  useEffect(() => { void reload(); }, [reload]);
  const change = rows?.data?.changes.find((c) => c.id === openId);
  return (
    <section aria-label="Structure changes">
      <h2>Structure changes</h2>
      <p>An org admin proposes a change; the holder of the topmost position, somebody else, approves or rejects it.</p>
      <button type="button" onClick={() => { setMessage(""); void reload(); }}>Refresh</button>
      <ErrorMessage error={error} />
      {message && <p role="status">{message}</p>}
      {rows && !rows.data && <p>Only an org admin and the holder of the topmost position see the changes.</p>}
      {rows?.data && rows.overview.version === 0 && (
        <p>No structure yet: the operator makes the first one on the host. Until then nobody holds the topmost position,
          so nobody can approve who becomes Quality Manager, top management or head of a department, and the server
          refuses it. The operator can set the first Quality Manager and top management.</p>)}
      {rows?.data && rows.data.changes.length > 0 && (
        <table aria-label="Changes">
          <thead><tr><th>Id</th><th>Change</th><th>About</th><th>State</th><th>Proposed</th><th /></tr></thead>
          <tbody>
            {rows.data.changes.map((c) => (
              <tr key={c.id}>
                <td>{c.id}</td><td>{KINDS[c.kind] ?? c.kind}</td>
                <td>{rows.data && about(c, rows.data)}</td>
                <td>{c.status}</td><td>{c.proposed_at}</td>
                <td><button type="button" aria-label={`Open change ${String(c.id)}`} onClick={() => setOpenId(c.id)}>
                  Open</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {rows?.data && change && <Review key={change.id} c={change} data={rows.data} busy={busy} act={act}
        mayDecide={rows.overview.may_decide} onDone={setMessage} />}
      {rows?.overview.may_propose && rows.overview.version > 0 && <Propose overview={rows.overview} busy={busy}
        act={act} onDone={setMessage} />}
    </section>
  );
}
